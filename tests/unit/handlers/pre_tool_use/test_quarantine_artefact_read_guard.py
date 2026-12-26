"""Unit tests for QuarantineArtefactReadGuardHandler (Plan 00278 Phase 3d.2).

Enforces the ``*-opus-security-DETAIL*`` read-boundary by PATTERN, not trust:
the DETAIL artefact holds raw flaggable substance the coordinator must NEVER
read. Read/Edit/Grep/NotebookEdit and content-revealing Bash over a matching
path are DENIED; the paired SUMMARY artefact and authoring (Write) the DETAIL
file itself stay allowed. Ships DISABLED but pre-seeded, so enabling it works
out of the box with no config.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from tests.bash_sandbox import run_sandboxed_bash
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project

from claude_code_hooks_daemon.constants import HandlerID, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.chain import HandlerChain
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils import (
    link_reach,
    protected_file_index,
    recursive_search,
    shell_expansion,
)
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanError,
    ResolutionFailedError,
)


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker():
    """Reset the shared DaemonDataLayer singleton around every test in this module."""
    reset_data_layer()
    yield
    reset_data_layer()


def _hook_input(
    tool_name: str, tool_input: dict[str, Any], cwd: Path | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "tool_name": tool_name,
        "tool_input": tool_input,
    }
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return payload


@pytest.fixture(autouse=True)
def _host_independent_deadlines(monkeypatch: pytest.MonkeyPatch) -> None:
    """A recursive search is judged under the half-second evaluation deadline: past it the
    command is denied. A verdict here never depends on the host reaching it."""
    lengthen_deadlines(monkeypatch)


@pytest.fixture(autouse=True)
def _fresh_index_cache():
    """No protected-file index survives from one test to the next."""
    protected_file_index.reset_index_cache()
    yield
    protected_file_index.reset_index_cache()


@pytest.fixture
def handler() -> QuarantineArtefactReadGuardHandler:
    return QuarantineArtefactReadGuardHandler()


def _indexed(
    handler: QuarantineArtefactReadGuardHandler, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Make ``root`` the project and serve the handler its index of quarantined artefacts."""
    monkeypatch.setattr(guard, "resolve_project_root", lambda: root)
    index_project(root, handler._effective_globs())


