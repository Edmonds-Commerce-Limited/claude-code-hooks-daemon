"""A gh delete route is judged against the repository and host gh will act on."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteUnreadable,
    check_route_origin,
    gh_delete_routes,
    remote_for_repository,
)
from tests.support.git_fixtures import run_git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run_git(tmp_path, "init", "--initial-branch=main")
    run_git(tmp_path, "remote", "add", "origin", "git@github.com:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "alias", "git@github.com-work:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "ghes", "https://git.example.test/Acme/Widgets")
    return tmp_path


def _judge(repo: Path, command: str, default: str = "origin") -> None:
    (route,) = gh_delete_routes(command)
    target = remote_for_repository(repo, route.repository, default)
    check_route_origin(route, target)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close https://github.com/Acme/Widgets/pull/3 -d",
        "gh pr merge https://GitHub.com/acme/widgets/pull/3/files --delete-branch",
        "gh pr close https://github.com/Acme/Widgets/pull/3 -R Acme/Widgets -d",
        "gh api -X DELETE https://api.github.com/repos/Acme/Widgets/git/refs/heads/t",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
    ],
)
def test_a_route_that_names_the_judged_remote_is_accepted(repo: Path, command: str) -> None:
    _judge(repo, command)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close https://github.com/Other/Widgets/pull/3 -d",
        "gh pr close https://github.com/Acme/Other/pull/3 -d",
        "gh pr close https://git.example.test/Acme/Widgets/pull/3 -d",
        "gh pr merge https://github.com/Other/x/pull/3 -R Acme/Widgets -d",
    ],
)
def test_a_pull_request_url_that_is_not_the_judged_remote_is_refused(
    repo: Path, command: str
) -> None:
    with pytest.raises((GhDeleteUnreadable,), match="-R owner/name"):
        _judge(repo, command)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close https://github.com/Acme/pull/3 -d",
        "gh pr close https://github.com/Acme/Widgets/issues/3 -d",
        "gh pr close https:///Acme/Widgets/pull/3 -d",
    ],
)
def test_a_pull_request_url_that_cannot_be_parsed_is_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable, match="-R owner/name"):
        gh_delete_routes(command)


@pytest.mark.parametrize(
    "command",
    [
        "gh api --hostname git.example.test -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api --hostname=git.example.test -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X DELETE https://git.example.test/api/v3/repos/Acme/Widgets/git/refs/heads/t",
        "gh api --hostname github.com -X DELETE "
        "https://git.example.test/api/v3/repos/Acme/Widgets/git/refs/heads/t",
    ],
)
def test_an_api_delete_on_another_host_is_refused(repo: Path, command: str) -> None:
    with pytest.raises(GhDeleteUnreadable, match="-R owner/name"):
        _judge(repo, command)


def test_an_api_delete_on_the_host_of_a_default_remote_that_is_not_github_is_accepted(
    repo: Path,
) -> None:
    _judge(
        repo,
        "gh api --hostname git.example.test -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        default="ghes",
    )


def test_an_api_delete_on_the_host_an_ssh_alias_names_is_accepted(repo: Path) -> None:
    _judge(
        repo,
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        default="alias",
    )


def test_a_pr_route_given_a_hostname_option_is_refused() -> None:
    with pytest.raises(GhDeleteUnreadable, match="-R owner/name"):
        gh_delete_routes("gh pr close 3 --hostname git.example.test -d")


@pytest.mark.parametrize(
    "command",
    [
        "export GH_REPO=a/b; gh pr close 3 -d",
        "export GH_HOST=git.example.test && gh pr close 3 -d",
        "GH_REPO=a/b; gh api -X DELETE repos/a/b/git/refs/heads/t",
        "declare -x GH_REPO=a/b; gh pr merge 3 -d",
        "set -a; GH_HOST=git.example.test; gh pr close 3 -d",
        "typeset -x GH_REPO=a/b\ngh pr close 3 -d",
        "GH_REPO+=x; gh pr close 3 -d",
        "gh pr close 3 -d; export GH_REPO=a/b",
        "sh -c 'export GH_REPO=a/b; gh pr close 3 -d'",
    ],
)
def test_an_assignment_elsewhere_in_the_command_that_moves_the_repository_is_refused(
    command: str,
) -> None:
    with pytest.raises(GhDeleteUnreadable, match="-R owner/name"):
        gh_delete_routes(command)


def test_an_assignment_to_another_variable_is_not_refused() -> None:
    (route,) = gh_delete_routes("export GH_REPOSITORY_NOTE=a; gh pr close 3 -d")
    assert route.kind == "pr-close"


def test_an_assignment_with_no_delete_route_is_not_refused() -> None:
    assert gh_delete_routes("export GH_REPO=a/b; gh pr view 3") == []
