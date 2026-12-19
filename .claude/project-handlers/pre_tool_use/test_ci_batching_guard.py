"""Tests for CiBatchingGuardHandler (Plan 00653).

One pull request per ticket, each with its own full CI run and a fresh run on
every follow-up push, is the shape CLAUDE/QA.md ("The Batched Integration Gate")
replaces with one integration branch, one push and one CI run. This guard denies
a new per-ticket pull request while another one's CI is still busy, and advises
on a push that re-runs CI on an open pull request.
"""

import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest
from ci_batching_guard import QUEUED_STALE_SECONDS, RULE_ID, CiBatchingGuardHandler

from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.utils.github_issue_validity import GhError

_CURRENT = "agent-feature-x"


def _check(status: str) -> dict[str, str]:
    return {"__typename": "CheckRun", "name": "QA", "status": status}


def _pr(number: int, head: str, *checks: dict[str, str], base: str = "main") -> dict[str, Any]:
    return {
        "number": number,
        "headRefName": head,
        "baseRefName": base,
        "statusCheckRollup": list(checks),
    }


class FakeGh:
    """A gh runner answering `pr list` from canned pull requests."""

    def __init__(self, prs: list[dict[str, Any]], *, fail: bool = False) -> None:
        self.prs = prs
        self.fail = fail
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(tuple(args))
        if self.fail:
            raise GhError("gh timed out after 3s")
        prs = self.prs
        if "--head" in args:
            head = args[list(args).index("--head") + 1]
            prs = [pr for pr in prs if pr["headRefName"] == head]
        return json.dumps(prs)


@pytest.fixture(autouse=True)
def _branch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ci_batching_guard.current_branch", lambda _directory: _CURRENT)


_OURS = "Edmonds-Commerce-Limited/claude-code-hooks-daemon"


class FakeGit:
    """A stand-in for ``run_git`` answering ``remote get-url origin``."""

    def __init__(self) -> None:
        self.url: str | None = f"git@github.com-lts:{_OURS}.git"
        #: The paths ``git diff --name-only`` lists; None: the diff cannot be read.
        self.diff: list[str] | None = None
        self.calls: list[tuple[Path, tuple[str, ...]]] = []

    def __call__(self, cwd: Path, *args: str, **_kwargs: Any) -> CompletedProcess[str]:
        self.calls.append((cwd, args))
        if args and args[0] == "diff":
            if self.diff is None:
                return CompletedProcess(["git", *args], 128, "", "fatal: bad revision")
            return CompletedProcess(["git", *args], 0, "".join(f"{p}\n" for p in self.diff), "")
        if self.url is None:
            return CompletedProcess(["git", *args], 2, "", "error: No such remote 'origin'")
        return CompletedProcess(["git", *args], 0, f"{self.url}\n", "")


@pytest.fixture(autouse=True)
def fake_git(monkeypatch: pytest.MonkeyPatch) -> FakeGit:
    git = FakeGit()
    monkeypatch.setattr("ci_batching_guard.run_git", git)
    return git


def _input(command: str, tmp_path: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}


def _handler(gh: FakeGh) -> CiBatchingGuardHandler:
    return CiBatchingGuardHandler(runner=gh)


BUSY_TICKET = _pr(601, "agent-other", _check("IN_PROGRESS"))
QUEUED_TICKET = _pr(602, "agent-queued", _check("QUEUED"))
DONE_TICKET = _pr(603, "agent-done", _check("COMPLETED"))
BUSY_RELEASE = _pr(604, "release/sample", _check("IN_PROGRESS"))
BUSY_BATCH = _pr(615, "batch/sample", _check("IN_PROGRESS"))


class TestInit:
    def test_identity(self) -> None:
        handler = CiBatchingGuardHandler()
        assert handler.name == "ci-batching-guard"
        assert handler.terminal is True
        assert [rule.rule_id for rule in handler.get_rules()] == [RULE_ID]

    def test_acceptance_tests_defined(self) -> None:
        assert CiBatchingGuardHandler().get_acceptance_tests()


