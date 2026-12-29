"""A commit may not put the config ahead of the release the project pins (Plan 00645)."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.git_fixtures import git_setup_timeout
from tests.support.unknown_verdict_asserts import (
    STAGING_RUN_GIT,
    assert_unknown_verdict,
    failing_add_run_git,
)

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use.expected_version_commit_gate import (
    ExpectedVersionCommitGateHandler,
)

_CONFIG = ".claude/hooks-daemon.yaml"
#: ``branches.home`` first exists in v3.74.0, so the daemon of this release refuses it.
_OLD_PIN = "3.73.1"
_NEW_PIN = "3.74.0"
_HOME = "branches:\n  home: main\n"


def _config(pin: str | None, rest: str = "") -> str:
    daemon = f'daemon:\n  expected_version: "{pin}"\n' if pin is not None else "daemon: {}\n"
    return f'version: "2.0"\n{daemon}{rest}'


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        timeout=git_setup_timeout(),
    )


def _write(repo: Path, text: str) -> None:
    path = repo / _CONFIG
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository whose last commit pins the old release and sets nothing it does not know."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, _config(_OLD_PIN))
    (root / "a.txt").write_text("a\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "start")
    return root


def _judge(repo: Path, command: str = "git commit -m x", cwd: Path | None = None) -> GatingResult:
    handler = ExpectedVersionCommitGateHandler()
    handler.project_root_reader = lambda: repo
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd or repo),
    }
    assert handler.matches(hook_input)
    return handler.handle(hook_input)


def _stage(repo: Path, text: str) -> None:
    _write(repo, text)
    _git(repo, "add", _CONFIG)


class TestAKeyThePinnedReleaseRefuses:
    def test_it_is_denied_and_named(self, repo: Path) -> None:
        _stage(repo, _config(_OLD_PIN, _HOME))
        result = _judge(repo)
        assert result.decision is Decision.DENY
        assert result.reason is not None
        assert "branches.home" in result.reason
        assert _OLD_PIN in result.reason
        assert "upgrade" in result.reason.lower()
        assert result.rule == RuleID.CONFIG_AHEAD_OF_PIN

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -am x",
            f"git commit -m x -- {_CONFIG}",
            "git commit -m x .claude",
            f"git add {_CONFIG} && git commit -m x",
            "git add -A && git commit -m x",
            "cd .claude && git commit -m x hooks-daemon.yaml",
        ],
    )
    def test_each_way_of_recording_it_is_denied(self, repo: Path, command: str) -> None:
        _write(repo, _config(_OLD_PIN, _HOME))
        assert _judge(repo, command).decision is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            f"F={_CONFIG}; git commit -m x a.txt $F",
            f"F=$(echo {_CONFIG}); git commit -m x a.txt $F",
            f"F=a.txt; F={_CONFIG}; git commit -m x $F",
            # Known limit: a plain value is not read here, so the index is judged.
            "F=a.txt; git commit -m x $F",
        ],
    )
    def test_the_index_is_judged_beside_a_variable(self, repo: Path, command: str) -> None:
        _stage(repo, _config(_OLD_PIN, _HOME))
        (repo / "a.txt").write_text("b\n")
        assert _judge(repo, command).decision is Decision.DENY

    def test_a_change_the_commit_does_not_record_is_not_judged(self, repo: Path) -> None:
        _write(repo, _config(_OLD_PIN, _HOME))
        (repo / "a.txt").write_text("b\n")
        _git(repo, "add", "a.txt")
        result = _judge(repo)
        assert (result.decision, result.context) == (Decision.ALLOW, [])

    def test_the_staged_text_is_judged_not_the_one_on_disk(self, repo: Path) -> None:
        _stage(repo, _config(_OLD_PIN, _HOME))
        _write(repo, _config(_OLD_PIN))
        assert _judge(repo).decision is Decision.DENY

    def test_a_first_commit_is_judged(self, tmp_path: Path) -> None:
        _git(tmp_path, "init", "-q", "-b", "main")
        _stage(tmp_path, _config(_OLD_PIN, _HOME))
        assert _judge(tmp_path).decision is Decision.DENY

    def test_a_linked_worktree_is_judged_by_its_own_config(
        self, repo: Path, tmp_path: Path
    ) -> None:
        other = tmp_path / "other"
        _git(repo, "worktree", "add", "-q", "-b", "side", str(other))
        _stage(other, _config(_OLD_PIN, _HOME))
        assert _judge(repo, cwd=other).decision is Decision.DENY
        assert _judge(repo).decision is Decision.ALLOW

    def test_another_repository_is_not_judged(self, repo: Path, tmp_path: Path) -> None:
        other = tmp_path / "foreign"
        other.mkdir()
        _git(other, "init", "-q", "-b", "main")
        _stage(other, _config(_OLD_PIN, _HOME))
        assert _judge(repo, cwd=other).decision is Decision.ALLOW


class TestWhatIsAllowed:
    def test_a_pin_raised_in_the_same_commit(self, repo: Path) -> None:
        _stage(repo, _config(_NEW_PIN, _HOME))
        result = _judge(repo)
        assert (result.decision, result.context) == (Decision.ALLOW, [])

    def test_no_pin(self, repo: Path) -> None:
        _stage(repo, _config(None, _HOME))
        result = _judge(repo)
        assert (result.decision, result.context) == (Decision.ALLOW, [])

    def test_a_commit_without_the_config(self, repo: Path) -> None:
        (repo / "a.txt").write_text("b\n")
        _git(repo, "add", "a.txt")
        result = _judge(repo)
        assert (result.decision, result.context) == (Decision.ALLOW, [])

    def test_a_config_that_is_removed(self, repo: Path) -> None:
        _git(repo, "rm", "-q", _CONFIG)
        assert _judge(repo).decision is Decision.ALLOW

    def test_one_already_ahead_does_not_stop_other_work(self, repo: Path) -> None:
        """Only a commit that takes the config further ahead is refused."""
        _stage(repo, _config(_OLD_PIN, _HOME))
        _git(repo, "commit", "-q", "-m", "already ahead")
        _stage(repo, _config(_OLD_PIN, _HOME + "# a note\n"))
        result = _judge(repo)
        assert result.decision is Decision.ALLOW
        assert "branches.home" in "\n".join(result.context)

    def test_a_pin_lowered_below_the_config_is_denied(self, repo: Path) -> None:
        _stage(repo, _config(_NEW_PIN, _HOME))
        _git(repo, "commit", "-q", "-m", "raised")
        _stage(repo, _config(_OLD_PIN, _HOME))
        assert _judge(repo).decision is Decision.DENY


class TestAdvisories:
    def test_a_handler_the_release_does_not_know(self, repo: Path) -> None:
        """It starts degraded there; the commit goes through with a word about it."""
        _stage(
            repo,
            _config(_OLD_PIN, "handlers:\n  pre_tool_use:\n    not_there: {enabled: true}\n"),
        )
        result = _judge(repo)
        assert result.decision is Decision.ALLOW
        assert "not_there" in "\n".join(result.context)
        assert "degraded" in "\n".join(result.context).lower()

    def test_a_block_the_release_ignores(self, repo: Path) -> None:
        _stage(repo, _config(_OLD_PIN, "scratch: {}\n"))
        result = _judge(repo)
        assert result.decision is Decision.ALLOW
        assert "scratch" in "\n".join(result.context)
        assert "no effect" in "\n".join(result.context)

    @pytest.mark.parametrize("pin", ["99.0.0", "1.0.0", "newest"])
    def test_a_pin_that_cannot_be_judged(
        self, repo: Path, pin: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        _stage(repo, _config(pin, _HOME))
        with caplog.at_level(logging.WARNING):
            result = _judge(repo)
        assert_unknown_verdict(result, caplog, "expected_version_commit_gate", pin)

    @pytest.mark.parametrize("text", ["a: [", "just words\n"])
    def test_a_config_that_cannot_be_read(
        self, repo: Path, text: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        _stage(repo, text)
        with caplog.at_level(logging.WARNING):
            result = _judge(repo)
        assert_unknown_verdict(result, caplog, "expected_version_commit_gate", "YAML")

    def test_a_staging_that_cannot_be_simulated(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _write(repo, _config(_OLD_PIN, _HOME))
        with (
            caplog.at_level(logging.WARNING),
            patch(STAGING_RUN_GIT, side_effect=failing_add_run_git()),
        ):
            result = _judge(repo, "git add -A && git commit -m x")
        assert_unknown_verdict(result, caplog, "expected_version_commit_gate", "separate command")


@pytest.mark.parametrize(
    "hook_input",
    [
        {"tool_name": "Bash", "tool_input": {"command": "git status"}},
        {"tool_name": "Write", "tool_input": {"file_path": "/x"}},
        {"tool_name": "Bash", "tool_input": {}},
    ],
)
def test_nothing_but_a_commit_is_looked_at(hook_input: dict[str, Any]) -> None:
    assert not ExpectedVersionCommitGateHandler().matches(hook_input)


def test_the_rule_explains_both_ways_out() -> None:
    (rule,) = ExpectedVersionCommitGateHandler().get_rules()
    assert rule.rule_id == RuleID.CONFIG_AHEAD_OF_PIN
    assert "expected_version" in rule.verbose
