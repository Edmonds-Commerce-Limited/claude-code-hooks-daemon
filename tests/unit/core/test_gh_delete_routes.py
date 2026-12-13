"""Reading the GitHub routes that delete a remote branch out of a command line."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteRoute,
    GhDeleteUnreadable,
    PullRequestHead,
    gh_delete_routes,
    names_a_gh_delete,
    pull_request_head,
    remote_for_repository,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from tests.support.git_fixtures import run_git


def _only(command: str) -> GhDeleteRoute:
    routes = gh_delete_routes(command)
    assert len(routes) == 1
    return routes[0]


@pytest.mark.parametrize(
    ("command", "repository", "ref"),
    [
        ("gh api -X DELETE repos/a/b/git/refs/heads/topic", "a/b", "topic"),
        ("gh api --method DELETE repos/a/b/git/refs/heads/feat/x", "a/b", "feat/x"),
        ("gh api -XDELETE repos/a/b/git/refs/heads/topic", "a/b", "topic"),
        ("gh api -X=DELETE repos/a/b/git/refs/heads/topic", "a/b", "topic"),
        ("gh api -iX DELETE repos/a/b/git/refs/heads/topic", "a/b", "topic"),
        ("gh api repos/a/b/git/refs/heads/topic --method=delete", "a/b", "topic"),
        ("gh api -X DELETE https://api.github.com/repos/a/b/git/refs/heads/t", "a/b", "t"),
        ("gh api -X DELETE https://h.example/api/v3/repos/a/b/git/refs/heads/t", "a/b", "t"),
        ("gh api -X DELETE repos/a/b/git/refs/heads/t%2Fu", "a/b", "t/u"),
        ("gh api -X DELETE repos/:owner/:repo/git/refs/heads/t", None, "t"),
        ("gh api -X DELETE repos/{owner}/{repo}/git/refs/heads/t", None, "t"),
        ("gh api -X DELETE repos/a/b/git/refs/tags/v1", "a/b", "refs/tags/v1"),
        ("sudo env X=1 gh api -X DELETE repos/a/b/git/refs/heads/t", "a/b", "t"),
        ("sh -c 'gh api -X DELETE repos/a/b/git/refs/heads/t'", "a/b", "t"),
    ],
)
def test_api_deletes_are_read(command: str, repository: str | None, ref: str) -> None:
    route = _only(command)
    assert route.kind == "api"
    assert route.repository == repository
    assert route.ref == ref


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X DELETE repos/a/b/git/refs",
        "gh api -X DELETE repos/a/b/git/refs/notes/x",
        "gh api -X DELETE repos/{owner}/b/git/refs/heads/t",
        "gh api -X DELETE $E/git/refs/heads/t",
        "gh api -X DELETE -f x=git/refs/heads/t",
        "gh api -X DELETE a/git/refs/heads/t",
        "gh api git/refs/heads/t -X",
    ],
)
def test_api_deletes_that_cannot_be_read_are_unreadable(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/a/b/git/refs/heads/t",
        "gh api -X GET repos/a/b/git/refs/heads/t",
        "gh api -X DELETE repos/a/b/issues/1",
        "gh api -X DELETE",
        "echo gh api -X DELETE repos/a/b/git/refs/heads/t",
        "git push origin --delete t",
        "gh pr close 1",
        "gh pr merge 1 -s",
        "gh pr close 1 --delete-branch=false",
        "gh pr view 1 --json headRefName",
        "gh issue close 1",
        "gh",
        "",
    ],
)
def test_other_commands_are_no_route(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize(
    ("command", "verb", "selector", "repository"),
    [
        ("gh pr close 3 --delete-branch", "close", "3", None),
        ("gh pr close 3 -d", "close", "3", None),
        ("gh pr close -d 3", "close", "3", None),
        ("gh pr close -d", "close", None, None),
        ("gh pr close 3 -c why -d", "close", "3", None),
        ("gh pr close 3 --comment=why -d", "close", "3", None),
        ("gh pr close 3 -R a/b -d", "close", "3", "a/b"),
        ("gh pr close 3 --repo=a/b -d", "close", "3", "a/b"),
        ("gh pr close 3 -Ra/b -d", "close", "3", "a/b"),
        ("gh pr merge 3 --delete-branch", "merge", "3", None),
        ("gh pr merge 3 -sd", "merge", "3", None),
        ("gh pr merge 3 -ds", "merge", "3", None),
        ("gh pr merge 3 -t subj -b body -d", "merge", "3", None),
        ("gh pr merge 3 -tsubj -d", "merge", "3", None),
        ("gh pr merge 3 --delete-branch=true", "merge", "3", None),
    ],
)
def test_pr_deletes_are_read(
    command: str, verb: str, selector: str | None, repository: str | None
) -> None:
    route = _only(command)
    assert route.kind == f"pr-{verb}"
    assert route.selector == selector
    assert route.repository == repository


def test_a_value_flag_cluster_keeps_its_value_out_of_the_flags() -> None:
    # The `d` in `-bdone` is part of the body, not the delete flag.
    assert gh_delete_routes("gh pr merge 3 -bdone") == []


def test_pr_close_with_a_repo_flag_missing_its_value_is_unreadable() -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("gh pr close 3 -d -R")


def test_an_environment_that_moves_the_repository_is_unreadable() -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("GH_REPO=a/b gh pr close 3 -d")


def test_a_route_after_an_uncertain_directory_change_is_unreadable() -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("cd - && gh api -X DELETE repos/a/b/git/refs/heads/t")


def test_routes_are_found_in_every_statement() -> None:
    routes = gh_delete_routes(
        "gh api -X DELETE repos/a/b/git/refs/heads/one; gh pr close 4 -d || true"
    )
    assert [route.kind for route in routes] == ["api", "pr-close"]


class _Runner:
    def __init__(self, answer: str | None = None, error: str | None = None) -> None:
        self.answer = answer
        self.error = error
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(list(args))
        if self.error is not None:
            raise GhError(self.error)
        assert self.answer is not None
        return self.answer


def test_pull_request_head_reads_the_three_fields() -> None:
    runner = _Runner(
        json.dumps(
            {
                "headRefName": "topic",
                "headRepositoryOwner": {"login": "acme"},
                "baseRefName": "main",
                "headRefOid": "abc123",
            }
        )
    )
    head = pull_request_head(runner, "7", "acme/widgets")
    assert head == PullRequestHead(branch="topic", owner="acme", base="main", oid="abc123")
    assert runner.calls == [
        [
            "pr",
            "view",
            "7",
            "--json",
            "headRefName,headRepositoryOwner,baseRefName,headRefOid",
            "-R",
            "acme/widgets",
        ]
    ]


@pytest.mark.parametrize(
    "answer",
    [
        "not json",
        "[]",
        "{}",
        json.dumps({"headRefName": 3, "headRepositoryOwner": {"login": "a"}, "baseRefName": "m"}),
        json.dumps({"headRefName": "t", "headRepositoryOwner": "a", "baseRefName": "m"}),
        json.dumps({"headRefName": "t", "headRepositoryOwner": {"login": ""}, "baseRefName": "m"}),
        json.dumps({"headRefName": "t", "headRepositoryOwner": {"login": "a"}}),
        json.dumps({"headRefName": "t", "headRepositoryOwner": {"login": "a"}, "baseRefName": "m"}),
    ],
)
def test_an_unusable_pull_request_answer_is_unreadable(answer: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        pull_request_head(_Runner(answer), None, None)


def test_a_failed_lookup_is_unreadable_and_carries_the_reason() -> None:
    with pytest.raises(GhDeleteUnreadable, match="boom"):
        pull_request_head(_Runner(error="boom"), "1", None)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run_git(tmp_path, "init", "--initial-branch=main")
    run_git(tmp_path, "remote", "add", "origin", "git@github.com:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "fork", "https://github.com/me/widgets")
    run_git(tmp_path, "remote", "add", "local", "/srv/git/widgets.git")
    return tmp_path


@pytest.mark.parametrize(
    ("repository", "remote", "owner"),
    [
        (None, "origin", "Acme"),
        ("acme/widgets", "origin", "Acme"),
        ("me/Widgets", "fork", "me"),
    ],
)
def test_the_remote_for_a_repository(
    repo: Path, repository: str | None, remote: str, owner: str
) -> None:
    found = remote_for_repository(repo, repository, "origin")
    assert (found.remote, found.owner) == (remote, owner)


def test_a_repository_no_remote_holds_is_unreadable(repo: Path) -> None:
    with pytest.raises(GhDeleteUnreadable, match="other/thing"):
        remote_for_repository(repo, "other/thing", "origin")


def test_a_default_remote_with_no_owner_is_unreadable(repo: Path) -> None:
    with pytest.raises(GhDeleteUnreadable):
        remote_for_repository(repo, None, "local")


def test_a_default_remote_that_is_not_configured_is_unreadable(repo: Path) -> None:
    with pytest.raises(GhDeleteUnreadable):
        remote_for_repository(repo, None, "nowhere")