class TestInitialisation:
    def test_identity(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        assert handler.handler_id == HandlerID.QUARANTINE_ARTEFACT_READ_GUARD
        assert handler.priority == Priority.QUARANTINE_ARTEFACT_READ_GUARD
        assert handler.terminal is True

    def test_ships_disabled(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        assert handler.get_default_enabled() is False

    def test_seeded_out_of_the_box_with_no_config(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        """Enabling the handler works with zero configuration (Decision text)."""
        payload = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True


class TestToolLevelPathChecks:
    def test_read_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_edit_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            "Edit",
            {
                "file_path": "/p/topic-opus-security-DETAIL.md",
                "old_string": "a",
                "new_string": "b",
            },
        )
        assert handler.matches(payload) is True

    def test_notebook_edit_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            "NotebookEdit", {"notebook_path": "/p/topic-opus-security-DETAIL.ipynb"}
        )
        assert handler.matches(payload) is True

    def test_grep_path_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Grep", {"pattern": "x", "path": "/p/topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_grep_file_path_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        """N374 item 13: Grep may carry its target in file_path (Claude Code 2.1.292)."""
        payload = _hook_input(
            "Grep", {"pattern": "x", "file_path": "/p/topic-opus-security-DETAIL.md"}
        )
        assert handler.matches(payload) is True

    def test_grep_naming_two_targets_is_judged_on_both(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            "Grep",
            {
                "pattern": "x",
                "path": "/p/src",
                "file_path": "/p/topic-opus-security-DETAIL.md",
            },
        )
        assert handler.matches(payload) is True

    def test_grep_file_path_of_ordinary_file_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Grep", {"pattern": "x", "file_path": "/p/src/app.py"})
        assert handler.matches(payload) is False

    def test_grep_file_path_rooted_at_directory_with_detail_artefact_matches(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "topic-opus-security-DETAIL.md").write_text("raw")
        _indexed(handler, tmp_path, monkeypatch)
        payload = _hook_input("Grep", {"pattern": "x", "file_path": str(tmp_path)})
        assert handler.matches(payload) is True

    def test_write_of_detail_artefact_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        """The subagent AUTHORS the DETAIL file — Write must stay unblocked."""
        payload = _hook_input(
            "Write", {"file_path": "/p/topic-opus-security-DETAIL.md", "content": "raw stuff"}
        )
        assert handler.matches(payload) is False

    def test_read_of_summary_artefact_is_always_allowed(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Read", {"file_path": "/p/topic-opus-security-SUMMARY.md"})
        assert handler.matches(payload) is False

    def test_read_of_unrelated_path_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Read", {"file_path": "/p/src/app.py"})
        assert handler.matches(payload) is False

    def test_read_with_missing_path_field_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Read", {})
        assert handler.matches(payload) is False

    def test_grep_rooted_at_directory_containing_detail_artefact_matches(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "topic-opus-security-DETAIL.md").write_text("raw")
        _indexed(handler, tmp_path, monkeypatch)
        payload = _hook_input("Grep", {"pattern": "x", "path": str(tmp_path)})
        assert handler.matches(payload) is True

    def test_grep_rooted_at_directory_without_detail_artefact_does_not_match(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "ordinary.md").write_text("fine")
        _indexed(handler, tmp_path, monkeypatch)
        payload = _hook_input("Grep", {"pattern": "x", "path": str(tmp_path)})
        assert handler.matches(payload) is False


class TestBashRecursiveSearch:
    """Plan 00483 D1 (ledger 00474 N144): a recursive search reads a DETAIL artefact."""

    @pytest.fixture
    def holding_dir(
        self,
        tmp_path: Path,
        handler: QuarantineArtefactReadGuardHandler,
        monkeypatch: pytest.MonkeyPatch,
    ) -> Path:
        (tmp_path / "reports").mkdir()
        (tmp_path / "reports" / "topic-opus-security-DETAIL.md").write_text("raw")
        (tmp_path / "other").mkdir()
        (tmp_path / "other" / "ordinary.md").write_text("fine")
        _indexed(handler, tmp_path, monkeypatch)
        return tmp_path

    @pytest.mark.parametrize(
        "command",
        [
            "grep -r x .",
            "grep -rl x reports",
            "rg x",
            "find . | xargs rg x",
            "find . -name '*.md' -exec grep x {} +",
            "bash -c 'grep -r x .'",
            # Plan 00618 S-1: a git search moved by `-C` reads the tree it is moved to.
            "git -C reports grep --no-index -e x",
            "git -C other -C ../reports grep --no-index -e x",
        ],
    )
    def test_search_over_a_tree_holding_an_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler, holding_dir: Path, command: str
    ) -> None:
        payload = _hook_input("Bash", {"command": command}, cwd=holding_dir)
        assert handler.matches(payload) is True
        assert handler.handle(payload).decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        ["grep -r x other", "rg x other", "grep x .", "git -C other grep --no-index -e x"],
    )
    def test_search_over_a_clean_tree_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler, holding_dir: Path, command: str
    ) -> None:
        payload = _hook_input("Bash", {"command": command}, cwd=holding_dir)
        assert handler.matches(payload) is False

    def test_a_git_search_moved_to_an_unknown_folder_warns(
        self, handler: QuarantineArtefactReadGuardHandler, holding_dir: Path
    ) -> None:
        payload = _hook_input("Bash", {"command": "git -C $D grep --no-index x"}, cwd=holding_dir)
        result = handler.handle(payload)
        assert result.decision == Decision.ALLOW
        assert "which work tree git searches" in result.context[0]

    def test_an_error_while_judging_a_search_is_denied(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        holding_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def broken(*_args: object, **_kwargs: object) -> str | None:
            raise RuntimeError("injected")

        monkeypatch.setattr(recursive_search, "reached_through_links", broken)
        payload = _hook_input("Bash", {"command": "grep -R x other"}, cwd=holding_dir)
        assert handler.matches(payload) is True
        assert handler.handle(payload).decision == Decision.DENY

    def test_a_link_walk_that_fails_closed_names_its_cause(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        holding_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """GitHub #998 review: a link walk stopped for a reason other than time or size
        denies on the first glob; the deny says why, so it never reads as a real match."""

        def unlistable(*_args: Any, **_kwargs: Any) -> str | None:
            raise link_reach._Stopped("a directory cannot be listed")

        monkeypatch.setattr(link_reach, "_judge", unlistable)
        payload = _hook_input("Bash", {"command": "grep -R x other"}, cwd=holding_dir)
        result = handler.handle(payload)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "a directory cannot be listed" in result.reason
        assert "give-up" in result.reason


class TestBashDirectoryReaders:
    """Plan 00618 Task 2.1: handing a directory to a reader reads its DETAIL artefact.

    The quarantine guard shares ``recursive_search.search_reads`` with the secret
    guard, so it tightens with it: this is deliberate.
    """

    @pytest.fixture
    def holding_dir(
        self,
        tmp_path: Path,
        handler: QuarantineArtefactReadGuardHandler,
        monkeypatch: pytest.MonkeyPatch,
    ) -> Path:
        (tmp_path / "reports").mkdir()
        (tmp_path / "reports" / "topic-opus-security-DETAIL.md").write_text("raw")
        (tmp_path / "other").mkdir()
        (tmp_path / "other" / "ordinary.md").write_text("fine")
        (tmp_path / "other2").mkdir()
        (tmp_path / "other2" / "ordinary.md").write_text("fine")
        _indexed(handler, tmp_path, monkeypatch)
        return tmp_path

    @pytest.mark.parametrize(
        "command",
        [
            "find reports -exec cat {} +",
            "find reports -exec cat {} \\;",
            "find reports | xargs cat",
            "find reports -print0 | xargs -0 cat",
            "find reports -exec sh -c 'cat \"$1\"' _ {} \\;",
            "tar cf - reports",
            "tar -C reports -cf - .",
            "cp -r reports x",
            "zip -r x.zip reports",
            "rsync -a reports/ x",
            "diff -r reports other",
            "git diff --no-index reports other",
            "cd reports && find . -exec cat {} +",
            "sudo find reports -exec cat {} +",
        ],
    )
    def test_directory_reader_over_the_holding_directory_matches(
        self, handler: QuarantineArtefactReadGuardHandler, holding_dir: Path, command: str
    ) -> None:
        payload = _hook_input("Bash", {"command": command}, cwd=holding_dir)
        assert handler.matches(payload) is True
        assert handler.handle(payload).decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "find other -exec cat {} +",
            "find other | xargs cat",
            "tar cf - other",
            "cp -r other x",
            "diff -r other other2",
            "git diff --no-index other other2",
            "find reports -exec ls {} +",
            "find reports | xargs echo",
            "git diff",
        ],
    )
    def test_clean_directory_or_content_free_action_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler, holding_dir: Path, command: str
    ) -> None:
        payload = _hook_input("Bash", {"command": command}, cwd=holding_dir)
        assert handler.matches(payload) is False

    def test_a_refused_hash_of_a_folder_names_the_command_that_compares_it(
        self, handler: QuarantineArtefactReadGuardHandler, holding_dir: Path
    ) -> None:
        """GitHub #1139: the other files of the folder can still be compared with git."""
        payload = _hook_input(
            "Bash", {"command": "find reports -exec git hash-object {} +"}, cwd=holding_dir
        )
        result = handler.handle(payload)
        assert result.decision == Decision.DENY
        assert "files-in-git" in (result.reason or "")


