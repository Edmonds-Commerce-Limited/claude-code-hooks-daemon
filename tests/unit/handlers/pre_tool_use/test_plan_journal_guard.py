"""Tests for PlanJournalGuardHandler (Plan 00461).

A journal entry reaches a plan's ``JOURNAL/`` day-file through
``mkplan.bash --journal`` and nothing else, because the tool reads the real UTC
clock and a hand-typed timestamp does not. Every route that wrote an entry by
hand in the session that prompted this plan, and every route the pre-merge
review found around the first version, is reproduced here and must be DENIED.

The allowances are just as load-bearing, because a guard that blocks the
remedy, an ordinary git operation or a read gets switched off:

* ``mkplan.bash --journal`` itself;
* ``git`` (``git mv`` of a plan folder into ``Completed/``, ``git add``);
* READING a day-file (``tail``, ``grep``, a read-only one-liner);
* an Edit that removes only conflict-marker lines, after a merge;
* an exact restore to the committed (HEAD) content, by Edit/Write or by
  ``git show HEAD:<path> > <path>`` (N524: every other change to existing
  journal content is denied, in a day-file or an entry file).
"""

import logging
import re
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from tests.support.unknown_verdict_asserts import assert_unknown_verdict

from claude_code_hooks_daemon.core.chain import HandlerChain
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.plan_journal_guard import (
    PlanJournalGuardHandler,
    conflict_checkout_paths,
)
from claude_code_hooks_daemon.utils.path_predicates import TextOrReason

PLAN_DIR = "CLAUDE/Plan"
LIVE_FOLDER = "00461-journal-entries-only"
ARCHIVED_FOLDER = "00300-old-work"
LIVE_DAYFILE = "00461-Journal-26-09-24.md"
ARCHIVED_DAYFILE = "00300-Journal-26-09-01.md"
WORKTREE = "untracked/worktrees/wt-a"
WORKTREE_FOLDER = "00500-worktree-plan"
WORKTREE_DAYFILE = "00500-Journal-26-09-24.md"
RULE_ID = "R-JOURNAL-HAND-WRITTEN-ENTRY"

LAST_LINE = "Plan 00461 created via `mkplan.bash`.\n"

EXISTING_JOURNAL = (
    "# Plan 00461 — Journal 26-09-24\n"
    "\n"
    "_Scaffolded by `mkplan.bash`; timestamps in this file are UTC._\n"
    "\n"
    "> ```\n"
    "> ## HH:MM · category · REF   — optional short title\n"
    "> ```\n"
    "\n"
    "## 13:30 · action · — — plan scaffolded\n"
    "\n" + LAST_LINE
)

NEW_ENTRY = "\n## 14:05 · finding · T1.1 — hand-typed\n\nThe clock was guessed.\n"

#: `<checkout>/untracked/scratch/ttl-60m/<unix>-journal-<N>-<4 hex>.md`: outside the four
#: folders the scratch guard refuses the very file this guard asks for.
BODY_FILE_RE = r"untracked/scratch/ttl-60m/\d{{10}}-journal-{number}-[0-9a-f]{{4}}\.md"


@pytest.fixture(autouse=True)
def mock_project_context() -> Any:
    """Handler instantiation reads ProjectContext; tests pin the root per case."""
    with patch("claude_code_hooks_daemon.core.project_context.ProjectContext.project_root") as mock:
        mock.return_value = Path("/tmp/test")
        yield mock


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    """Reset the shared DaemonDataLayer singleton around every test."""
    from claude_code_hooks_daemon.core.data_layer import reset_data_layer

    reset_data_layer()
    yield
    reset_data_layer()


