"""A gh command that could delete a branch is exempt only in its canonical form."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteNotCanonical,
    GhDeleteUnreadable,
    check_canonical_origin,
    gh_delete_routes,
    names_a_gh_delete,
    remote_for_repository,
)
from tests.support.git_fixtures import run_git

_PR = "gh pr {verb} 5 --delete-branch -R Acme/Widgets"
_API = "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/topic"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run_git(tmp_path, "init", "--initial-branch=main")
    run_git(tmp_path, "remote", "add", "origin", "git@github.com:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "alias", "git@github.com-work:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "ghes", "https://git.example.test/Acme/Widgets")
    return tmp_path


def _judge(repo: Path, command: str, default: str = "origin") -> None:
    (route,) = gh_delete_routes(command)
    check_canonical_origin(route, remote_for_repository(repo, None, default))


@pytest.mark.parametrize(
    ("command", "kind", "repository"),
    [
        (_PR.format(verb="merge"), "pr-merge", "Acme/Widgets"),
        (_PR.format(verb="close"), "pr-close", "Acme/Widgets"),
        ("gh pr merge topic --delete-branch -R Acme/Widgets", "pr-merge", "Acme/Widgets"),
        ("gh pr merge 5 -R Acme/Widgets --delete-branch --squash", "pr-merge", "Acme/Widgets"),
        ("gh pr merge 5 --repo Acme/Widgets --delete-branch --rebase", "pr-merge", "Acme/Widgets"),
        ("gh pr merge 5 --repo=Acme/Widgets --delete-branch --merge", "pr-merge", "Acme/Widgets"),
        (
            "gh pr merge 5 --delete-branch -R Acme/Widgets --match-head-commit abc1234",
            "pr-merge",
            "Acme/Widgets",
        ),
        (
            "gh pr merge 5 --delete-branch -R Acme/Widgets -b 'body text' -t 'a subject'",
            "pr-merge",
            "Acme/Widgets",
        ),
        (_API, "api", "Acme/Widgets"),
        (
            "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/feat/x",
            "api",
            "Acme/Widgets",
        ),
    ],
)
def test_a_canonical_shape_is_read_as_a_route(command: str, kind: str, repository: str) -> None:
    (route,) = gh_delete_routes(command)
    assert route.kind == kind
    assert route.repository == repository


@pytest.mark.parametrize(
    "command",
    [
        # options before the verb
        "gh -R Acme/Widgets pr close 5 -d",
        "gh pr -R Acme/Widgets close 5 -d",
        "gh pr --delete-branch=true close 5",
        "gh -R Acme/Widgets pr close 5 --delete-branch",
        # a wrapper that changes directory, or any wrapper
        "env -C /x gh pr merge 5 -d -R Acme/Widgets",
        "env --chdir=/x gh pr merge 5 -d -R Acme/Widgets",
        "sudo -D /x gh pr merge 5 --delete-branch -R Acme/Widgets",
        "sudo gh pr merge 5 --delete-branch -R Acme/Widgets",
        "xargs gh pr merge --delete-branch -R Acme/Widgets",
        # the repository is not named, or is named another way
        "gh pr close 5 --delete-branch",
        "gh pr close 5 -d",
        "gh pr close 5 -d -R Acme/Widgets",
        "gh pr close 5 --delete-branch -R {owner}/{repo}",
        "gh pr close 5 --delete-branch --repo=$R",
        "gh pr close 5 --delete-branch=false -R Acme/Widgets",
        "gh pr close 5 --delete-branch --delete-branch=true -R Acme/Widgets",
        # a URL selector, a host
        "gh pr close https://github.com/Acme/Widgets/pull/5 --delete-branch -R Acme/Widgets",
        "gh pr close 5 --delete-branch -R Acme/Widgets --hostname git.example.test",
        "gh pr close 5 --delete-branch -R git.example.test/Acme/Widgets",
        # environment assignments anywhere
        "GH_REPO=Acme/Widgets gh pr close 5 --delete-branch -R Acme/Widgets",
        "GH_HOST=git.example.test gh pr close 5 --delete-branch -R Acme/Widgets",
        "FOO=1 gh pr close 5 --delete-branch -R Acme/Widgets",
        "export GH_REPO=a/b; gh pr close 5 --delete-branch -R Acme/Widgets",
        "export GH_HOST=git.example.test && gh pr close 5 -d",
        "GH_REPO+=x; gh pr close 5 -d",
        "set -a; GH_HOST=git.example.test; gh pr close 5 -d",
        "sh -c 'export GH_REPO=a/b; gh pr close 5 -d'",
        # context
        "source f && gh pr close 5 --delete-branch -R Acme/Widgets",
        ". f && gh pr close 5 --delete-branch -R Acme/Widgets",
        'eval "gh pr close 5 --delete-branch -R Acme/Widgets"',
        "cd /x && gh pr close 5 --delete-branch -R Acme/Widgets",
        "(cd /x && gh pr close 5 --delete-branch -R Acme/Widgets)",
        "(gh pr close 5 --delete-branch -R Acme/Widgets)",
        "{ gh pr close 5 --delete-branch -R Acme/Widgets; }",
        "gh pr close 5 --delete-branch -R Acme/Widgets && cd /x",
        "gh pr close $(echo 5) --delete-branch -R Acme/Widgets",
        # extra options
        "gh pr close 5 --delete-branch -R Acme/Widgets -c why",
        "gh pr merge 5 --delete-branch -R Acme/Widgets --auto",
        "gh pr merge 5 --delete-branch -R Acme/Widgets --squash --rebase",
        "gh pr merge 5 6 --delete-branch -R Acme/Widgets",
        "gh pr merge --delete-branch -R Acme/Widgets",
        "gh pr merge 5 --delete-branch -R Acme/Widgets --match-head-commit nothex",
        "gh pr merge 5 -sd -R Acme/Widgets",
        "gh pr merge 3 -bdone -R Acme/Widgets",
        "gh pr close 5 --delete-branch -R",
    ],
)
def test_a_pr_command_that_could_delete_a_branch_is_refused_unless_canonical(
    command: str,
) -> None:
    with pytest.raises(GhDeleteNotCanonical) as refusal:
        gh_delete_routes(command)
    assert "gh pr " in str(refusal.value)
    assert "--delete-branch -R <owner>/<name>" in str(refusal.value)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh api --method DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api --method=DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -XDELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X=DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -iX DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X delete repos/Acme/Widgets/git/refs/heads/t",
        "gh api repos/Acme/Widgets/git/refs/heads/t -X DELETE",
        "gh api -X DELETE /repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X DELETE https://api.github.com/repos/Acme/Widgets/git/refs/heads/t",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t --silent",
        "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t%2Fu",
        "gh api -X DELETE repos/{owner}/{repo}/git/refs/heads/t",
        "gh api -X DELETE repos/Acme/Widgets/git/refs/tags/v1",
        "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/$B",
        "gh api -X DELETE repos/Acme/Widgets/git/refs",
        "gh api -X DELETE repos/Acme/Widgets/issues/1",
        "gh api -X DELETE",
        "gh api repos/Acme/Widgets/git/refs/heads/t -f sha=1",
        "gh -R Acme/Widgets api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "GH_REPO=Other/x gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "GH_HOST=git.example.test gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "env GH_REPO=Other/x gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "source f && gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "cd /x && gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "cd - && gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "sh -c 'gh api -X DELETE repos/{owner}/b/git/refs/heads/t'",
        "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/a repos/Acme/Widgets/git/refs/heads/b",
    ],
)
def test_an_api_command_that_could_delete_a_ref_is_refused_unless_canonical(
    command: str,
) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


def test_a_refusal_prints_the_canonical_command_for_the_judged_remote() -> None:
    with pytest.raises(GhDeleteNotCanonical) as refusal:
        gh_delete_routes("gh pr close 5 -d")
    assert "`-d`" in refusal.value.reason
    assert refusal.value.message("Acme/Widgets").endswith(
        "`gh pr close <number|branch> --delete-branch -R Acme/Widgets`"
    )
    with pytest.raises(GhDeleteNotCanonical) as api_refusal:
        gh_delete_routes("gh api --method DELETE repos/a/b/git/refs/heads/t")
    assert api_refusal.value.message("Acme/Widgets").endswith(
        "`gh api -X DELETE repos/Acme/Widgets/git/refs/heads/<branch>`"
    )


def test_a_refusal_names_what_made_the_command_non_canonical() -> None:
    reasons = {
        "env -C /x gh pr merge 5 --delete-branch -R a/b": "`env` runs before `gh`",
        "FOO=1 gh pr merge 5 --delete-branch -R a/b": "`FOO=1` runs before `gh`",
        "cd /x && gh pr merge 5 --delete-branch -R a/b": "a directory change",
        "export GH_REPO=a/b; gh pr merge 5 --delete-branch -R a/b": "runs `export`",
        "true && (gh pr merge 5 --delete-branch -R a/b)": "subshell",
        "gh pr merge 5 --delete-branch": "`-R <owner>/<name>`",
    }
    for command, expected in reasons.items():
        with pytest.raises(GhDeleteNotCanonical) as refusal:
            gh_delete_routes(command)
        assert expected in refusal.value.reason


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create -d",
        "gh pr create --draft --title close",
        "gh pr create -d --title 'merge it'",
        "gh pr view 5 --json state",
        "gh pr close 5",
        "gh pr merge 5 --squash",
        "gh api repos/Acme/Widgets/pulls",
        "gh api -X GET repos/Acme/Widgets",
        "gh api -X POST repos/Acme/Widgets/issues -f title=delete",
        "gh issue close 5",
        "echo gh pr close 5 -d",
        "git push origin topic",
    ],
)
def test_a_command_that_could_not_delete_a_ref_is_not_triggered(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False


def test_a_canonical_pr_route_alongside_other_commands_is_read() -> None:
    routes = gh_delete_routes(f"git fetch origin && {_PR.format(verb='close')}; echo done")
    assert [route.kind for route in routes] == ["pr-close"]


def test_every_ref_deleting_step_of_a_command_must_be_canonical() -> None:
    with pytest.raises(GhDeleteNotCanonical):
        gh_delete_routes(f"{_API} && gh pr close 5 -d")


def test_a_canonical_route_on_the_judged_remote_is_accepted(repo: Path) -> None:
    _judge(repo, _PR.format(verb="close"))
    _judge(repo, _API)
    _judge(repo, _API, default="alias")


def test_a_canonical_route_naming_another_repository_is_refused(repo: Path) -> None:
    with pytest.raises(GhDeleteNotCanonical, match=r"Other/Widgets.*not `Acme/Widgets`"):
        _judge(repo, "gh pr close 5 --delete-branch -R Other/Widgets")


def test_a_canonical_route_is_refused_when_the_judged_remote_is_not_on_github(
    repo: Path,
) -> None:
    with pytest.raises(GhDeleteNotCanonical, match="git.example.test"):
        _judge(repo, _PR.format(verb="close"), default="ghes")