class TestMatchesIsCheap:
    @pytest.mark.parametrize(
        "command",
        [
            "git status",
            "echo 'gh pr create --fill'",
            "gh pr view 12 --comments",
            "gh pr list",
            "git push origin batch/sample",
            "git push origin release/sample",
            "git push origin main",
            "git push --tags",
        ],
    )
    def test_no_match_never_calls_gh(self, command: str, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        handler = _handler(gh)
        assert handler.matches(_input(command, tmp_path)) is False
        assert gh.calls == []

    def test_non_bash_tool_does_not_match(self, tmp_path: Path) -> None:
        handler = _handler(FakeGh([]))
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": "x", "content": "gh pr create"},
        }
        assert handler.matches(hook_input) is False

    def test_pr_create_matches_without_gh(self, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        assert _handler(gh).matches(_input("gh pr create --fill", tmp_path)) is True
        assert gh.calls == []

    def test_batch_head_pr_create_does_not_match(self, tmp_path: Path) -> None:
        command = "gh pr create --head batch/next --fill"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    def test_release_head_pr_create_does_not_match(self, tmp_path: Path) -> None:
        command = "gh pr create -H release/sample --fill"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    def test_pr_create_against_other_base_does_not_match(self, tmp_path: Path) -> None:
        command = "gh pr create --base batch/next --fill"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    def test_current_batch_branch_does_not_match(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("ci_batching_guard.current_branch", lambda _d: "batch/next")
        assert _handler(FakeGh([])).matches(_input("git push", tmp_path)) is False


class TestPrCreate:
    @pytest.mark.parametrize("busy", [BUSY_TICKET, QUEUED_TICKET, BUSY_BATCH])
    def test_denies_while_another_pr_ci_is_busy(self, busy: dict[str, Any], tmp_path: Path) -> None:
        handler = _handler(FakeGh([busy]))
        result = handler.handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY
        assert RULE_ID in (result.reason or "")
        assert f"#{busy['number']}" in (result.reason or "")
        assert "QA.md" in (result.reason or "")

    def test_deny_names_the_open_batch(self, tmp_path: Path) -> None:
        handler = _handler(FakeGh([BUSY_TICKET, _pr(615, "batch/sample")]))
        result = handler.handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY
        assert "batch/sample" in (result.reason or "")
        assert "#615" in (result.reason or "")
        assert f"git merge --no-ff {_CURRENT}" in (result.reason or "")

    def test_deny_without_batch_says_to_create_one(self, tmp_path: Path) -> None:
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input("gh pr create --fill", tmp_path))
        assert "no open batch/" in (result.reason or "")

    def test_head_flag_names_the_branch(self, tmp_path: Path) -> None:
        command = "gh pr create --head=agent-named --base main --fill"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY
        assert "git merge --no-ff agent-named" in (result.reason or "")

    def test_owner_prefixed_head_is_read(self, tmp_path: Path) -> None:
        command = "gh pr create -H someone:batch/next --fill"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    @pytest.mark.parametrize("quiet", [[], [DONE_TICKET], [BUSY_RELEASE]])
    def test_allows_when_no_other_ci_is_busy(
        self, quiet: list[dict[str, Any]], tmp_path: Path
    ) -> None:
        result = _handler(FakeGh(quiet)).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW
        assert not result.context

    def test_own_pr_does_not_count(self, tmp_path: Path) -> None:
        own = _pr(620, _CURRENT, _check("IN_PROGRESS"))
        result = _handler(FakeGh([own])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW

    def test_pending_status_context_counts_as_busy(self, tmp_path: Path) -> None:
        status = {"__typename": "StatusContext", "context": "ci", "state": "PENDING"}
        result = _handler(FakeGh([_pr(601, "agent-other", status)])).handle(
            _input("gh pr create --fill", tmp_path)
        )
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize("state", ["EXPECTED", "WAITING", "REQUESTED"])
    def test_a_check_that_is_not_running_does_not_count_as_busy(
        self, state: str, tmp_path: Path
    ) -> None:
        stale = {"__typename": "StatusContext", "context": "required-ci", "state": state}
        waiting = _check(state)
        gh = FakeGh([_pr(601, "agent-stale", stale), _pr(602, "agent-waiting", waiting)])
        result = _handler(gh).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW

    def test_cd_to_other_repo_is_judged_there(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other = tmp_path / "other"
        seen: list[Path] = []

        def branch_in(directory: Path) -> str:
            seen.append(directory)
            return "batch/v9" if directory == other else _CURRENT

        monkeypatch.setattr("ci_batching_guard.current_branch", branch_in)
        handler = _handler(FakeGh([BUSY_TICKET]))
        command = f"cd {other} && gh pr create --fill"
        assert handler.matches(_input(command, tmp_path)) is False
        assert seen == [other]

    def test_subshell_cd_is_judged_there(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "ci_batching_guard.current_branch",
            lambda d: "release/v9" if d == tmp_path / "sub" else _CURRENT,
        )
        handler = _handler(FakeGh([BUSY_TICKET]))
        assert handler.matches(_input("(cd sub && gh pr create --fill)", tmp_path)) is False

    def test_cd_to_same_repo_is_still_judged(self, tmp_path: Path) -> None:
        (tmp_path / "sub").mkdir()
        handler = _handler(FakeGh([BUSY_TICKET]))
        result = handler.handle(_input("cd sub && gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY

    def test_unplaceable_directory_is_judged_against_the_hook_cwd(self, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        handler = _handler(gh)
        hook_input = _input("cd $ELSEWHERE && gh pr create --fill", tmp_path)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert gh.calls != []

    def test_unplaceable_directory_with_idle_ci_allows_and_says_so(self, tmp_path: Path) -> None:
        handler = _handler(FakeGh([]))
        result = handler.handle(_input("cd $ELSEWHERE && gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW
        assert any(
            "could not place" in line and "hook's directory" in line for line in result.context
        )

    def test_prose_without_a_gh_word_is_not_parsed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def explode(command: str) -> list[Any]:
            raise AssertionError(f"parsed: {command}")

        monkeypatch.setattr("ci_batching_guard.simple_commands", explode)
        handler = _handler(FakeGh([]))
        assert handler.matches(_input("echo go through the news", tmp_path)) is False
        assert handler.matches(_input("echo ghost create", tmp_path)) is False

    def test_wrapped_and_chained_command_is_judged(self, tmp_path: Path) -> None:
        command = "git push -u origin HEAD && GH_PAGER= gh pr create --fill"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY


class TestPush:
    def test_push_to_branch_with_open_pr_advises(self, tmp_path: Path) -> None:
        gh = FakeGh([_pr(610, "agent-fix", _check("COMPLETED"))])
        result = _handler(gh).handle(_input("git push origin agent-fix", tmp_path))
        assert result.decision == Decision.ALLOW
        text = "\n".join(result.context)
        assert "#610" in text
        assert "full CI run" in text
        assert "batch" in text

    def test_bare_push_reads_current_branch(self, tmp_path: Path) -> None:
        gh = FakeGh([_pr(611, _CURRENT)])
        result = _handler(gh).handle(_input("git push", tmp_path))
        assert any("#611" in line for line in result.context)

    def test_head_refspec_reads_current_branch(self, tmp_path: Path) -> None:
        gh = FakeGh([_pr(611, _CURRENT)])
        result = _handler(gh).handle(_input("git push -u origin HEAD", tmp_path))
        assert any("#611" in line for line in result.context)

    def test_refspec_destination_is_used(self, tmp_path: Path) -> None:
        gh = FakeGh([_pr(612, "agent-dest")])
        result = _handler(gh).handle(
            _input("git push origin local:refs/heads/agent-dest", tmp_path)
        )
        assert any("#612" in line for line in result.context)

    def test_push_without_open_pr_is_silent(self, tmp_path: Path) -> None:
        result = _handler(FakeGh([])).handle(_input("git push origin agent-new", tmp_path))
        assert result.decision == Decision.ALLOW
        assert not result.context

    def test_pr_to_other_base_is_silent(self, tmp_path: Path) -> None:
        gh = FakeGh([_pr(613, "agent-stacked", base="batch/next")])
        result = _handler(gh).handle(_input("git push origin agent-stacked", tmp_path))
        assert not result.context

    def test_delete_push_does_not_match(self, tmp_path: Path) -> None:
        handler = _handler(FakeGh([_pr(610, "agent-fix")]))
        assert handler.matches(_input("git push origin --delete agent-fix", tmp_path)) is False
        assert handler.matches(_input("git push origin :agent-fix", tmp_path)) is False


class TestDocsTier:
    """A plan-only or docs-only pull request runs CI's narrow docs tier: never denied.

    The tier comes from the workflow's own classifier (scripts/ci/classify_changes.py),
    so the guard and CI cannot disagree. A diff that cannot be read is judged as before.
    """

    @pytest.mark.parametrize(
        "paths",
        [
            ["CLAUDE/Plan/00999-x/PLAN.md"],
            ["CLAUDE/Plan/README.md", "CLAUDE/QA.md", "docs/guides/X.md"],
        ],
    )
    def test_a_docs_only_pr_is_allowed_while_ci_is_busy(
        self, paths: list[str], fake_git: FakeGit, tmp_path: Path
    ) -> None:
        fake_git.diff = paths
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("docs" in line for line in result.context)

    def test_a_docs_only_pr_is_allowed_in_unconditional_mode(
        self, fake_git: FakeGit, tmp_path: Path
    ) -> None:
        fake_git.diff = ["CLAUDE/Plan/00999-x/PLAN.md"]
        handler = _unconditional(FakeGh([]), tmp_path)
        result = handler.handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW

    @pytest.mark.parametrize(
        "paths",
        [
            ["CLAUDE/Plan/00999-x/PLAN.md", "src/x.py"],
            ["README.md", ".github/workflows/qa.yml.md"],
            [".claude/hooks-daemon.yaml"],
            [],
        ],
        ids=["code-beside-docs", "ci-config", "full-tier-config", "empty-diff"],
    )
    def test_a_pr_ci_runs_wider_than_docs_for_is_judged_as_before(
        self, paths: list[str], fake_git: FakeGit, tmp_path: Path
    ) -> None:
        fake_git.diff = paths
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize("error", [RuntimeError("boom"), ValueError("bad"), KeyError("k")])
    def test_a_classifier_that_raises_on_load_is_judged_as_before(
        self,
        error: Exception,
        fake_git: FakeGit,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def broken_exec(_loader: object, _module: object) -> None:
            raise error

        monkeypatch.setattr("importlib.machinery.SourceFileLoader.exec_module", broken_exec)
        fake_git.diff = ["CLAUDE/QA.md"]
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY

    def test_a_classifier_that_raises_when_called_is_judged_as_before(
        self, fake_git: FakeGit, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def raising(_paths: Sequence[str]) -> str:
            raise RuntimeError("classifier bug")

        monkeypatch.setattr("ci_batching_guard._classify_paths", lambda: raising)
        fake_git.diff = ["CLAUDE/QA.md"]
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY

    def test_an_unreadable_diff_is_judged_as_before(
        self, fake_git: FakeGit, tmp_path: Path
    ) -> None:
        fake_git.diff = None
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY

    def test_the_diff_is_taken_against_main_for_the_named_head(
        self, fake_git: FakeGit, tmp_path: Path
    ) -> None:
        fake_git.diff = ["CLAUDE/QA.md"]
        _handler(FakeGh([BUSY_TICKET])).handle(
            _input("gh pr create --head agent-docs --fill", tmp_path)
        )
        diffs = [args for _cwd, args in fake_git.calls if args and args[0] == "diff"]
        assert diffs
        assert any("agent-docs" in " ".join(args) and "main" in " ".join(args) for args in diffs)


def _ago(seconds: float) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _queued_since(seconds_ago: float) -> dict[str, str]:
    return {
        "__typename": "CheckRun",
        "name": "QA",
        "status": "QUEUED",
        "startedAt": _ago(seconds_ago),
    }


class TestStaleQueue:
    """A check QUEUED past QUEUED_STALE_SECONDS is a stuck queue, not a busy CI."""

    def test_a_long_queued_check_does_not_count_as_busy(self, tmp_path: Path) -> None:
        stuck = _pr(601, "agent-stuck", _queued_since(QUEUED_STALE_SECONDS + 60))
        result = _handler(FakeGh([stuck])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW

    def test_a_recently_queued_check_still_counts(self, tmp_path: Path) -> None:
        fresh = _pr(601, "agent-fresh", _queued_since(60))
        result = _handler(FakeGh([fresh])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize("started", ["", "0001-01-01T00:00:00Z", "not a time"])
    def test_a_queued_check_with_no_readable_start_or_fallback_still_counts(
        self, started: str, tmp_path: Path
    ) -> None:
        check = {"__typename": "CheckRun", "name": "QA", "status": "QUEUED", "startedAt": started}
        result = _handler(FakeGh([_pr(601, "agent-q", check)])).handle(
            _input("gh pr create --fill", tmp_path)
        )
        assert result.decision == Decision.DENY

    def test_a_zero_start_ages_from_the_checks_created_at(self, tmp_path: Path) -> None:
        check = dict(_queued_since(0), startedAt="0001-01-01T00:00:00Z")
        check["createdAt"] = _ago(QUEUED_STALE_SECONDS + 60)
        result = _handler(FakeGh([_pr(601, "agent-q", check)])).handle(
            _input("gh pr create --fill", tmp_path)
        )
        assert result.decision == Decision.ALLOW

    def test_a_zero_start_ages_from_the_prs_last_update(self, tmp_path: Path) -> None:
        """A CheckRun carries no createdAt in gh's rollup; the PR's updatedAt bounds it."""
        check = dict(_queued_since(0), startedAt="0001-01-01T00:00:00Z")
        stuck = dict(_pr(601, "agent-q", check), updatedAt=_ago(QUEUED_STALE_SECONDS + 60))
        result = _handler(FakeGh([stuck])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW

    def test_a_zero_start_on_a_recently_updated_pr_still_counts(self, tmp_path: Path) -> None:
        check = dict(_queued_since(0), startedAt="0001-01-01T00:00:00Z")
        fresh = dict(_pr(601, "agent-q", check), updatedAt=_ago(60))
        result = _handler(FakeGh([fresh])).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY

    def test_the_pr_list_asks_for_updated_at(self, tmp_path: Path) -> None:
        gh = FakeGh([])
        _handler(gh).handle(_input("gh pr create --fill", tmp_path))
        assert any("updatedAt" in ",".join(call) for call in gh.calls)

    def test_a_long_running_check_still_counts(self, tmp_path: Path) -> None:
        running = dict(_queued_since(QUEUED_STALE_SECONDS + 60), status="IN_PROGRESS")
        result = _handler(FakeGh([_pr(601, "agent-slow", running)])).handle(
            _input("gh pr create --fill", tmp_path)
        )
        assert result.decision == Decision.DENY


class TestEscapeHatch:
    def test_ci_urgent_allows_and_logs(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        gh = FakeGh([BUSY_TICKET])
        command = "gh pr create --fill  # ci-urgent: production install broken, hotfix #999"
        with caplog.at_level(logging.INFO):
            result = _handler(gh).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW
        assert gh.calls == []
        assert any("CI-URGENT" in record.getMessage() for record in caplog.records)
        assert any("ci-urgent" in line for line in result.context)

    @pytest.mark.parametrize("reason", ["", "because", "tbd"])
    def test_placeholder_reason_is_not_honoured(self, reason: str, tmp_path: Path) -> None:
        command = f"gh pr create --fill # ci-urgent: {reason}"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    def test_hatch_must_trail_the_command(self, tmp_path: Path) -> None:
        command = "echo '# ci-urgent: real outage' && gh pr create --fill"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY


def _settings(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "settings.yaml"
    path.write_text(text)
    return path


def _unconditional(gh: FakeGh, tmp_path: Path) -> CiBatchingGuardHandler:
    path = _settings(tmp_path, "mode: unconditional\n")
    return CiBatchingGuardHandler(runner=gh, settings_path=path)


class TestMode:
    def test_default_is_conditional_when_no_settings_file(self, tmp_path: Path) -> None:
        handler = CiBatchingGuardHandler(settings_path=tmp_path / "absent.yaml")
        assert handler.mode == "conditional"

    def test_shipped_settings_file_is_conditional(self) -> None:
        assert CiBatchingGuardHandler().mode == "conditional"

    def test_empty_file_and_missing_key_mean_conditional(self, tmp_path: Path) -> None:
        for text in ("", "{}\n"):
            path = _settings(tmp_path, text)
            assert CiBatchingGuardHandler(settings_path=path).mode == "conditional"

    @pytest.mark.parametrize(
        "text",
        [
            "mode: sometimes\n",
            "mode: 3\n",
            "mode: [unconditional]\n",
            "mode: unconditional\nextra: 1\n",
            "- unconditional\n",
            "mode: [unclosed\n",
        ],
    )
    def test_invalid_settings_fail_open_to_conditional_and_say_so(
        self, text: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = _settings(tmp_path, text)
        with caplog.at_level(logging.WARNING):
            handler = CiBatchingGuardHandler(runner=FakeGh([DONE_TICKET]), settings_path=path)
        assert handler.mode == "conditional"
        assert any(str(path) in r.getMessage() for r in caplog.records if r.levelname == "WARNING")
        result = handler.handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW
        notice = "\n".join(result.context)
        assert str(path) in notice
        assert "invalid" in notice

    def test_invalid_settings_still_deny_while_ci_is_busy_with_the_notice(
        self, tmp_path: Path
    ) -> None:
        path = _settings(tmp_path, "mode: sometimes\n")
        handler = CiBatchingGuardHandler(runner=FakeGh([BUSY_TICKET]), settings_path=path)
        result = handler.handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY
        assert "sometimes" in (result.reason or "")
        assert str(path) in (result.reason or "")

    def test_invalid_settings_notice_rides_an_allowed_push(self, tmp_path: Path) -> None:
        handler = CiBatchingGuardHandler(
            runner=FakeGh([]), settings_path=_settings(tmp_path, "mode: nope\n")
        )
        result = handler.handle(_input("git push origin HEAD", tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("invalid" in line and "conditional" in line for line in result.context)

    def test_unreadable_settings_load_conditional(self, tmp_path: Path) -> None:
        handler = CiBatchingGuardHandler(settings_path=tmp_path)  # a directory
        assert handler.mode == "conditional"


class TestUnconditional:
    def test_denies_ticket_branch_with_ci_idle_and_calls_no_gh(self, tmp_path: Path) -> None:
        gh = FakeGh([DONE_TICKET])
        result = _unconditional(gh, tmp_path).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY
        assert RULE_ID in (result.reason or "")
        assert "batch/" in (result.reason or "")
        assert "push" in (result.reason or "")
        assert gh.calls == []

    def test_denies_even_when_gh_is_unreachable(self, tmp_path: Path) -> None:
        gh = FakeGh([], fail=True)
        result = _unconditional(gh, tmp_path).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.DENY
        assert gh.calls == []

    @pytest.mark.parametrize(
        "command",
        [
            "gh pr create --fill --head batch/sample",
            "gh pr create --fill --head release/sample",
            "gh pr create --fill --base develop",
        ],
    )
    def test_allowed_shapes_are_not_matched(self, command: str, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        handler = _unconditional(gh, tmp_path)
        assert handler.matches(_input(command, tmp_path)) is False
        assert gh.calls == []

    def test_batch_branch_checkout_is_allowed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("ci_batching_guard.current_branch", lambda _d: "batch/sample")
        handler = _unconditional(FakeGh([BUSY_TICKET]), tmp_path)
        assert handler.matches(_input("gh pr create --fill", tmp_path)) is False

    def test_ci_urgent_still_allows_and_logs(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        gh = FakeGh([])
        command = "gh pr create --fill  # ci-urgent: production install broken, hotfix #999"
        with caplog.at_level(logging.INFO):
            result = _unconditional(gh, tmp_path).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW
        assert gh.calls == []
        assert any("CI-URGENT" in record.getMessage() for record in caplog.records)

    def test_push_advisory_is_unchanged(self, tmp_path: Path) -> None:
        gh = FakeGh([_pr(700, _CURRENT)])
        result = _unconditional(gh, tmp_path).handle(_input("git push origin HEAD", tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("full CI run" in line for line in result.context)


class TestFailOpen:
    def test_gh_failure_allows_with_advisory(self, tmp_path: Path) -> None:
        result = _handler(FakeGh([], fail=True)).handle(_input("gh pr create --fill", tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("could not fully decide" in line for line in result.context)

    def test_unparseable_gh_answer_allows_with_advisory(self, tmp_path: Path) -> None:
        def garbage(_args: Sequence[str]) -> str:
            return "not json"

        result = CiBatchingGuardHandler(runner=garbage).handle(
            _input("gh pr create --fill", tmp_path)
        )
        assert result.decision == Decision.ALLOW
        assert result.context

    def test_failure_is_remembered_briefly(self, tmp_path: Path) -> None:
        gh = FakeGh([], fail=True)
        handler = _handler(gh)
        handler.handle(_input("gh pr create --fill", tmp_path))
        handler.handle(_input("gh pr create --fill", tmp_path))
        assert len(gh.calls) == 1

    def test_failure_memory_is_per_directory(self, tmp_path: Path) -> None:
        one, two = tmp_path / "one", tmp_path / "two"
        one.mkdir()
        two.mkdir()
        gh = FakeGh([], fail=True)
        handler = _handler(gh)
        handler.handle(_input("gh pr create --fill", one))
        handler.handle(_input("gh pr create --fill", two))
        handler.handle(_input("gh pr create --fill", one))
        assert len(gh.calls) == 2


class PushOffline(FakeGh):
    """A gh runner that answers pull-request lists but fails every per-branch lookup."""

    def __call__(self, args: Sequence[str]) -> str:
        if "--head" in args:
            self.calls.append(tuple(args))
            raise GhError("offline")
        return super().__call__(args)


class TestCreateDenyBeatsPushLookup:
    COMMAND = "git push -u origin feat && gh pr create --fill"

    def test_unconditional_denies_with_zero_gh_calls(self, tmp_path: Path) -> None:
        gh = FakeGh([], fail=True)
        result = _unconditional(gh, tmp_path).handle(_input(self.COMMAND, tmp_path))
        assert result.decision == Decision.DENY
        assert gh.calls == []

    def test_unconditional_deny_offers_an_open_release_branch(self, tmp_path: Path) -> None:
        """Finished, reviewed work may go into an open release/* line in either mode."""
        result = _unconditional(FakeGh([]), tmp_path).handle(_input(self.COMMAND, tmp_path))
        assert "open release/* branch, merge it there" in (result.reason or "")

    def test_conditional_push_failure_does_not_override_create_deny(self, tmp_path: Path) -> None:
        result = _handler(PushOffline([BUSY_TICKET])).handle(_input(self.COMMAND, tmp_path))
        assert result.decision == Decision.DENY

    def test_conditional_create_failure_governs_the_create(self, tmp_path: Path) -> None:
        result = _handler(FakeGh([], fail=True)).handle(_input(self.COMMAND, tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("could not fully decide" in line for line in result.context)

    def test_conditional_push_failure_alone_is_an_advisory(self, tmp_path: Path) -> None:
        result = _handler(PushOffline([])).handle(_input("git push origin HEAD", tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("could not fully decide" in line for line in result.context)


class TestAttachedFlagValues:
    @pytest.mark.parametrize(
        "command",
        [
            "gh pr create -Bdev --fill",
            "gh pr create --base=dev --fill",
            "gh pr create -Hbatch/v1 --fill",
            "gh pr create --head=release/v1 --fill",
            "gh pr create -Rorg/x --fill",
            "gh pr create --repo=org/x --fill",
        ],
    )
    def test_not_judged(self, command: str, tmp_path: Path) -> None:
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    def test_attached_head_names_the_branch(self, tmp_path: Path) -> None:
        result = _handler(FakeGh([BUSY_TICKET])).handle(
            _input("gh pr create -Hfoo --fill", tmp_path)
        )
        assert result.decision == Decision.DENY
        assert "foo" in (result.reason or "")


class TestUrgentComment:
    def test_apostrophe_in_reason(self, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        command = "gh pr create --fill # ci-urgent: prod is down and can't wait"
        result = _handler(gh).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW
        assert gh.calls == []

    def test_marker_inside_quotes_still_does_not_count(self, tmp_path: Path) -> None:
        command = "echo '# ci-urgent: real outage' && gh pr create --fill"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    def test_marker_in_double_quotes_does_not_count(self, tmp_path: Path) -> None:
        command = 'gh pr create --fill --title "x # ci-urgent: real outage here"'
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY


class TestOtherRepository:
    @pytest.mark.parametrize(
        "command",
        [
            "GH_REPO=o/other gh pr create --fill",
            "env GH_REPO=o/other gh pr create --fill",
            "gh pr -R o/other create --fill",
            "gh pr --repo o/other create --fill",
        ],
    )
    def test_out_of_scope(self, command: str, tmp_path: Path) -> None:
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    def test_global_flag_before_subcommand_is_still_recognised(self, tmp_path: Path) -> None:
        handler = _handler(FakeGh([BUSY_TICKET]))
        assert handler.matches(_input("gh pr --help create --fill", tmp_path)) is True


class TestRepoNamingThisRepository:
    """`--repo`/`GH_REPO` only takes a create out of scope when it names ANOTHER repo."""

    @pytest.mark.parametrize(
        "command",
        [
            f"gh pr create -H feat --repo {_OURS}",
            f"GH_REPO={_OURS} gh pr create -H feat",
            "GH_REPO= gh pr create -H feat",
            f"env GH_REPO={_OURS} gh pr create -H feat",
            f"gh pr create -H feat -R{_OURS.upper()}",
            f"gh pr create -H feat --repo=github.com/{_OURS}",
            f"gh pr create -H feat --repo https://github.com/{_OURS}.git",
            f"gh pr -R {_OURS} create -H feat",
            f"GH_REPO=o/other gh pr create -H feat --repo {_OURS}",
        ],
    )
    def test_this_repository_is_judged(self, command: str, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        result = _handler(gh).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize(
        "url",
        [
            f"https://github.com/{_OURS}",
            f"https://github.com/{_OURS}.git",
            f"git@github.com:{_OURS}.git",
            f"git@github.com-lts:{_OURS}.git",
            f"ssh://git@github.com/{_OURS}.git",
        ],
    )
    def test_origin_spellings_are_parsed(self, url: str, fake_git: FakeGit, tmp_path: Path) -> None:
        fake_git.url = url
        command = f"gh pr create -H feat --repo {_OURS}"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is True
        command = "gh pr create -H feat --repo o/other"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    @pytest.mark.parametrize("url", [None, "not a url", "/srv/git/plain"])
    def test_unreadable_origin_means_in_scope(
        self, url: str | None, fake_git: FakeGit, tmp_path: Path
    ) -> None:
        fake_git.url = url
        command = "gh pr create -H feat --repo o/other"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is True

    def test_origin_is_read_in_the_step_directory(self, fake_git: FakeGit, tmp_path: Path) -> None:
        (tmp_path / "sub").mkdir()
        handler = _handler(FakeGh([BUSY_TICKET]))
        handler.matches(_input("cd sub && gh pr create -H feat -R o/other", tmp_path))
        assert [cwd for cwd, _args in fake_git.calls] == [tmp_path / "sub"]
        assert fake_git.calls[0][1] == ("remote", "get-url", "origin")

    def test_no_git_call_without_a_repo_value(self, fake_git: FakeGit, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        _handler(gh).matches(_input("gh pr create -H feat", tmp_path))
        assert fake_git.calls == []
        assert gh.calls == []


class TestFlagWalk:
    @pytest.mark.parametrize(
        "command",
        [
            "gh pr create -H feat --title -Rfoo",
            'gh pr create -H feat --title "-Bdev fix"',
            "gh pr create -H feat -t -Hbatch/x",
            "gh pr create -H feat --body --repo=o/x",
            "gh pr create -H feat --recover -Bdev",
            "gh pr create -H feat -- -Bdev",
        ],
    )
    def test_other_flags_values_are_not_read_as_flags(self, command: str, tmp_path: Path) -> None:
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "gh pr create -dB dev -H feat",
            "gh pr create -dBdev -H feat",
            "gh pr create -wdB=dev -H feat",
            "gh pr create -fH batch/x",
            "gh pr create -dRo/other -H feat",
        ],
    )
    def test_combined_short_flags_are_split(self, command: str, tmp_path: Path) -> None:
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False

    def test_last_value_wins(self, tmp_path: Path) -> None:
        handler = _handler(FakeGh([BUSY_TICKET]))
        assert handler.matches(_input("gh pr create -B dev -B main -H feat", tmp_path)) is True


class TestSeveralCreates:
    COMMAND = "(cd a && gh pr create -H x); (cd b && gh pr create -H y)"

    def _handler(
        self,
        answers: dict[Path, list[dict[str, Any]] | None],
        monkeypatch: pytest.MonkeyPatch,
    ) -> CiBatchingGuardHandler:
        handler = CiBatchingGuardHandler(runner=FakeGh([]))

        def runner_for(directory: Path) -> FakeGh:
            prs = answers[directory]
            return FakeGh(prs or [], fail=prs is None)

        monkeypatch.setattr(handler, "_gh", runner_for)
        return handler

    def _dirs(self, tmp_path: Path) -> tuple[Path, Path]:
        a, b = tmp_path / "a", tmp_path / "b"
        a.mkdir()
        b.mkdir()
        return a, b

    def test_failed_first_lookup_does_not_excuse_a_later_deny(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        a, b = self._dirs(tmp_path)
        handler = self._handler({a: None, b: [BUSY_TICKET]}, monkeypatch)
        result = handler.handle(_input(self.COMMAND, tmp_path))
        assert result.decision == Decision.DENY

    def test_all_failing_or_quiet_fails_open(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        a, b = self._dirs(tmp_path)
        handler = self._handler({a: None, b: []}, monkeypatch)
        result = handler.handle(_input(self.COMMAND, tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("could not fully decide" in line for line in result.context)


_COMPOUND_CREATES = [
    "if true; then gh pr create -H feat; fi",
    "if ! gh pr create -H feat; then :; fi",
    "if false; then :; else gh pr create -H feat; fi",
    "for b in x; do gh pr create -H feat; done",
    "while true; do gh pr create -H feat; done",
    "until false; do gh pr create -H feat; done",
    "while gh pr create -H feat; do :; done",
    "case x in x) gh pr create -H feat;; esac",
    "{ gh pr create -H feat; }",
    "! gh pr create -H feat",
    "time gh pr create -H feat",
    "time -p gh pr create -H feat",
    "time ! gh pr create -H feat",
]


class TestCompoundCommands:
    """A create inside a compound command is still a create (reserved words skipped)."""

    @pytest.mark.parametrize("command", _COMPOUND_CREATES)
    def test_conditional_denies(self, command: str, tmp_path: Path) -> None:
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize("command", _COMPOUND_CREATES)
    def test_unconditional_denies(self, command: str, tmp_path: Path) -> None:
        result = _unconditional(FakeGh([]), tmp_path).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    def test_compound_batch_head_is_not_judged(self, tmp_path: Path) -> None:
        command = "if true; then gh pr create -H batch/v1; fi"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False


class TestPrNewAlias:
    @pytest.mark.parametrize(
        "command", ["gh pr new -H feat", "gh pr new --fill", "gh pr -R x/y new -H feat"]
    )
    def test_new_is_judged_like_create(
        self, command: str, fake_git: FakeGit, tmp_path: Path
    ) -> None:
        fake_git.url = None
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    def test_new_is_unconditionally_denied(self, tmp_path: Path) -> None:
        result = _unconditional(FakeGh([]), tmp_path).handle(_input("gh pr new -H f", tmp_path))
        assert result.decision == Decision.DENY

    def test_new_batch_head_is_not_judged(self, tmp_path: Path) -> None:
        command = "gh pr new -H batch/v1"
        assert _handler(FakeGh([BUSY_TICKET])).matches(_input(command, tmp_path)) is False


_DOLLAR = "$"
_HEREDOC_BODY = (
    f"gh pr create -H feat --title t --body \"{_DOLLAR}(cat <<'EOF'\n"
    '## Summary\n- thing\n\n# Test plan\nEOF\n)"'
)


class TestUrgentAfterHeredocBody:
    def test_trailing_hatch_after_heredoc_body_counts(self, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        command = f"{_HEREDOC_BODY} # ci-urgent: production outage blocks all deploys"
        result = _handler(gh).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW
        assert gh.calls == []

    def test_unconditional_hatch_after_heredoc_body_counts(self, tmp_path: Path) -> None:
        command = f"{_HEREDOC_BODY} # ci-urgent: production outage blocks all deploys"
        result = _unconditional(FakeGh([]), tmp_path).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW

    def test_heredoc_body_heading_is_not_a_hatch(self, tmp_path: Path) -> None:
        body = _HEREDOC_BODY.replace("## Summary", "# ci-urgent: production outage blocks")
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(body, tmp_path))
        assert result.decision == Decision.DENY

    def test_comment_ending_an_earlier_line_does_not_count(self, tmp_path: Path) -> None:
        command = "true # ci-urgent: production outage blocks deploys\ngh pr create -H feat"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    def test_hash_word_inside_the_comment_keeps_the_whole_reason(self, tmp_path: Path) -> None:
        command = "gh pr create -H feat # ci-urgent: production install broken, hotfix #999"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("hotfix #999" in line for line in result.context)

    def test_mid_word_hash_is_not_a_comment(self, tmp_path: Path) -> None:
        command = "gh pr create -H feat --title a#ci-urgent:production-outage-now"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY


class TestUnplaceableDirectory:
    @pytest.mark.parametrize(
        "command",
        [
            "cd a; gh pr create -H feat",
            'cd "$X" && gh pr create -H feat',
            "cd $X && gh pr create --fill",
        ],
    )
    def test_unconditional_judges_against_the_hook_cwd(self, command: str, tmp_path: Path) -> None:
        result = _unconditional(FakeGh([]), tmp_path).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY

    def test_unconditional_reads_the_branch_from_the_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[Path] = []

        def branch_in(directory: Path) -> str:
            seen.append(directory)
            return _CURRENT

        monkeypatch.setattr("ci_batching_guard.current_branch", branch_in)
        result = _unconditional(FakeGh([]), tmp_path).handle(
            _input("cd a; gh pr create --fill", tmp_path)
        )
        assert result.decision == Decision.DENY
        assert seen == [tmp_path]
        assert _CURRENT in (result.reason or "")

    def test_unconditional_compares_repo_with_the_cwd_origin(
        self, fake_git: FakeGit, tmp_path: Path
    ) -> None:
        handler = _unconditional(FakeGh([]), tmp_path)
        other = _input("cd a; gh pr create -H feat -R o/other", tmp_path)
        assert handler.matches(other) is False
        assert [cwd for cwd, _args in fake_git.calls] == [tmp_path]
        ours = _input(f"cd a; gh pr create -H feat -R {_OURS}", tmp_path)
        assert handler.handle(ours).decision == Decision.DENY

    def test_unconditional_exempt_head_still_allowed(self, tmp_path: Path) -> None:
        handler = _unconditional(FakeGh([]), tmp_path)
        assert handler.matches(_input("cd a; gh pr create -H batch/v1", tmp_path)) is False

    @pytest.mark.parametrize(
        "command", ["cd a; gh pr create -H feat", 'cd "$X" && gh pr create -H feat']
    )
    def test_conditional_judges_in_the_hook_cwd(self, command: str, tmp_path: Path) -> None:
        gh = FakeGh([BUSY_TICKET])
        assert _handler(gh).handle(_input(command, tmp_path)).decision == Decision.DENY
        assert gh.calls != []

    @pytest.mark.parametrize(
        "command", ["cd a; gh pr create -H feat", 'cd "$X" && gh pr create -H feat']
    )
    def test_conditional_idle_ci_allows_with_visible_advisory(
        self, command: str, tmp_path: Path
    ) -> None:
        result = _handler(FakeGh([])).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("could not place" in line for line in result.context)

    def test_conditional_advisory_rides_a_placed_deny_free_command(self, tmp_path: Path) -> None:
        command = "gh pr create -H one; cd $X && gh pr create -H two"
        result = _handler(FakeGh([], fail=True)).handle(_input(command, tmp_path))
        assert result.decision == Decision.ALLOW
        assert any("could not fully decide" in line for line in result.context)
        assert any("could not place" in line for line in result.context)

    def test_conditional_placed_deny_still_wins(self, tmp_path: Path) -> None:
        command = "gh pr create -H one; cd $X && gh pr create -H two"
        result = _handler(FakeGh([BUSY_TICKET])).handle(_input(command, tmp_path))
        assert result.decision == Decision.DENY