def _deploy_scaffolder(plan_root: Path) -> None:
    plan_root.mkdir(parents=True, exist_ok=True)
    (plan_root / "mkplan.bash").write_text(
        "#!/usr/bin/env bash\n# Usage:\n#   mkplan.bash --journal <plan-number> ...\n"
        "#   mkplan.bash --resolve-conflict <day-file>\n"
    )
    (plan_root / "_JOURNAL_TEMPLATE_.md").write_text("# Plan {{PLAN_NUMBER}} — Journal\n")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The main checkout plus one git worktree, each with its own plan tree."""
    root = tmp_path.resolve()
    plan_root = root / PLAN_DIR
    _deploy_scaffolder(plan_root)

    live = plan_root / LIVE_FOLDER / "JOURNAL"
    live.mkdir(parents=True)
    (live / LIVE_DAYFILE).write_text(EXISTING_JOURNAL)
    (plan_root / LIVE_FOLDER / "PLAN.md").write_text("# Plan 00461: x\n")

    archived = plan_root / "Completed" / ARCHIVED_FOLDER / "JOURNAL"
    archived.mkdir(parents=True)
    (archived / ARCHIVED_DAYFILE).write_text(EXISTING_JOURNAL.replace("00461", "00300"))

    worktree_plan_root = root / WORKTREE / PLAN_DIR
    _deploy_scaffolder(worktree_plan_root)
    worktree_journal = worktree_plan_root / WORKTREE_FOLDER / "JOURNAL"
    worktree_journal.mkdir(parents=True)
    (worktree_journal / WORKTREE_DAYFILE).write_text(EXISTING_JOURNAL.replace("00461", "00500"))

    scratch = root / "untracked" / "scratch"
    scratch.mkdir(parents=True)
    (scratch / "journal.patch").write_text(
        f"--- a/{_relative_live()}\n+++ b/{_relative_live()}\n@@ -1 +1,2 @@\n x\n+y\n"
    )
    (scratch / "plan.patch").write_text(
        f"--- a/{PLAN_DIR}/{LIVE_FOLDER}/PLAN.md\n+++ b/{PLAN_DIR}/{LIVE_FOLDER}/PLAN.md\n"
    )
    return root


@pytest.fixture
def handler(project: Path) -> PlanJournalGuardHandler:
    """Handler wired as the registry wires it, with the plan workflow on."""
    instance = PlanJournalGuardHandler()
    instance._workspace_root = project
    instance._track_plans_in_project = PLAN_DIR
    instance._plan_qa = None
    return instance


def _live_path(project: Path) -> Path:
    return project / PLAN_DIR / LIVE_FOLDER / "JOURNAL" / LIVE_DAYFILE


def _archived_path(project: Path) -> Path:
    return project / PLAN_DIR / "Completed" / ARCHIVED_FOLDER / "JOURNAL" / ARCHIVED_DAYFILE


def _worktree_path(project: Path) -> Path:
    return project / WORKTREE / PLAN_DIR / WORKTREE_FOLDER / "JOURNAL" / WORKTREE_DAYFILE


def _edit(path: Path, old: str, new: str) -> dict[str, Any]:
    return {
        "tool_name": "Edit",
        "tool_input": {"file_path": str(path), "old_string": old, "new_string": new},
    }


def _write(path: Path, content: str) -> dict[str, Any]:
    return {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": content}}


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _append_edit(
    path: Path, addition: str = NEW_ENTRY, last_line: str = LAST_LINE
) -> dict[str, Any]:
    return _edit(path, last_line, last_line + addition)


def _relative_live() -> str:
    return f"{PLAN_DIR}/{LIVE_FOLDER}/JOURNAL/{LIVE_DAYFILE}"


def _live_journal_dir() -> str:
    return f"{PLAN_DIR}/{LIVE_FOLDER}/JOURNAL"


class TestInitialisation:
    def test_is_a_terminal_blocking_planning_handler(self) -> None:
        instance = PlanJournalGuardHandler()
        assert instance.name == "plan-journal-guard"
        assert instance.terminal is True
        assert "planning" in instance.tags
        assert "blocking" in instance.tags

    def test_declares_its_rule(self) -> None:
        rules = PlanJournalGuardHandler().get_rules()
        assert [rule.rule_id for rule in rules] == [RULE_ID]


class TestEditWriteSurfaceIsDenied:
    def test_edit_appending_an_entry_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        hook_input = _append_edit(_live_path(project))
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_write_creating_a_new_dayfile_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        new_file = _live_path(project).with_name("00461-Journal-26-09-25.md")
        hook_input = _write(new_file, "# Plan 00461 — Journal 26-09-25\n")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_write_that_adds_an_entry_to_an_existing_dayfile_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        assert handler.matches(_write(_live_path(project), EXISTING_JOURNAL + NEW_ENTRY)) is True

    def test_an_archived_plans_journal_is_covered_too(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        last_line = "Plan 00300 created via `mkplan.bash`.\n"
        hook_input = _append_edit(_archived_path(project), last_line=last_line)
        assert handler.matches(hook_input) is True
        assert "--journal 300 " in (handler.handle(hook_input).reason or "")

    @pytest.mark.parametrize(
        "addition",
        [
            "\n##  14:30 · finding · — two spaces\n",
            "\n##\t14:30 · finding · — a tab\n",
            "\n### 14:30 · finding · — a level-3 heading\n",
            "\n ## 14:30 · finding · — a leading space\n",
            "\n## 9:30 · finding · — one-digit hour\n",
            "\n## [14:30] finding\n",
            "\n## finding — no time at all\n",
            "\n**14:30 · finding**\n",
            "\n```\n## 14:30 · finding · — after an unclosed fence\n",
            "Addendum: the clock was wrong, it was 09:11.\n",
        ],
    )
    def test_any_added_line_is_denied_whatever_its_shape(
        self, handler: PlanJournalGuardHandler, project: Path, addition: str
    ) -> None:
        """M1: text appended under the last entry inherits its stamp."""
        assert handler.matches(_append_edit(_live_path(project), addition)) is True, addition

    def test_a_write_adding_an_untimed_paragraph_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        content = EXISTING_JOURNAL + "Addendum: one more thing.\n"
        assert handler.matches(_write(_live_path(project), content)) is True


class TestEditWriteSurfaceIsAllowed:
    def test_deletion_only_edit_removing_conflict_markers_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """After a merge of two appends, deleting the markers adds no line."""
        path = _live_path(project)
        path.write_text(
            EXISTING_JOURNAL
            + "<<<<<<< HEAD\n## 14:00 · action · — ours\n\nA.\n=======\n"
            + "## 14:02 · action · — theirs\n\nB.\n>>>>>>> branch\n"
        )
        assert handler.matches(_edit(path, "<<<<<<< HEAD\n", "")) is False

    def test_removing_every_marker_of_a_conflict_in_one_write_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """Only marker lines go; both sides' entries stay."""
        path = _live_path(project)
        ours = "## 14:00 · action · — ours\n\nA.\n"
        theirs = "## 14:02 · action · — theirs\n\nB.\n"
        path.write_text(
            EXISTING_JOURNAL + "<<<<<<< HEAD\n" + ours + "=======\n" + theirs + ">>>>>>> branch\n"
        )
        assert handler.matches(_write(path, EXISTING_JOURNAL + ours + theirs)) is False

    def test_edit_whose_old_string_is_absent_is_left_to_the_tool(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        hook_input = _edit(_live_path(project), "not in the file", "x" + NEW_ENTRY)
        assert handler.matches(hook_input) is False

    def test_plan_md_is_not_a_journal(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        plan_md = project / PLAN_DIR / LIVE_FOLDER / "PLAN.md"
        assert handler.matches(_write(plan_md, "# Plan\n" + NEW_ENTRY)) is False

    def test_a_non_dayfile_inside_journal_is_not_judged(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        notes = _live_path(project).with_name("notes.md")
        assert handler.matches(_write(notes, NEW_ENTRY)) is False

    def test_a_dayfile_outside_the_project_is_not_judged(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        elsewhere = project.parent / "unrelated" / PLAN_DIR / LIVE_FOLDER / "JOURNAL" / LIVE_DAYFILE
        assert handler.matches(_write(elsewhere, NEW_ENTRY)) is False


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(root), *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def committed(project: Path) -> Path:
    """The project as a git repository, with every journal committed at HEAD."""
    _git(project, "init", "-q")
    (project / ENTRY_DIR_REL).mkdir(parents=True)
    (project / ENTRY_REL).write_text(ENTRY_CONTENT)
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "base")
    return project


ENTRY_DIR_REL = f"{PLAN_DIR}/{LIVE_FOLDER}/JOURNAL/2026-09-24"
ENTRY_REL = f"{ENTRY_DIR_REL}/140501Z-finding-3fa2c1.md"
ENTRY_CONTENT = "## 14:05 · finding · T1.1 — stamped\n\nThe clock was read.\n"


class TestExistingJournalContentIsNeverRemovedOrRewritten:
    """N524 (ledger 00474): fail closed in the destructive direction.

    The guard once ALLOWED an Edit that removed lines from a day-file and then
    DENIED the Edit restoring them. Any change to existing journal content is
    denied now, except removing conflict markers and an exact restore to HEAD.
    """

    def test_an_edit_removing_lines_from_a_day_file_is_denied(
        self, handler: PlanJournalGuardHandler, committed: Path
    ) -> None:
        hook_input = _edit(_live_path(committed), LAST_LINE, "")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_the_deny_for_a_removal_names_the_restore_and_the_correction(
        self, handler: PlanJournalGuardHandler, committed: Path
    ) -> None:
        reason = handler.handle(_edit(_live_path(committed), LAST_LINE, "")).reason or ""
        assert f"git show HEAD:{_relative_live()} > {_relative_live()}" in reason
        assert "correction" in reason

    def test_an_edit_restoring_the_committed_content_is_allowed(
        self, handler: PlanJournalGuardHandler, committed: Path
    ) -> None:
        path = _live_path(committed)
        path.write_text(EXISTING_JOURNAL.replace(LAST_LINE, ""))
        hook_input = _edit(path, "plan scaffolded\n\n", "plan scaffolded\n\n" + LAST_LINE)
        assert handler.matches(hook_input) is False

    def test_a_bash_restore_from_head_is_allowed(
        self, handler: PlanJournalGuardHandler, committed: Path
    ) -> None:
        _live_path(committed).write_text(EXISTING_JOURNAL.replace(LAST_LINE, ""))
        command = f"git show HEAD:{_relative_live()} > {_relative_live()}"
        assert handler.matches(_bash(command, committed)) is False

    def test_a_bash_restore_of_an_entry_file_from_head_is_allowed(
        self, handler: PlanJournalGuardHandler, committed: Path
    ) -> None:
        (committed / ENTRY_REL).unlink()
        command = f"git show HEAD:{ENTRY_REL} > {ENTRY_REL}"
        assert handler.matches(_bash(command, committed)) is False

    @pytest.mark.parametrize(
        "command",
        [
            f"git show HEAD:{PLAN_DIR}/{LIVE_FOLDER}/PLAN.md > {_relative_live()}",
            f"git show HEAD~1:{_relative_live()} > {_relative_live()}",
            f"git show HEAD:{_relative_live()} >> {_relative_live()}",
            f"git show HEAD:{_relative_live()} > {_relative_live()} && echo x >> {_relative_live()}",
        ],
    )
    def test_anything_but_an_exact_restore_from_head_is_denied(
        self, handler: PlanJournalGuardHandler, committed: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, committed)) is True, command

    def test_a_write_restoring_a_deleted_entry_file_to_head_is_allowed(
        self, handler: PlanJournalGuardHandler, committed: Path
    ) -> None:
        (committed / ENTRY_REL).unlink()
        assert handler.matches(_write(committed / ENTRY_REL, ENTRY_CONTENT)) is False

    def test_without_git_any_removal_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """No HEAD to compare with: fail closed."""
        assert handler.matches(_edit(_live_path(project), LAST_LINE, "")) is True

    def test_dropping_one_side_of_a_conflict_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """Only marker lines may go; `--resolve-conflict` keeps both sides."""
        path = _live_path(project)
        path.write_text(
            EXISTING_JOURNAL
            + "<<<<<<< HEAD\n## 14:00 · action · — ours\n\nA.\n=======\n"
            + "## 14:02 · action · — theirs\n\nB.\n>>>>>>> branch\n"
        )
        hook_input = _edit(path, "=======\n## 14:02 · action · — theirs\n\nB.\n", "")
        assert handler.matches(hook_input) is True
        assert "--resolve-conflict" in (handler.handle(hook_input).reason or "")

    def test_reordering_two_entries_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        path = _live_path(project)
        first = "## 14:02 · action · — theirs\n\nB.\n"
        second = "## 14:00 · action · — ours\n\nA.\n"
        path.write_text(EXISTING_JOURNAL + "\n" + first + "\n" + second)
        hook_input = _edit(path, first + "\n" + second, second + "\n" + first)
        assert handler.matches(hook_input) is True

    def test_a_same_line_redaction_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        assert handler.matches(_edit(_live_path(project), "created via", "made via")) is True

    def test_a_same_count_heading_rewrite_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        content = EXISTING_JOURNAL.replace(
            "## 13:30 · action · — — plan scaffolded", "## 15:00 · finding · — replaced"
        )
        assert handler.matches(_write(_live_path(project), content)) is True


class TestEntryFiles:
    """Plan 00543: one file per entry in `JOURNAL/YYYY-MM-DD/`."""

    def test_a_write_creating_an_entry_file_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        hook_input = _write(project / ENTRY_REL, ENTRY_CONTENT)
        assert handler.matches(hook_input) is True
        assert "--journal 461 " in (handler.handle(hook_input).reason or "")

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("The clock was read.\n", "The clock was read.\nMore.\n"),
            ("The clock was read.\n", "The clock was guessed.\n"),
            ("The clock was read.\n", ""),
        ],
    )
    def test_any_edit_of_an_existing_entry_file_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, old: str, new: str
    ) -> None:
        path = project / ENTRY_REL
        path.parent.mkdir(parents=True)
        path.write_text(ENTRY_CONTENT)
        assert handler.matches(_edit(path, old, new)) is True

    def test_an_archived_plans_entry_file_is_covered(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        path = _archived_path(project).parent / "2026-09-01" / "090000Z-action-000000.md"
        hook_input = _write(path, ENTRY_CONTENT)
        assert "--journal 300 " in (handler.handle(hook_input).reason or "")

    @pytest.mark.parametrize(
        "command",
        [
            f"echo x > {ENTRY_REL}",
            f"cat > {ENTRY_DIR_REL}/$(date -u +%H%M%S)Z-action-abc123.md <<'EOF'\nx\nEOF",
            f"echo x > {_live_journal_dir()}/$(date -u +%F)/120000Z-action-abc123.md",
            f"echo x > {_live_journal_dir()}/$DAY/entry.md",
            f"cd {_live_journal_dir()} && echo x > $(date -u +%F)/entry.md",
        ],
    )
    def test_a_bash_write_into_an_entry_folder_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, project)) is True, command