class TestBashRevealingVerbs:
    def test_cat_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "cat topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_head_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "head -20 topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_less_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "less topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_grep_of_detail_artefact_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "grep mechanics topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_python_one_liner_reveal_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            "Bash",
            {"command": "python3 -c \"print(open('topic-opus-security-DETAIL.md').read())\""},
        )
        assert handler.matches(payload) is True

    def test_cat_redirect_authoring_the_artefact_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        """``cat > file <<EOF`` AUTHORS the file — this is the subagent's job."""
        payload = _hook_input(
            "Bash",
            {"command": "cat > topic-opus-security-DETAIL.md <<'EOF'\nraw\nEOF"},
        )
        assert handler.matches(payload) is False

    def test_git_add_and_commit_of_the_artefact_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        """The subagent owns the entire git cycle for its own artefacts."""
        payload = _hook_input(
            "Bash",
            {
                "command": (
                    "git add topic-opus-security-DETAIL.md && "
                    "git commit -m 'Plan 00278: add detail'"
                )
            },
        )
        assert handler.matches(payload) is False

    def test_ls_of_detail_artefact_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "ls topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is False

    def test_path_qualified_cat_still_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "/bin/cat topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_env_prefixed_cat_still_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "env cat topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_env_assignment_prefixed_grep_still_matches(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            "Bash", {"command": "LANG=C grep mechanics topic-opus-security-DETAIL.md"}
        )
        assert handler.matches(payload) is True

    def test_path_qualified_cat_with_redirect_still_authors(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            "Bash",
            {"command": "/bin/cat > topic-opus-security-DETAIL.md <<'EOF'\nraw\nEOF"},
        )
        assert handler.matches(payload) is False

    def test_bash_mentioning_unrelated_file_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "cat src/app.py"})
        assert handler.matches(payload) is False

    def test_missing_command_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": ""})
        assert handler.matches(payload) is False


