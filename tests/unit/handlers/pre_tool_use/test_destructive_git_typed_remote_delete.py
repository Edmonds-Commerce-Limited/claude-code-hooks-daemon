"""destructive_git does not run a typed remote branch delete: it names the leased command.

Every spelling that removes a ref on the remote (`git push --delete` and its prefixes, an
empty-source refspec, `--mirror`, `--prune`, `gh pr merge|close --delete-branch` and a
`gh api` DELETE of a git ref) is refused and pointed at
`hooks-daemon delete-branch --remote-only <name>`, which holds a lease on the proven tip.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.hook_result import HookResult
from claude_code_hooks_daemon.core.router import inject_config_key_footer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_ROUTE = "delete-branch --remote-only"


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone with a merged branch ``merged-one`` pushed to its remote."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    _git(tmp_path, "init", "-b", "main", str(work))
    _git(work, "remote", "add", "origin", str(remote))
    (work / "base").write_text("base")
    _git(work, "add", "base")
    _git(work, "commit", "-m", "base")
    _git(work, "push", "-u", "origin", "main")
    _git(work, "branch", "merged-one")
    _git(work, "push", "origin", "merged-one")
    _git(work, "fetch", "origin")
    return work


def _result(command: str, cwd: Path) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    handler = DestructiveGitHandler()
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


@pytest.mark.parametrize(
    "command",
    [
        "git push origin --delete merged-one",
        "git push origin --dele merged-one",
        "git push origin --del merged-one",
        "git push origin -d merged-one",
        "git push origin :merged-one",
        "git push origin +:merged-one",
        "git push origin :refs/heads/merged-one",
        "git push --delete origin merged-one",
    ],
)
def test_push_spellings_name_the_leased_command(repo: Path, command: str) -> None:
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert f"{_ROUTE} merged-one" in reason


def test_every_named_branch_gets_its_own_command(repo: Path) -> None:
    decision, reason = _result("git push origin --delete merged-one other-two", repo)
    assert decision == Decision.DENY
    assert f"{_ROUTE} merged-one" in reason
    assert f"{_ROUTE} other-two" in reason


@pytest.mark.parametrize("flag", ["--mirror", "--prune"])
def test_mirror_and_prune_are_refused_with_the_route(repo: Path, flag: str) -> None:
    decision, reason = _result(f"git push {flag} origin", repo)
    assert decision == Decision.DENY
    assert _ROUTE in reason


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X DELETE repos/acme/widgets/git/refs/heads/merged-one",
        "gh api --method DELETE repos/acme/widgets/git/refs/heads/merged-one",
        "gh api -XDELETE repos/acme/widgets/git/refs/heads/merged-one",
        "gh api --hostname github.com -X DELETE repos/acme/widgets/git/refs/heads/merged-one",
    ],
)
def test_gh_api_delete_is_refused_with_the_route(repo: Path, command: str) -> None:
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert _ROUTE in reason


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge 12 --delete-branch",
        "gh pr merge 12 -d",
        "gh pr close 12 --delete-branch",
        "gh pr close 12 -d",
    ],
)
def test_gh_pr_delete_branch_is_refused_with_the_route(repo: Path, command: str) -> None:
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert _ROUTE in reason


@pytest.mark.parametrize(
    "command",
    [
        "git push origin --delete nonesuch",
        "git push origin :nonesuch",
        "git push nowhere --delete merged-one",
        "git push origin --delete main",
        "git push origin --delete v1",
        "git push origin :refs/tags/v1",
        "git push origin --delete refs/heads/merged-one",
        "git push -d origin merged-one",
        "git push --force origin --delete merged-one",
        "git push origin --delete merged-one && git push origin --delete other-two",
        "git push origin --delete $(echo merged-one)",
    ],
)
def test_no_typed_remote_delete_is_run_whatever_it_names(repo: Path, command: str) -> None:
    """Merged, missing, tag, default-branch or substituted: the typed form is refused."""
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert "delete-branch" in reason


@pytest.mark.parametrize(
    "command",
    [
        "git -c remote.origin.pushurl=/elsewhere push origin --delete merged-one",
        "git -cremote.origin.pushurl=/elsewhere push origin --delete merged-one",
        "git --config-env=remote.origin.pushurl=PUSHURL push origin --delete merged-one",
        "GIT_CONFIG_COUNT=1 git push origin --delete merged-one",
        "GIT_CONFIG_PARAMETERS=x git push origin --delete merged-one",
        "GIT_DIR=/other git push origin --delete merged-one",
        "env GIT_DIR=/other git push origin --delete merged-one",
        "timeout 5 git push origin --delete merged-one",
        "git push origin --delete merged-one | cat",
        "git push origin --delete merged-one > /dev/null",
        "(git push origin --delete merged-one)",
        "git push origin --delete merged-one && true",
    ],
)
def test_config_or_environment_on_the_command_changes_nothing(repo: Path, command: str) -> None:
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert "delete-branch" in reason


def test_the_refusal_carries_no_disable_hint(repo: Path) -> None:
    assert DestructiveGitHandler.advertises_disable is False
    result = HookResult(
        decision=Decision.DENY, reason=_result("git push origin :merged-one", repo)[1]
    )
    inject_config_key_footer(result, "pre_tool_use", DestructiveGitHandler())
    assert "To disable" not in (result.reason or "")


def test_the_refusal_never_advises_a_command_the_decision_refuses(repo: Path) -> None:
    _, reason = _result("git push origin --delete merged-one", repo)
    assert "squash" not in reason.lower()
    assert "may be deleted by an agent" not in reason
    assert "same content at the same path" not in reason