class TestWorktreeJournals:
    """B1: sub-agents in a worktree send their hooks to the MAIN daemon."""

    def test_an_edit_to_a_worktree_dayfile_is_denied_naming_that_checkouts_script(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        last_line = "Plan 00500 created via `mkplan.bash`.\n"
        hook_input = _append_edit(_worktree_path(project), last_line=last_line)

        assert handler.matches(hook_input) is True
        reason = handler.handle(hook_input).reason or ""
        worktree_root = project / WORKTREE
        assert f"{worktree_root}/{PLAN_DIR}/mkplan.bash --journal 500 " in reason
        assert re.search(
            re.escape(str(worktree_root)) + "/" + BODY_FILE_RE.format(number=500), reason
        )

    def test_a_relative_bash_append_from_the_worktree_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        relative = f"{PLAN_DIR}/{WORKTREE_FOLDER}/JOURNAL/{WORKTREE_DAYFILE}"
        hook_input = _bash(f"echo '## 14:30' >> {relative}", project / WORKTREE)
        assert handler.matches(hook_input) is True

    def test_an_absolute_bash_append_into_the_worktree_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        hook_input = _bash(f"echo '## 14:30' >> {_worktree_path(project)}", project)
        assert handler.matches(hook_input) is True

    def test_a_worktree_without_the_scaffolder_stands_down(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        (project / WORKTREE / PLAN_DIR / "mkplan.bash").unlink()
        last_line = "Plan 00500 created via `mkplan.bash`.\n"
        assert handler.matches(_append_edit(_worktree_path(project), last_line=last_line)) is False


class TestBashSurfaceIsDenied:
    @pytest.mark.parametrize(
        "command",
        [
            f"cat >> {_relative_live()} <<'EOF'\n## 14:05 · action · —\n\nbody\nEOF",
            f"cat <<'EOF' >> {_relative_live()}\n## 14:05 · action · —\nEOF",
            f"echo '## 14:05 · action · —' | tee -a {_relative_live()}",
            f"printf '\\n## 14:05 · action · —\\n' >> {_relative_live()}",
            f"echo x > {_relative_live()}",
            f"cp untracked/scratch/entry.md {_relative_live()}",
            f"mv untracked/scratch/entry.md {_relative_live()}",
            f"dd if=untracked/scratch/entry.md of={_relative_live()}",
            # Another branch's copy, not an exact restore to HEAD (N524).
            f"git show other:{_relative_live()} > {_relative_live()}",
            "python3 -c \"open('" + _relative_live() + "', 'a').write('## 14:05 · action · —')\"",
            "python3 -c \"from pathlib import Path; Path('"
            + _relative_live()
            + "').write_text('x')\"",
            f"python3 -c \"open('{_relative_live()}', mode='w').write('x')\"",
            f"/usr/bin/python3 -c \"open('{_relative_live()}', 'a').write('x')\"",
            f"perl -pi -e 's/a/b/' {_relative_live()}",
            f"sed -i 's/a/b/' {_relative_live()}",
            f'bash -c "echo x >> {_relative_live()}"',
        ],
    )
    def test_hand_write_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        hook_input = _bash(command, project)
        assert handler.matches(hook_input) is True, command
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_absolute_path_is_denied(self, handler: PlanJournalGuardHandler, project: Path) -> None:
        command = f"echo x >> {_live_path(project)}"
        assert handler.matches(_bash(command, project / "src")) is True

    def test_a_write_hidden_after_an_unrelated_git_segment_is_still_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        command = f"git status && cp untracked/scratch/e.md {_relative_live()}"
        assert handler.matches(_bash(command, project)) is True


class TestUnplaceableDestinationsWarn:
    """Plan 00478: a destination the resolver cannot place warns, and does not deny."""

    @pytest.mark.parametrize(
        "command",
        [
            f"cd {_live_journal_dir()} && cat >> {LIVE_DAYFILE} <<'EOF'\n## 14:05\nEOF",
            f"cd {_live_journal_dir()}; echo x >> {LIVE_DAYFILE}",
            f"(cd {_live_journal_dir()} && echo x >> {LIVE_DAYFILE})",
            f"pushd {_live_journal_dir()} && echo x >> {LIVE_DAYFILE}",
            f"cat >> {_live_journal_dir()}/00461-Journal-$(date -u +%y-%m-%d).md <<'EOF'\nx\nEOF",
            f"echo x >> {_live_journal_dir()}/00461-Journal-`date -u +%y-%m-%d`.md",
            f"echo x >> {_live_journal_dir()}/*.md",
            f"echo x >> $PLANS/{LIVE_FOLDER}/JOURNAL/{LIVE_DAYFILE}",
            f"cat > {_live_journal_dir()}/$(date -u +%F)/$(date -u +%H%M%SZ)-note.md <<'EOF'\nx\nEOF",
            f"echo x | tee -a {_live_journal_dir()}/$(date -u +%F)/a.md untracked/scratch/b.md",
            f"echo x | tee -a untracked/scratch/$N.md {_live_journal_dir()}/{LIVE_DAYFILE}",
        ],
    )
    def test_a_literal_journal_part_before_the_unresolved_one_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        result = handler.handle(_bash(command, project))
        assert result.decision == Decision.DENY, command

    @pytest.mark.parametrize(
        "command",
        [
            f'cd {_live_journal_dir()} && echo x >> "$F"',
        ],
    )
    def test_is_allowed_with_an_advisory(
        self,
        handler: PlanJournalGuardHandler,
        project: Path,
        command: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        hook_input = _bash(command, project)
        assert handler.matches(hook_input) is True, command
        result = handler.handle(hook_input)
        assert_unknown_verdict(result, caplog, "plan_journal_guard", "run time", "mkplan.bash")

    @pytest.mark.parametrize(
        "command",
        [
            # An unplaced destination first, then a literal day-file: the literal one denies.
            f'cd {_live_journal_dir()} && echo x >> "$F"; echo y >> {{abs}}/{LIVE_DAYFILE}',
            f"echo x >> {_live_journal_dir()}/*.md; echo y >> {_live_journal_dir()}/{LIVE_DAYFILE}",
            f"echo y >> {_live_journal_dir()}/{LIVE_DAYFILE}; echo x >> {_live_journal_dir()}/*.md",
        ],
    )
    def test_a_literal_day_file_beside_an_unplaced_one_still_denies(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        command = command.replace("{abs}", f"{project}/{_live_journal_dir()}")
        result = handler.handle(_bash(command, project))
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            f"cd {_live_journal_dir()} && tail -n 5 {LIVE_DAYFILE}",
            "cd untracked/scratch && echo x > note.md",
            f"ls {_live_journal_dir()}/*.md > untracked/scratch/list.txt",
            "echo x > untracked/scratch/$NAME.md",
            f"ls {_live_journal_dir()} > untracked/scratch/$NAME.txt",
        ],
    )
    def test_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, project)) is False, command

    @pytest.mark.parametrize(
        "command",
        [
            f"echo $'it\\'s' && echo '## 14:05' >> {_relative_live()}",
            f"echo $'it\\'s' && cd {_live_journal_dir()} && echo x >> \"$F\"",
            # Bash refuses this unterminated quote, but the analysis cannot
            # tell that from text it misreads, and it names a day-file.
            f"python3 -c \"open('{_relative_live()}', 'a').write('x')",
            f"echo $'it && echo x >> {_relative_live()}",
        ],
    )
    def test_text_the_tokeniser_cannot_read_is_denied_when_it_names_a_journal(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        """Plan 00466 N120: shlex cannot read ``$'it\\'s'``, which bash runs
        with everything after it. Unreadable text may write anywhere, so it
        denies when it names a day-file or a ``JOURNAL/`` directory."""
        assert handler.matches(_bash(command, project)) is True, command

    def test_unreadable_text_naming_a_journal_warns(
        self,
        handler: PlanJournalGuardHandler,
        project: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Plan 00478: text the analysis could not read is an unknown, not a deny."""
        command = f"echo $'it && echo x >> {_relative_live()}"
        result = handler.handle(_bash(command, project))
        assert_unknown_verdict(result, caplog, "plan_journal_guard", "could not read")

    def test_unreadable_text_beside_a_literal_day_file_still_denies(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        command = (
            f"echo $'it\\'s' && echo '## 14:05' >> {_relative_live()}\n"
            f"echo y >> {project}/{_live_journal_dir()}/{LIVE_DAYFILE}"
        )
        result = handler.handle(_bash(command, project))
        assert result.decision == Decision.DENY

    def test_unreadable_text_that_names_no_journal_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        output = project / "untracked" / "scratch" / "n.txt"
        command = f"grep -c x {_relative_live()} > {output}\necho $'it\\'s'"
        assert handler.matches(_bash(command, project)) is False

    def test_an_absolute_destination_after_cd_is_placed_not_failed_closed(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        output = project / "untracked" / "scratch" / "n.txt"
        command = f"cd {_live_journal_dir()} && grep -c x {LIVE_DAYFILE} > {output}"
        assert handler.matches(_bash(command, project)) is False


class TestWrappersAndOtherWriters:
    """m1: the writer behind a wrapper, stdin program, patch or link."""

    @pytest.mark.parametrize(
        "command",
        [
            f'timeout 5 bash -c "echo x >> {_relative_live()}"',
            f"nohup sh -c 'echo x >> {_relative_live()}'",
            f"nice -n 5 sed -i 's/a/b/' {_relative_live()}",
            f"stdbuf -oL sed -i 's/a/b/' {_relative_live()}",
            f"time sed -i 's/a/b/' {_relative_live()}",
            f"uv run python -c \"open('{_relative_live()}', 'a').write('x')\"",
            f"poetry run python -c \"open('{_relative_live()}', 'a').write('x')\"",
            f"python3 - <<'EOF'\nopen('{_relative_live()}', 'a').write('x')\nEOF",
            f"python3 <<EOF\nopen('{_relative_live()}', 'a').write('x')\nEOF",
            f"awk -i inplace '{{print}}' {_relative_live()}",
            f"gawk -i inplace -v x=1 '{{print}}' {_relative_live()}",
            "git apply untracked/scratch/journal.patch",
            "patch -p1 < untracked/scratch/journal.patch",
            "patch -p1 -i untracked/scratch/journal.patch",
            f"ln -sf /tmp/x {_relative_live()}",
            f"rsync untracked/scratch/x.md {_relative_live()}",
            f"echo x | sponge -a {_relative_live()}",
        ],
    )
    def test_is_denied(self, handler: PlanJournalGuardHandler, project: Path, command: str) -> None:
        assert handler.matches(_bash(command, project)) is True, command

    def test_a_patch_that_touches_no_journal_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        assert handler.matches(_bash("git apply untracked/scratch/plan.patch", project)) is False


class TestReadsAreNotDenied:
    """m2: a write signal elsewhere in a program does not make a read a write."""

    @pytest.mark.parametrize(
        "command",
        [
            f"python3 -c \"print(open('{_relative_live()}').read())\"",
            f"python3 -c \"print(open('{_relative_live()}').read().count('a'))\"",
            f"python3 -c \"import sys; sys.stdout.write(open('{_relative_live()}').read())\"",
            f"python3 -c \"print(len(open('{_relative_live()}').read()) > 3)\"",
            f'bash -c "wc -l {_relative_live()} > untracked/scratch/n.txt"',
            f"perl -Ilib script.pl {_relative_live()}",
            f"perl -Mlib=x script.pl {_relative_live()}",
            f"awk 'NR>=1 && NR<=20' {_relative_live()}",
            f"sed -n '1,5p' {_relative_live()}",
            f"cat > untracked/scratch/notes.md <<EOF\npython3 -c \"open('{_relative_live()}', 'a').write('x')\"\nEOF",
            f"cat > untracked/scratch/notes.md <<'EOF'\necho x >> {_relative_live()}\nEOF",
        ],
    )
    def test_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, project)) is False, command


class TestBashSurfaceIsAllowed:
    @pytest.mark.parametrize(
        "command",
        [
            f"{PLAN_DIR}/mkplan.bash --journal 461 finding untracked/scratch/e.md --title 'x'",
            f"bash {PLAN_DIR}/mkplan.bash --journal 461 action untracked/scratch/e.md",
            f"{PLAN_DIR}/mkplan.bash --journal 461 action untracked/scratch/e.md "
            f"&& tail -n 5 {_relative_live()}",
            f"git mv {PLAN_DIR}/{LIVE_FOLDER} {PLAN_DIR}/Completed/",
            f"git mv {_relative_live()} {_live_journal_dir()}/00461-Journal-26-09-23.md",
            f"git add {_relative_live()} && git commit -m 'journal'",
            f"tail -n 40 {_relative_live()}",
            f"grep -n 'rate limit' {_relative_live()}",
            f"cat {_relative_live()} > untracked/scratch/copy.md",
            f"mkdir -p {_live_journal_dir()}",
            f"echo x >> {_live_journal_dir()}/notes.md",
            f"echo x >> {PLAN_DIR}/JOURNAL/{LIVE_DAYFILE}",
            f"env ; tail -n 5 {_relative_live()}",
            f"ruby -w {_relative_live()}",
            "echo 'no journal here' > untracked/scratch/x.md",
        ],
    )
    def test_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, project)) is False, command


class TestMovingAStampedEntryBetweenCheckouts:
    """Plan 00650 Task 2.5(c): a pure move of an entry file is not a hand-written entry.

    A coordinator stamped an entry with the scaffolder in the main checkout,
    then needed it in a worktree. Nothing about moving the file writes a new
    stamp or changes a byte, but the guard saw a write into a journal folder
    and refused. Only a plain `mv` of an existing, never-committed ENTRY file to
    the same plan-relative path in another checkout is allowed; a copy, a new
    path, a changed name, a legacy day-file, a flag and a chain all stay denied.
    """

    @pytest.fixture
    def stamped(self, project: Path) -> Path:
        """An already-stamped entry file in the main checkout, plus the worktree folder."""
        source = project / ENTRY_REL
        source.parent.mkdir(parents=True)
        source.write_text(ENTRY_CONTENT)
        (project / WORKTREE / ENTRY_DIR_REL).mkdir(parents=True)
        return source

    def _destination(self, project: Path) -> Path:
        return project / WORKTREE / ENTRY_REL

    def test_mv_main_to_worktree_same_relative_path_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        hook_input = _bash(f"mv {stamped} {self._destination(project)}", project)
        assert handler.matches(hook_input) is False

    def test_mv_worktree_to_main_is_allowed(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        destination = self._destination(project)
        stamped.rename(destination)
        hook_input = _bash(f"mv {destination} {stamped}", project)
        assert handler.matches(hook_input) is False

    def test_relative_paths_from_the_checkout_roots_are_allowed(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        hook_input = _bash(f"mv {ENTRY_REL} {WORKTREE}/{ENTRY_REL}", project)
        assert handler.matches(hook_input) is False

    @pytest.mark.parametrize("flag", ["-f", "-n", "-t", "--force"])
    def test_a_flag_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path, flag: str
    ) -> None:
        hook_input = _bash(f"mv {flag} {stamped} {self._destination(project)}", project)
        assert handler.matches(hook_input) is True

    def test_cp_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        hook_input = _bash(f"cp {stamped} {self._destination(project)}", project)
        assert handler.matches(hook_input) is True

    def test_a_different_file_name_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        renamed = self._destination(project).with_name("140502Z-finding-3fa2c1.md")
        assert handler.matches(_bash(f"mv {stamped} {renamed}", project)) is True

    def test_a_file_name_without_the_stamped_shape_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        unstamped = stamped.with_name("notes.md")
        stamped.rename(unstamped)
        destination = self._destination(project).with_name("notes.md")
        assert handler.matches(_bash(f"mv {unstamped} {destination}", project)) is True

    def test_a_different_plan_folder_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        other = project / WORKTREE / PLAN_DIR / WORKTREE_FOLDER / "JOURNAL" / "2026-09-24"
        other.mkdir(parents=True)
        assert handler.matches(_bash(f"mv {stamped} {other / stamped.name}", project)) is True

    def test_a_destination_that_already_exists_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        destination = self._destination(project)
        destination.write_text("## 14:05 · finding · T1.1 — other\n")
        assert handler.matches(_bash(f"mv {stamped} {destination}", project)) is True

    def test_a_missing_source_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        source = project / ENTRY_REL
        hook_input = _bash(f"mv {source} {self._destination(project)}", project)
        assert handler.matches(hook_input) is True

    def test_a_source_the_head_commit_holds_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        hook_input = _bash(f"mv {stamped} {self._destination(project)}", project)
        with patch.object(handler, "_head_text", return_value=ENTRY_CONTENT):
            assert handler.matches(hook_input) is True

    def test_a_legacy_day_file_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        source = _live_path(project)
        destination = project / WORKTREE / PLAN_DIR / LIVE_FOLDER / "JOURNAL" / LIVE_DAYFILE
        destination.parent.mkdir(parents=True)
        assert handler.matches(_bash(f"mv {source} {destination}", project)) is True

    def test_a_chained_command_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        destination = self._destination(project)
        hook_input = _bash(f"mv {stamped} {destination} && echo x >> {destination}", project)
        assert handler.matches(hook_input) is True

    def test_a_move_within_one_checkout_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        elsewhere = stamped.parent.parent / "2026-09-25" / stamped.name
        assert handler.matches(_bash(f"mv {stamped} {elsewhere}", project)) is True

    def test_a_destination_built_at_run_time_is_not_allowed(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        destination = f"{project / WORKTREE}/{ENTRY_DIR_REL}/$(date -u +%H%M%S)Z-x.md"
        command = f"mv {stamped} {destination}"
        assert handler._is_entry_move(command, str(project), PLAN_DIR) is False

    def test_a_move_out_of_the_journal_into_scratch_stays_allowed_or_denied_as_before(
        self, handler: PlanJournalGuardHandler, project: Path, stamped: Path
    ) -> None:
        hook_input = _bash(f"mv {stamped} untracked/scratch/{stamped.name}", project)
        assert handler.matches(hook_input) is False


class TestConflictCheckoutAdvisory:
    """`git checkout --ours/--theirs` of a day-file discards the other side's entries.

    Advisory, not a deny (ledger 00474 N345): the discarded entries stay in the
    other commit, so the loss is recoverable, and keeping one side is sometimes
    exactly what is wanted. The advisory names `mkplan.bash --resolve-conflict`.
    """

    @pytest.mark.parametrize(
        "command",
        [
            f"git checkout --ours {_relative_live()}",
            f"git checkout --theirs {_relative_live()}",
            f"git checkout --ours -- {_relative_live()}",
            f"git checkout --theirs -- README.md {_relative_live()}",
            f"git restore --ours {_relative_live()}",
            f"git -C . checkout --ours {_relative_live()}",
            f"git add -A && git checkout --ours {_relative_live()}",
            f"git checkout --ours 'CLAUDE/Plan/{LIVE_FOLDER}/JOURNAL/{LIVE_DAYFILE}'",
        ],
    )
    def test_names_resolve_conflict_and_does_not_deny(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        hook_input = _bash(command, project)

        assert handler.matches(hook_input) is True, command
        result = handler.handle(hook_input)

        assert result.decision == Decision.ALLOW
        advice = "\n".join(result.context)
        assert f"{project}/{PLAN_DIR}/mkplan.bash --resolve-conflict" in advice
        assert _relative_live() in advice
        assert "discards" in advice

    def test_the_worktrees_script_is_named_for_a_worktree_day_file(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        worktree = project / WORKTREE
        command = f"git checkout --theirs {PLAN_DIR}/{WORKTREE_FOLDER}/JOURNAL/{WORKTREE_DAYFILE}"

        hook_input = _bash(command, worktree)

        assert handler.matches(hook_input) is True
        advice = "\n".join(handler.handle(hook_input).context)
        assert f"{worktree}/{PLAN_DIR}/mkplan.bash --resolve-conflict" in advice

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout --ours README.md",
            f"git checkout main -- {_relative_live()}",
            f"git checkout {_relative_live()}",
            f"git add {_relative_live()}",
            f"git diff --ours {_relative_live()}",
            f"git merge --no-ff other && tail -n 5 {_relative_live()}",
            f"{PLAN_DIR}/mkplan.bash --resolve-conflict {_relative_live()}",
            f"bash {PLAN_DIR}/mkplan.bash --resolve-conflict {_relative_live()}",
            f"git checkout --ours {PLAN_DIR}/{LIVE_FOLDER}/PLAN.md",
        ],
    )
    def test_everything_else_is_left_alone(
        self, handler: PlanJournalGuardHandler, project: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, project)) is False, command

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("git checkout --ours a.md", [(None, "a.md")]),
            ("git checkout --theirs -- a.md b.md", [(None, "a.md"), (None, "b.md")]),
            ("git -C sub checkout --ours a.md", [("sub", "a.md")]),
            ("git -c core.x=1 restore --theirs a.md", [(None, "a.md")]),
            ("git add . ; git checkout --ours a.md | cat", [(None, "a.md")]),
            ("git checkout a.md", []),
            ("git status --ours", []),
            ("git", []),
            ("echo git checkout --ours a.md", []),
            ("git checkout --ours 'unclosed a.md", []),
        ],
    )
    def test_conflict_checkout_paths(
        self, command: str, expected: list[tuple[str | None, str]]
    ) -> None:
        assert conflict_checkout_paths(command) == expected

    def test_a_git_directory_is_joined_to_the_cwd(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        command = f"git -C {project} checkout --ours {_relative_live()}"

        assert handler.matches(_bash(command, Path("/elsewhere"))) is True

    def test_a_relative_git_directory_is_joined_to_the_cwd(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        command = f"git -C {WORKTREE} checkout --ours {PLAN_DIR}/{WORKTREE_FOLDER}/JOURNAL/{WORKTREE_DAYFILE}"

        assert handler.matches(_bash(command, project)) is True

    def test_stands_down_when_the_scaffolder_has_no_resolve_conflict_mode(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        (project / PLAN_DIR / "mkplan.bash").write_text(
            "#!/usr/bin/env bash\n#   mkplan.bash --journal <plan-number> ...\n"
        )

        hook_input = _bash(f"git checkout --ours {_relative_live()}", project)

        assert handler.matches(hook_input) is False

    def test_a_hand_edit_is_still_denied_not_advised(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        hook_input = _bash(f"echo x >> {_relative_live()}", project)

        assert handler.handle(hook_input).decision == Decision.DENY


class TestCommandShapes:
    @pytest.mark.parametrize(
        "command",
        [
            f"FOO=1 python3 -c \"open('{_relative_live()}', 'a').write('x')\"",
            f"sudo sed -i 's/a/b/' {_relative_live()}",
            f"sudo -E sed -i 's/a/b/' {_relative_live()}",
            f"sed -i 's/a/b/' {_relative_live()} && echo $'it\\'s done'",
            f"sed --in-place 's/a/b/' {_relative_live()}",
            f"sed -i.bak 's/a/b/' {_relative_live()}",
            f"env python3 -c \"open('{_relative_live()}', 'a').write('x')\"",
            f'perl -ne \'open(my $f, ">>", "{_relative_live()}")\' x',
            f"ruby -e \"File.write('{_relative_live()}', 'x')\"",
            f"node --eval \"require('fs').appendFileSync('{_relative_live()}', 'x')\"",
            f"awk '{{print > \"{_relative_live()}\"}}' untracked/scratch/body.md",
        ],
    )
    def test_is_denied(self, handler: PlanJournalGuardHandler, project: Path, command: str) -> None:
        assert handler.matches(_bash(command, project)) is True, command

    def test_home_relative_path_in_a_program_is_resolved(
        self, handler: PlanJournalGuardHandler, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(project))
        command = f"python3 -c \"open('~/{_relative_live()}', 'a').write('x')\""
        assert handler.matches(_bash(command, project)) is True

    def test_another_users_home_is_not_resolved(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        command = f"python3 -c \"open('~someone/{_relative_live()}', 'a').write('x')\""
        assert handler.matches(_bash(command, project)) is False

    def test_relative_path_without_cwd_cannot_be_placed(
        self, handler: PlanJournalGuardHandler
    ) -> None:
        command = f"python3 -c \"open('{_relative_live()}', 'a').write('x')\""
        assert handler.matches({"tool_name": "Bash", "tool_input": {"command": command}}) is False


class TestUnreadableState:
    def test_edit_of_a_missing_dayfile_is_left_to_the_tool(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        missing = _live_path(project).with_name("00461-Journal-26-09-25.md")
        assert handler.matches(_edit(missing, "x", "x" + NEW_ENTRY)) is False

    def test_edit_with_no_file_path_is_ignored(self, handler: PlanJournalGuardHandler) -> None:
        assert handler.matches({"tool_name": "Edit", "tool_input": {}}) is False

    def test_a_stray_undecodable_byte_does_not_blind_the_guard(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        _live_path(project).write_bytes(b"\xff\n" + EXISTING_JOURNAL.encode("utf-8"))
        assert handler.matches(_append_edit(_live_path(project))) is True

    def test_unreadable_dayfile_is_not_judged(
        self, handler: PlanJournalGuardHandler, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The Edit tool meets the same error itself, so there is nothing to count."""
        _refuse_to_read(handler, monkeypatch, LIVE_DAYFILE)
        assert handler.matches(_append_edit(_live_path(project))) is False

    def test_unstattable_dayfile_is_not_judged(
        self, handler: PlanJournalGuardHandler, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(handler, "_file_state", lambda path: None)
        assert handler.matches(_append_edit(_live_path(project))) is False

    def test_unreadable_scaffolder_stands_the_guard_down(
        self, handler: PlanJournalGuardHandler, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Unable to confirm the remedy exists, the guard does not name it."""
        _refuse_to_read(handler, monkeypatch, "mkplan.bash")
        assert handler.matches(_append_edit(_live_path(project))) is False


def _refuse_to_read(
    handler: PlanJournalGuardHandler, monkeypatch: pytest.MonkeyPatch, basename: str
) -> None:
    """Make one file unreadable through the handler's read seam, as EACCES would.

    A seam rather than chmod: the suite may run as root, which reads a mode-000
    file regardless.
    """
    real = handler._read_text

    def refusing(path: Path) -> TextOrReason:
        if path.name == basename:
            return TextOrReason(reason="[Errno 13] Permission denied")
        return real(path)

    monkeypatch.setattr(handler, "_read_text", refusing)


class TestDenyMessage:
    def test_names_the_rule(self, handler: PlanJournalGuardHandler, project: Path) -> None:
        reason = handler.handle(_append_edit(_live_path(project))).reason or ""
        assert RULE_ID in reason

    def test_names_the_exact_command_with_absolute_paths(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """m7: a relative command fails from a cwd that has moved."""
        reason = handler.handle(_append_edit(_live_path(project))).reason or ""
        assert f"{project}/{PLAN_DIR}/mkplan.bash --journal 461 " in reason
        assert re.search(re.escape(str(project)) + "/" + BODY_FILE_RE.format(number=461), reason)

    def test_each_deny_prints_a_fresh_body_file(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """M3: a fixed name trips the clobber guard on the second entry."""
        pattern = re.escape(str(project)) + "/" + BODY_FILE_RE.format(number=461)
        first = re.search(pattern, handler.handle(_append_edit(_live_path(project))).reason or "")
        second = re.search(pattern, handler.handle(_append_edit(_live_path(project))).reason or "")
        assert first is not None and second is not None
        assert first.group(0) != second.group(0)

    def test_first_fire_carries_the_rules_teaching_text(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        (rule,) = handler.get_rules()
        reason = handler.handle(_append_edit(_live_path(project))).reason or ""
        assert rule.verbose in reason

    def test_bash_deny_names_the_command_too(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        reason = handler.handle(_bash(f"echo x >> {_relative_live()}", project)).reason or ""
        assert f"{project}/{PLAN_DIR}/mkplan.bash --journal 461 " in reason

    def test_second_fire_is_terse_but_keeps_the_command(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        hook_input = _append_edit(_live_path(project))
        hook_input["transcript_path"] = "/tmp/transcript.jsonl"
        first = handler.handle(hook_input).reason or ""
        second = handler.handle(hook_input).reason or ""
        assert len(second) < len(first)
        assert "--journal 461 " in second


class TestGate:
    """Same condition as plan_number_helper: never name a tool that is not there."""

    def test_plan_workflow_disabled(self, handler: PlanJournalGuardHandler, project: Path) -> None:
        handler._track_plans_in_project = None
        assert handler.matches(_append_edit(_live_path(project))) is False

    def test_scaffolder_absent(self, handler: PlanJournalGuardHandler, project: Path) -> None:
        (project / PLAN_DIR / "mkplan.bash").unlink()
        assert handler.matches(_append_edit(_live_path(project))) is False

    def test_scaffolder_without_journal_mode(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """A client still on a pre-v3.66.0 scaffolder has no --journal to use."""
        (project / PLAN_DIR / "mkplan.bash").write_text("#!/usr/bin/env bash\necho old\n")
        assert handler.matches(_append_edit(_live_path(project))) is False

    def test_journal_template_absent(self, handler: PlanJournalGuardHandler, project: Path) -> None:
        """`--journal` dies without the template, so it cannot be the remedy."""
        (project / PLAN_DIR / "_JOURNAL_TEMPLATE_.md").unlink()
        assert handler.matches(_append_edit(_live_path(project))) is False

    @pytest.mark.parametrize(("enabled", "mode"), [(False, "advise"), (True, "off")])
    def test_journalling_switched_off(
        self, handler: PlanJournalGuardHandler, project: Path, enabled: bool, mode: str
    ) -> None:
        handler._plan_qa = _policy(enabled=enabled, mode=mode)
        assert handler.matches(_append_edit(_live_path(project))) is False

    def test_a_non_default_journal_dir_stands_the_guard_down(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        """`--journal` always writes into `JOURNAL/`, so it is no remedy for `LOG/`."""
        handler._plan_qa = _policy(dir_name="LOG")
        log_dir = project / PLAN_DIR / LIVE_FOLDER / "LOG"
        log_dir.mkdir()
        (log_dir / LIVE_DAYFILE).write_text(EXISTING_JOURNAL)
        assert handler.matches(_append_edit(log_dir / LIVE_DAYFILE)) is False
        assert handler.matches(_append_edit(_live_path(project))) is False

    def test_default_journal_policy_is_active(
        self, handler: PlanJournalGuardHandler, project: Path
    ) -> None:
        handler._plan_qa = _policy()
        assert handler.matches(_append_edit(_live_path(project))) is True

    def test_other_tools_are_ignored(self, handler: PlanJournalGuardHandler) -> None:
        assert handler.matches({"tool_name": "Read", "tool_input": {}}) is False

    def test_bash_without_a_command_is_ignored(self, handler: PlanJournalGuardHandler) -> None:
        assert handler.matches({"tool_name": "Bash", "tool_input": {}}) is False


class TestStandingDownIsLogged:
    """m3: a guard that switches itself off must say so, once."""

    @pytest.mark.parametrize(
        ("break_it", "expected"),
        [
            (
                lambda root: (root / PLAN_DIR / "_JOURNAL_TEMPLATE_.md").unlink(),
                "_JOURNAL_TEMPLATE_",
            ),
            (lambda root: (root / PLAN_DIR / "mkplan.bash").unlink(), "mkplan.bash"),
            (
                lambda root: (root / PLAN_DIR / "mkplan.bash").write_text("echo old\n"),
                "--journal",
            ),
        ],
    )
    def test_a_missing_remedy_is_logged_once(
        self,
        handler: PlanJournalGuardHandler,
        project: Path,
        caplog: pytest.LogCaptureFixture,
        break_it: Any,
        expected: str,
    ) -> None:
        break_it(project)
        with caplog.at_level(logging.INFO):
            handler.matches(_append_edit(_live_path(project)))
            handler.matches(_append_edit(_live_path(project)))
        messages = [
            r.getMessage() for r in caplog.records if "plan_journal_guard" in r.getMessage()
        ]
        assert len(messages) == 1, messages
        assert expected in messages[0]
        assert "inert" in messages[0]

    @pytest.mark.parametrize(
        "policy_kwargs", [{"enabled": False}, {"mode": "off"}, {"dir_name": "LOG"}]
    )
    def test_a_policy_switch_off_is_logged_once(
        self,
        handler: PlanJournalGuardHandler,
        project: Path,
        caplog: pytest.LogCaptureFixture,
        policy_kwargs: dict[str, Any],
    ) -> None:
        handler._plan_qa = _policy(**policy_kwargs)
        with caplog.at_level(logging.INFO):
            handler.matches(_append_edit(_live_path(project)))
            handler.matches(_append_edit(_live_path(project)))
        messages = [
            r.getMessage() for r in caplog.records if "plan_journal_guard" in r.getMessage()
        ]
        assert len(messages) == 1, messages
        assert "inert" in messages[0]


def _policy(enabled: bool = True, mode: str = "advise", dir_name: str = "JOURNAL") -> MagicMock:
    policy = MagicMock()
    policy.journal.enabled = enabled
    policy.journal.mode = mode
    policy.journal.dir_name = dir_name
    return policy


class TestAFakeHeredocOpenerHidesNoAppend:
    """Plan 00466 N101 round 10 (review 9 BLOCKER A): bash 5.2 reads no
    heredoc in ``(( … ))`` or ``${…}``, and runs the append on the next line."""

    @pytest.mark.parametrize("opener", ["(( y = 1 <<\\true ))", "cat ${x:-<<\\true }"])
    def test_the_append_is_denied(
        self, handler: PlanJournalGuardHandler, project: Path, opener: str
    ) -> None:
        command = f"{opener}\necho '## 14:30' >> {_relative_live()}\ntrue"
        chain = HandlerChain()
        chain.add(handler)
        result = chain.execute(_bash(command, project), strict_mode=False).result
        assert result.decision == Decision.DENY


class TestGuidanceAndProbes:
    def test_claude_md_names_the_tool_as_the_only_way(self) -> None:
        guidance = PlanJournalGuardHandler().get_claude_md() or ""
        assert "mkplan.bash --journal" in guidance
        assert "untracked/scratch/" in guidance

    def test_claude_md_states_when_the_guard_is_inert(self) -> None:
        """m3: resident guidance must not promise a guard that may be off."""
        guidance = PlanJournalGuardHandler().get_claude_md() or ""
        assert "_JOURNAL_TEMPLATE_.md" in guidance
        assert "inert" in guidance

    def test_acceptance_probes_deny_a_hand_append_and_allow_the_tool(self) -> None:
        tests = PlanJournalGuardHandler().get_acceptance_tests()
        decisions = {test.expected_decision for test in tests}
        assert decisions == {Decision.DENY, Decision.ALLOW}
        allow = next(test for test in tests if test.expected_decision == Decision.ALLOW)
        assert "mkplan.bash --journal" in allow.command