class TestBashGlobTokenExpansion:
    """canary-php-qa-ci-upgrade-26-08-30.md Finding 6: an unexpanded shell
    glob token (`docs/*.md`) must not be treated as a mention of a protected
    quarantine artefact unless it actually expands to one on disk."""

    def test_glob_token_with_no_matching_artefact_on_disk_is_allowed(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "ordinary.md").write_text("fine")
        _indexed(handler, tmp_path, monkeypatch)
        payload = _hook_input("Bash", {"command": "grep -c pattern docs/*.md"}, cwd=tmp_path)
        assert handler.matches(payload) is False

    def test_glob_token_that_expands_to_a_real_detail_artefact_still_matches(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "topic-opus-security-DETAIL.md").write_text("raw")
        _indexed(handler, tmp_path, monkeypatch)
        payload = _hook_input("Bash", {"command": "grep -c pattern docs/*.md"}, cwd=tmp_path)
        assert handler.matches(payload) is True

    def test_glob_token_in_a_directory_with_no_files_at_all_is_allowed(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _indexed(handler, tmp_path, monkeypatch)
        payload = _hook_input("Bash", {"command": "grep -c pattern *.md"}, cwd=tmp_path)
        assert handler.matches(payload) is False

    def test_a_malformed_recursive_wildcard_is_judged_rather_than_raising(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Plan 00357: `Path.glob` is lazy, so a pattern it rejects raises on
        the FIRST ITERATION, not at the call. A guard around the call alone
        lets the ValueError escape `matches()`, and the daemon's fail-open
        policy then skips this guard for the whole tool call. The malformed
        token must be judged like any other glob that expands to nothing."""
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "topic-opus-security-DETAIL.md").write_text("raw")
        _indexed(handler, tmp_path, monkeypatch)
        payload = _hook_input("Bash", {"command": "grep -c pattern docs/a**b.md"}, cwd=tmp_path)
        assert handler.matches(payload) is False

    def test_a_malformed_wildcard_does_not_hide_a_literal_detail_token(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The escape's real cost: a malformed glob EARLIER in the command
        aborted matching before a literal protected token was ever reached."""
        monkeypatch.chdir(tmp_path)
        payload = _hook_input("Bash", {"command": "cat docs/a**b.md topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True

    def test_a_single_name_past_the_name_limit_stays_allowed(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        chain = HandlerChain()
        chain.add(handler)
        command = "grep -c pattern " + "n" * 300 + "/*.md"
        result = chain.execute(_hook_input("Bash", {"command": command}), strict_mode=False)
        assert result.result.decision != Decision.DENY, result.result.reason

    def test_literal_detail_artefact_token_still_matches_without_filesystem(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        """A LITERAL (non-glob) token keeps today's behaviour: no filesystem
        check needed, matching purely on the path itself."""
        payload = _hook_input("Bash", {"command": "cat topic-opus-security-DETAIL.md"})
        assert handler.matches(payload) is True


class TestModeMerging:
    def test_additive_mode_extends_seed_globs(self) -> None:
        instance = QuarantineArtefactReadGuardHandler()
        instance._quarantine_artefact_globs = ["*-project-quarantine-RAW*"]
        payload = _hook_input("Read", {"file_path": "/p/topic-project-quarantine-RAW.md"})
        assert instance.matches(payload) is True
        # Built-in seed still active under additive mode.
        seeded = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        assert instance.matches(seeded) is True

    def test_replace_mode_discards_seed_globs(self) -> None:
        instance = QuarantineArtefactReadGuardHandler()
        instance._mode = "replace"
        instance._quarantine_artefact_globs = ["*-project-quarantine-RAW*"]
        seeded = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        assert instance.matches(seeded) is False
        replaced = _hook_input("Read", {"file_path": "/p/topic-project-quarantine-RAW.md"})
        assert instance.matches(replaced) is True

    def test_replace_mode_with_no_configured_globs_is_fully_inert(self) -> None:
        instance = QuarantineArtefactReadGuardHandler()
        instance._mode = "replace"
        payload = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        assert instance.matches(payload) is False


class TestHandle:
    def test_denies_with_glob_in_reason(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        payload = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        result = handler.handle(payload)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "opus-security-DETAIL" in result.reason

    def test_deny_reason_explains_summary_contract(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        result = handler.handle(payload)
        assert result.reason is not None
        assert "SUMMARY" in result.reason
        assert "NO escape hatch" in result.reason

    def test_allow_when_no_match(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        payload = _hook_input("Read", {"file_path": "/p/src/app.py"})
        result = handler.handle(payload)
        assert result.decision == Decision.ALLOW


class TestEvaluationErrorIsAllowedWithAdvisory:
    """Plan 00483 A1: a call the guard could not finish judging is allowed with
    an advisory, never denied -- unless the command itself names an artefact."""

    @pytest.mark.parametrize("error", [OSError, PermissionError, ValueError, TimeoutError])
    def test_an_error_is_an_advisory_not_a_deny(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        monkeypatch: pytest.MonkeyPatch,
        error: type[Exception],
    ) -> None:
        def _raise(self: Any, hook_input: dict[str, Any]) -> str | None:
            raise error("simulated failure")

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _raise)
        payload = _hook_input("Bash", {"command": "cat some-ordinary-file"})
        assert handler.matches(payload) is True
        result = handler.handle(payload)
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "could NOT fully judge" in result.context[0]

    def test_a_literal_artefact_in_the_command_still_denies(
        self, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(self: Any, hook_input: dict[str, Any]) -> str | None:
            raise TimeoutError("deadline")

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _raise)
        payload = _hook_input("Bash", {"command": "cat topic-opus-security-DETAIL.md"})
        result = handler.handle(payload)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert RuleID.QUARANTINE_ARTEFACT_READ in result.reason

    def test_nesting_past_the_scanner_bound_is_denied_not_an_advisory(
        self, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """GitHub #484: nesting depth alone sent the call to the literal-only check,
        which expands no brace, so a brace-spelled artefact beside it passed."""

        def _raise(self: Any, hook_input: dict[str, Any]) -> str | None:
            raise shell_expansion.SpanNestingTooDeepError("simulated depth bound")

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _raise)
        result = handler.handle(_hook_input("Bash", {"command": "cat some-ordinary-file"}))
        assert result.decision == Decision.DENY

    def test_a_raise_on_the_read_tool_is_an_advisory(
        self, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(self: Any, hook_input: dict[str, Any]) -> str | None:
            raise ValueError("simulated malformed-pattern failure")

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _raise)
        result = handler.handle(_hook_input("Read", {"file_path": "/p/src/app.py"}))
        assert result.decision == Decision.ALLOW


class TestMalformedToolInputNeverRaises:
    """n466-n24 review 4 (mirroring secret_file_guard's own M-2, Plan 00466
    review 3): a malformed `tool_input` (`None`, a list, a bare string
    instead of the expected dict) must never let an exception escape
    `matches()`/`handle()` uncaught -- an uncaught exception is an ALLOW in
    a non-strict chain.

    Unlike `secret_file_guard`/`project_containment`, this handler has no
    separate `_dispatch_key`/caching layer at all (`matches()`/`handle()`
    each call `_matched_pattern` fresh) -- so the specific M-2 defect class
    (a caching key computed OUTSIDE the fail-closed wrapper) cannot occur
    here structurally; there is nothing outside the wrapper to leave
    unguarded. `_evaluate_matched_pattern` itself already isinstance-guards
    both `hook_input` and `tool_input` and returns `None` -- a genuine,
    correct ALLOW, since there is no command or path to search -- rather
    than raising, for all three malformed shapes. These tests pin that
    directly; `TestFailClosedOnEvaluationError` above separately pins that
    IF evaluation ever did raise, the wrapper denies.
    """

    @staticmethod
    def _payload(bad_tool_input: Any) -> dict[str, Any]:
        return {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Bash",
            "tool_input": bad_tool_input,
        }

    @pytest.mark.parametrize("bad_tool_input", [None, [], "not-a-dict"])
    def test_matches_does_not_raise(
        self, handler: QuarantineArtefactReadGuardHandler, bad_tool_input: Any
    ) -> None:
        assert handler.matches(self._payload(bad_tool_input)) is False

    @pytest.mark.parametrize("bad_tool_input", [None, [], "not-a-dict"])
    def test_handle_does_not_raise_and_allows(
        self, handler: QuarantineArtefactReadGuardHandler, bad_tool_input: Any
    ) -> None:
        result = handler.handle(self._payload(bad_tool_input))
        assert result.decision == Decision.ALLOW

    @pytest.mark.parametrize("bad_tool_input", [None, [], "not-a-dict"])
    def test_handle_alone_also_does_not_raise(
        self, handler: QuarantineArtefactReadGuardHandler, bad_tool_input: Any
    ) -> None:
        """`handle()` called with no preceding `matches()` for the SAME
        input must independently survive too."""
        result = handler.handle(self._payload(bad_tool_input))
        assert result.decision == Decision.ALLOW


class TestGuidanceSurfaces:
    def test_get_claude_md(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "quarantine_artefact_read_guard" in guidance

    def test_get_acceptance_tests(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        tests = handler.get_acceptance_tests()
        assert tests
        for test in tests:
            assert test.title
        assert any(test.expected_decision == Decision.DENY for test in tests)


class TestDeclaredAcceptancePatternsAreProducible:
    """Every declared acceptance pattern must match the reason really produced.

    The release acceptance gate passes a test only when the handler's own
    ``expected_message_patterns`` match the live deny reason. A pattern left
    behind by a header change therefore makes the gate unpassable while the
    handler is behaving perfectly -- reporting a correct handler as a release
    blocker, and costing a FAIL-FAST cycle to work out that nothing is wrong.
    """

    def _patterns_for(
        self, handler: QuarantineArtefactReadGuardHandler, title_fragment: str
    ) -> list[str]:
        for test in handler.get_acceptance_tests():
            if title_fragment in test.title:
                return list(test.expected_message_patterns)
        raise AssertionError(f"no acceptance test titled like {title_fragment!r}")

    def test_read_deny_reason_matches_its_declared_patterns(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Read", {"file_path": "/tmp/topic-opus-security-DETAIL.md"})
        reason = handler.handle(payload).reason or ""
        for pattern in self._patterns_for(handler, "blocks Read of a DETAIL artefact"):
            assert re.search(pattern, reason), f"{pattern!r} no longer appears in: {reason}"

    def test_bash_deny_reason_matches_its_declared_patterns(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input("Bash", {"command": "cat /tmp/topic-opus-security-DETAIL.md"})
        reason = handler.handle(payload).reason or ""
        for pattern in self._patterns_for(handler, "blocks Bash cat of a DETAIL artefact"):
            assert re.search(pattern, reason), f"{pattern!r} no longer appears in: {reason}"


class TestEdgeBranches:
    def test_non_dict_hook_input_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload: Any = None
        assert handler.matches(payload) is False

    def test_non_dict_tool_input_does_not_match(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload: dict[str, Any] = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Read",
            "tool_input": "not-a-dict",
        }
        assert handler.matches(payload) is False


class TestQuarantineArtefactReadGuardGetRules:
    """get_rules() declares the one Rule backing this handler's deny (Plan 00116)."""

    def test_returns_one_rule(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        rules = handler.get_rules()
        assert len(rules) == 1
        assert all(isinstance(rule, Rule) for rule in rules)

    def test_rule_id_matches_constant(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        assert handler.get_rules()[0].rule_id == RuleID.QUARANTINE_ARTEFACT_READ

    def test_rule_has_non_empty_verbose(self, handler: QuarantineArtefactReadGuardHandler) -> None:
        assert handler.get_rules()[0].verbose


class TestQuarantineArtefactReadGuardDisclosureLadder:
    """Verbose-first / terse-after per-agent disclosure ladder (Decision G)."""

    def _hook_input(self, path: str, transcript_path: str) -> dict[str, Any]:
        payload = _hook_input("Read", {"file_path": path})
        payload["transcript_path"] = transcript_path
        return payload

    def test_first_fire_for_agent_is_verbose(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        hook_input = self._hook_input(
            "/p/topic-opus-security-DETAIL.md", "/tmp/agent-a/transcript.jsonl"
        )
        result = handler.handle(hook_input)

        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "NO escape hatch" in result.reason

    def test_second_fire_for_same_agent_is_terse(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("/p/topic-opus-security-DETAIL.md", transcript_path))
        result = handler.handle(
            self._hook_input("/p/other-opus-security-DETAIL.md", transcript_path)
        )

        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "NO escape hatch" not in result.reason
        assert "opus-security-DETAIL" in result.reason

    def test_terse_message_leads_with_rule_id(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("/p/topic-opus-security-DETAIL.md", transcript_path))
        result = handler.handle(
            self._hook_input("/p/topic-opus-security-DETAIL.md", transcript_path)
        )

        assert result.reason is not None
        assert result.reason.startswith(f"BLOCKED [{RuleID.QUARANTINE_ARTEFACT_READ}]")

    def test_missing_transcript_path_is_always_verbose(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        hook_input = _hook_input("Read", {"file_path": "/p/topic-opus-security-DETAIL.md"})
        handler.handle(hook_input)
        result = handler.handle(hook_input)

        assert result.reason is not None
        assert "SUMMARY" in result.reason


def _bash_words(command: str, cwd: Path) -> list[str]:
    """The words bash passes to a program for ``command``'s arguments."""
    return run_sandboxed_bash(f"printf '%s\\n' {command}", cwd, "/usr/bin:/bin").splitlines()


class TestAQuotedGlobIsNeverEnumerated:
    """Ledger 00466 N238: a quoted word is a literal, which bash hands on as
    written, so it must not reach the enumerator; one bash does expand and
    that cannot be listed within the budget is a named deny, never a guard
    bug. Each shape is run through bash first."""

    @pytest.mark.parametrize(
        ("command", "argument"),
        [
            ("rg -g '**/*.md' x", "'**/*.md'"),
            ("grep -rn x --include='**/*.md' .", "--include='**/*.md'"),
            ("jq '.files[\"d1/*.md\"]' r.json", "'.files[\"d1/*.md\"]'"),
            ('echo "**/*.md"', '"**/*.md"'),
            ("ls \\*\\*/\\*.md", "\\*\\*/\\*.md"),
        ],
    )
    def test_a_quoted_glob_is_not_enumerated(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
        argument: str,
    ) -> None:
        (tmp_path / "d1").mkdir()
        (tmp_path / "d1" / "ordinary.md").touch()
        assert len(_bash_words(argument, tmp_path)) == 1
        _indexed(handler, tmp_path, monkeypatch)
        assert handler.matches(_hook_input("Bash", {"command": command}, cwd=tmp_path)) is False

    def test_a_quoted_artefact_name_is_still_a_mention(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        payload = _hook_input("Bash", {"command": "cat 'docs/topic-opus-security-DETAIL.md'"})
        assert handler.matches(payload) is True

    @pytest.mark.parametrize(
        "command",
        [
            # (v) a quoted regex holding `**`, with a two-wildcard path.
            "awk '/**Round**/,0' d*/*f1*",
            "awk '/x/,0' d*/*f1*",
            # (vi) a plain grep with a regex.
            "grep -n '/**Status**/' d1/f1.md",
            "grep -rn 'x.*y' .",
            'grep -n "^#.*d1" d1/f1.md',
            "grep -nE '^d[0-9]+/.*:.*#' d1/f1.md",
            # (vii) a grep with several -e patterns.
            "grep -n -e '/**a**/' -e '/b/**' -e 'c.*' d1/f1.md",
            "grep -rn -e 'a.*b' -e 'c.*d' -e '^x' -e 'y$' -e '[0-9]*' .",
            # (ix) a quote-heavy heredoc.
            "cat > q.md <<'EOF'\n"
            + "\n".join(f"- it's \"{i}\" and '{{a,b}}' or \"*.md\" 'd*/f*'" for i in range(600))
            + "\nEOF",
        ],
    )
    def test_a_regex_or_quoted_prose_is_allowed(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        _indexed(handler, tmp_path, monkeypatch)
        hook_input = _hook_input("Bash", {"command": command}, cwd=tmp_path)
        assert handler.matches(hook_input) is False

    def test_a_two_wildcard_glob_within_the_budget_is_allowed(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        for directory in range(3):
            (tmp_path / f"d{directory}").mkdir()
            (tmp_path / f"d{directory}" / "f-p421.md").touch()
        _indexed(handler, tmp_path, monkeypatch)
        hook_input = _hook_input("Bash", {"command": "awk '/x/,0' d*/*p421*"}, cwd=tmp_path)
        assert handler.matches(hook_input) is False


class TestUnjudgedCallsAreAllowedWithAdvisory:
    """Plan 00483 A1: with no index to judge a recursive search by, the call is
    allowed and the advisory says what was not checked."""

    @pytest.fixture
    def no_index(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            QuarantineArtefactReadGuardHandler, "_index", lambda self, patterns: None
        )

    @pytest.mark.parametrize(
        ("tool_name", "tool_input"),
        [
            (ToolName.GREP, {"pattern": "x"}),
            (ToolName.BASH, {"command": "grep -r x ."}),
        ],
    )
    def test_a_search_with_no_index_is_allowed_with_an_advisory(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        no_index: None,
        tool_name: str,
        tool_input: dict[str, Any],
    ) -> None:
        if tool_name == ToolName.GREP:
            tool_input = {**tool_input, "path": str(tmp_path)}
        result = handler.handle(_hook_input(tool_name, tool_input, cwd=tmp_path))
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "index of quarantined artefacts is not available" in result.context[0]

    @pytest.mark.parametrize("command", ["cat docs/*", "grep x d*/*", "head ./?", "cat docs/.*"])
    def test_a_revealing_glob_with_no_index_is_allowed_with_an_advisory(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        no_index: None,
        command: str,
    ) -> None:
        result = handler.handle(_hook_input("Bash", {"command": command}, cwd=tmp_path))
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "index of quarantined artefacts is not available" in result.context[0]

    @pytest.mark.parametrize(
        "command", ["cat plain.txt", "ls docs/*", "grep 'a*' plain.txt", "echo hi"]
    )
    def test_no_advisory_without_a_revealing_unquoted_glob(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        no_index: None,
        command: str,
    ) -> None:
        result = handler.handle(_hook_input("Bash", {"command": command}, cwd=tmp_path))
        assert result.decision == Decision.ALLOW
        assert not result.context

    def test_a_finding_keeps_its_own_rule(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "topic-opus-security-DETAIL.md").touch()
        _indexed(handler, tmp_path, monkeypatch)
        result = handler.handle(_hook_input("Bash", {"command": "grep -r x ."}, cwd=tmp_path))
        assert result.reason is not None
        assert result.reason.startswith(f"BLOCKED [{RuleID.QUARANTINE_ARTEFACT_READ}]")

    def test_a_passed_deadline_is_an_advisory(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def _expired(*_args: object, **_kwargs: object) -> None:
            raise TimeoutError

        monkeypatch.setattr(
            QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _expired
        )
        result = handler.handle(_hook_input("Bash", {"command": "ls"}, cwd=tmp_path))
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "deadline" in result.context[0]


class TestPrewarmIndex:
    def test_starts_the_build_for_its_own_globs(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        asked: list[tuple[object, tuple[str, ...]]] = []
        monkeypatch.setattr(guard, "resolve_project_root", lambda: tmp_path)
        monkeypatch.setattr(
            protected_file_index,
            "index_for",
            lambda root, patterns: asked.append((root, patterns)),
        )

        handler.prewarm_index()

        assert asked == [(tmp_path, handler._effective_globs())]

    def test_does_nothing_without_a_project_root(
        self, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(guard, "resolve_project_root", lambda: None)

        handler.prewarm_index()

        assert protected_file_index.cached_index("/nowhere", ()) is None


class TestAPlacementThatCannotFinishDenies:
    """Plan 00614 round 6: a ResolutionFailedError (an unfinished link scan) is a finding.

    The secret guard denies it; this guard sent it to the A1 advisory route, so a
    computed cd in a project past the link scan's cap left a later read unjudged.
    """

    @pytest.mark.parametrize(
        "error", [ResolutionFailedError("unplaceable"), IncompleteScanError("scan stopped")]
    )
    @pytest.mark.parametrize("tool", ["Bash", "Grep"])
    def test_denied(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        tool: str,
    ) -> None:
        def _raise(self: Any, hook_input: dict[str, Any]) -> str | None:
            raise error

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _raise)
        tool_input = (
            {"command": "cd $(echo x) && grep -r x ."} if tool == "Bash" else {"pattern": "x"}
        )
        payload = _hook_input(tool, tool_input, Path("/p"))
        assert handler.matches(payload) is True
        assert handler.handle(payload).decision == Decision.DENY


class TestAGiveUpDenySaysWhy:
    """GitHub #998: a give-up deny names its cause, so it never reads as a real match.

    The three fail-closed routes return the first glob with a detail naming what
    could not be placed; the deny printed only the glob, so a seat could not tell
    a command that reaches an artefact from one the guard failed to place.
    """

    @pytest.mark.parametrize(
        "error",
        [
            ResolutionFailedError("unplaceable"),
            shell_expansion.SpanNestingTooDeepError("simulated depth bound"),
        ],
    )
    def test_the_deny_names_the_give_up(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
    ) -> None:
        def _raise(self: Any, hook_input: dict[str, Any]) -> str | None:
            raise error

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _raise)
        payload = _hook_input("Bash", {"command": "bash untracked/scratch/qx/run.sh"}, Path("/p"))
        result = handler.handle(payload)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert guard._UNPLACED_DETAIL in result.reason
        assert "give-up" in result.reason

    def test_a_real_match_is_not_called_a_give_up(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        glob = handler._effective_globs()[0]

        def _match(self: Any, hook_input: dict[str, Any]) -> str | None:
            return glob

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _match)
        payload = _hook_input("Bash", {"command": "cat untracked/scratch/qx/a.md"}, Path("/p"))
        result = handler.handle(payload)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert f"Matched glob: `{glob}`" in result.reason
        assert "give-up" not in result.reason


class TestCodeModeReplScript:
    """GitHub #913: a Code Mode script naming a DETAIL artefact is judged like a Read.

    Code Mode's own file API reads with no PreToolUse:Read event; the daemon
    sees only PreToolUse:REPL, with the script in ``tool_input.code``. The
    script's text cannot tell a read from the quarantine subagent writing its
    own artefact, so the check holds the boundary where it matters: the main
    thread. A subagent's script is left to its own Read/Bash checks.
    """

    @pytest.mark.parametrize(
        "code",
        [
            "await file('/p/topic-opus-security-DETAIL.md').text()",
            'const d = await file("reports/x-opus-security-DETAIL.md").text();',
            "const t = `${dir}/topic-opus-security-DETAIL.md`;\nawait file(t).text()",
        ],
    )
    def test_a_main_thread_script_naming_a_detail_artefact_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, code: str
    ) -> None:
        payload = _hook_input(ToolName.REPL, {"code": code}, Path("/p"))

        assert handler.matches(payload) is True
        result = handler.handle(payload)
        assert result.decision == Decision.DENY
        assert "Code Mode" in (result.reason or "")

    @pytest.mark.parametrize(
        "code",
        [
            "await file('/p/topic-opus-security-SUMMARY.md').text()",
            "const a = await $`echo hello`.text();",
            "",
        ],
    )
    def test_a_script_naming_no_detail_artefact_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, code: str
    ) -> None:
        payload = _hook_input(ToolName.REPL, {"code": code}, Path("/p"))

        assert handler.matches(payload) is False

    def test_a_subagent_script_writing_its_artefact_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            ToolName.REPL,
            {"code": "await write('/p/topic-opus-security-DETAIL.md', body)"},
            Path("/p"),
        )
        payload["agent_id"] = "a0123456789abcdef"

        assert handler.matches(payload) is False

    @pytest.mark.parametrize(
        "code",
        [
            "await file('/p/topic-opus-security-DETAIL.md').text()",
            "await file('/p/topic-opus-security-DETAIL.md').json()",
            "require('fs').readFileSync('/p/topic-opus-security-DETAIL.md', 'utf8')",
            "await file(`${dir}/topic-opus-security-DETAIL.md`).lines()",
        ],
    )
    def test_a_subagent_script_reading_a_detail_artefact_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, code: str
    ) -> None:
        """PR #924 review: parity with Read and `cat`, which a subagent is denied too."""
        payload = _hook_input(ToolName.REPL, {"code": code}, Path("/p"))
        payload["agent_id"] = "a0123456789abcdef"

        assert handler.matches(payload) is True
        assert handler.handle(payload).decision == Decision.DENY

    def test_a_main_thread_inner_bash_call_is_left_to_the_bash_route(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        """The inner call fires its own PreToolUse:Bash, judged there."""
        payload = _hook_input(
            ToolName.REPL,
            {"code": "await $`git add /p/topic-opus-security-DETAIL.md`"},
            Path("/p"),
        )

        assert handler.matches(payload) is False

    def test_an_escaped_name_is_decoded_before_the_scan(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        payload = _hook_input(
            ToolName.REPL,
            {"code": "const d = 'topic-opus-security\\x2dDETAIL.md';"},
            Path("/p"),
        )

        assert handler.matches(payload) is True

    @pytest.mark.parametrize("code", [None, 7, ["topic-opus-security-DETAIL.md"]])
    def test_a_script_field_that_is_not_text_is_not_judged(
        self, handler: QuarantineArtefactReadGuardHandler, code: object
    ) -> None:
        payload = _hook_input(ToolName.REPL, {"code": code}, Path("/p"))

        assert handler.matches(payload) is False

    def test_the_guidance_says_a_computed_path_is_not_judged(
        self, handler: QuarantineArtefactReadGuardHandler
    ) -> None:
        guidance = handler.get_claude_md() or ""

        assert "REPL" in guidance
        assert "run time" in guidance
