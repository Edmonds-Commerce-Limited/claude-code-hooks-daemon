"""Reading the GitHub routes that delete a remote branch out of a command line."""

import json
import os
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
from claude_code_hooks_daemon.utils.request_memo import request_memo_scope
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


@pytest.mark.parametrize("variable", ["GH_REPO=a/b", "GH_HOST=example.invalid"])
def test_an_api_delete_under_an_environment_that_moves_the_repository_is_unreadable(
    variable: str,
) -> None:
    with pytest.raises(GhDeleteUnreadable, match="GH_REPO"):
        gh_delete_routes(f"{variable} gh api -X DELETE repos/a/b/git/refs/heads/x")


def test_an_api_read_under_a_repository_environment_is_not_a_route() -> None:
    assert gh_delete_routes("GH_REPO=a/b gh api repos/a/b/git/refs/heads/x") == []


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
                "state": "OPEN",
            }
        )
    )
    head = pull_request_head(runner, "7", "acme/widgets")
    assert head == PullRequestHead(
        branch="topic", owner="acme", base="main", oid="abc123", state="OPEN"
    )
    assert runner.calls == [
        [
            "pr",
            "view",
            "7",
            "--json",
            "headRefName,headRepositoryOwner,baseRefName,headRefOid,state",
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


_DELETE_MUTATION = 'mutation { deleteRef(input: {refId: "REF_kwDO"}) { clientMutationId } }'
_ZERO = "0" * 40


@pytest.mark.parametrize(
    "command",
    [
        f"gh api graphql -f query='{_DELETE_MUTATION}'",
        f"gh api graphql -F query='{_DELETE_MUTATION}'",
        f"gh api graphql --field query='{_DELETE_MUTATION}'",
        f"gh api graphql --raw-field=query='{_DELETE_MUTATION}'",
        f"gh api graphql -fquery='{_DELETE_MUTATION}'",
        f"gh api -X POST graphql -f query='{_DELETE_MUTATION}'",
        "gh api graphql -f query='mutation { x: deleteRef(input: {refId: \"a\"}) { __typename } }'",
        "gh api graphql -f query='mutation {\n  # note\n  deleteRef(input: {refId: \"a\"}) {id} }'",
        'gh api graphql -f query="$Q"',
        "gh api graphql -f query=$Q",
        'gh api graphql -f query=\'mutation { updateRefs(input: {repositoryId: "r", '
        f'refUpdates: [{{name: "refs/heads/t", afterOid: "{_ZERO}"}}]}}) {{ clientMutationId }} }}\'',
    ],
)
def test_a_graphql_delete_mutation_is_refused_with_the_supported_route(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable, match="delete-branch --remote-only"):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


def test_a_graphql_delete_mutation_read_from_a_file_is_refused(tmp_path: Path) -> None:
    query = tmp_path / "q.graphql"
    query.write_text(_DELETE_MUTATION)
    with pytest.raises(GhDeleteUnreadable, match="git push --delete"):
        gh_delete_routes(f"gh api graphql -F query=@{query}")


def test_a_graphql_query_read_from_a_file_with_no_delete_is_no_route(tmp_path: Path) -> None:
    query = tmp_path / "q.graphql"
    query.write_text("query { viewer { login } }")
    assert gh_delete_routes(f"gh api graphql -F query=@{query}") == []


def test_a_graphql_input_file_with_a_delete_is_refused(tmp_path: Path) -> None:
    body = tmp_path / "body.json"
    body.write_text(json.dumps({"query": _DELETE_MUTATION}))
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(f"gh api graphql --input {body}")


@pytest.mark.parametrize(
    "command",
    [
        "gh api graphql -F query=@/nonexistent/q.graphql",
        "gh api graphql -F query=@relative-missing.graphql",
        "gh api graphql --input /nonexistent/body.json",
        "gh api graphql --input -",
    ],
)
def test_a_graphql_query_that_cannot_be_read_is_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)


@pytest.mark.parametrize(
    "command",
    [
        "gh api graphql -f query='query { viewer { login } }'",
        "gh api graphql -f query='query($o: String!) { repository(owner: $o, name: \"r\") { id } }'",
        "gh api graphql -f query='mutation { addStar(input: {starrableId: \"x\"}) { clientMutationId } }'",
        "gh api graphql -f query='query { search(query: \"deleteRef\", type: ISSUE, first: 1) { issueCount } }'",
        "gh api graphql -f query='query { # deleteRef is not run\n viewer { login } }'",
        'gh api graphql -f query=\'query { search(query: """deleteRef""", type: ISSUE, first: 1) { issueCount } }\'',
        'gh api graphql -f query=\'mutation { updateRefs(input: {repositoryId: "r", '
        'refUpdates: [{name: "refs/heads/t", afterOid: "abc123"}]}) { clientMutationId } }\'',
        "gh api graphql -f owner=o -f query='query { viewer { login } }'",
        "gh api graphql",
        "gh api user",
        "echo gh api graphql -f query='deleteRef'",
    ],
)
def test_a_graphql_command_that_deletes_nothing_is_no_route(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False


_UPDATE_BY_VARIABLE = (
    'mutation($u: [RefUpdate!]!) { updateRefs(input: {repositoryId: "r", refUpdates: $u}) '
    "{ clientMutationId } }"
)
_UPDATE_BY_INPUT = "mutation($i: UpdateRefsInput!) { updateRefs(input: $i) { clientMutationId } }"
_UPDATE_BY_AFTER_OID = (
    'mutation($o: GitObjectID!) { updateRefs(input: {repositoryId: "r", refUpdates: '
    '[{name: "refs/heads/t", afterOid: $o}]}) { clientMutationId } }'
)
_UPDATE_LITERAL = (
    'mutation { updateRefs(input: {repositoryId: "r", refUpdates: '
    '[{name: "refs/heads/t", afterOid: "abc"}]}) { clientMutationId } }'
)


@pytest.mark.parametrize("query", [_UPDATE_BY_VARIABLE, _UPDATE_BY_INPUT, _UPDATE_BY_AFTER_OID])
def test_an_updaterefs_with_variables_that_show_no_value_is_refused(query: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(f"gh api graphql -f query='{query}'")


@pytest.mark.parametrize("query", [_UPDATE_BY_VARIABLE, _UPDATE_BY_INPUT, _UPDATE_BY_AFTER_OID])
def test_an_updaterefs_whose_variable_holds_a_zero_oid_is_refused(query: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(f"gh api graphql -f query='{query}' -F o={_ZERO}")


def test_an_updaterefs_whose_variables_hold_no_zero_oid_is_no_route() -> None:
    command = f"gh api graphql -f query='{_UPDATE_BY_AFTER_OID}' -F o=abc123"
    assert gh_delete_routes(command) == []


def test_a_zero_oid_in_a_comment_does_not_make_an_update_a_delete() -> None:
    command = f"gh api graphql -f query='{_UPDATE_LITERAL} # {_ZERO}'"
    assert gh_delete_routes(command) == []


def test_a_zero_oid_after_a_hash_inside_a_string_is_still_seen() -> None:
    query = _UPDATE_LITERAL.replace('"refs/heads/t"', '"refs/heads/a#b"').replace(
        '"abc"', f'"{_ZERO}"'
    )
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(f"gh api graphql -f query='{query}'")


def test_a_zero_oid_only_in_another_field_does_not_refuse_a_literal_update() -> None:
    assert gh_delete_routes(f"gh api graphql -f query='{_UPDATE_LITERAL}' -f note={_ZERO}") == []


def test_a_non_json_request_body_is_refused(tmp_path: Path) -> None:
    body = tmp_path / "body.json"
    body.write_text("not json")
    with pytest.raises(GhDeleteUnreadable, match="not JSON"):
        gh_delete_routes(f"gh api graphql --input {body}")


def test_a_request_body_with_no_query_is_refused(tmp_path: Path) -> None:
    body = tmp_path / "body.json"
    body.write_text(json.dumps({"variables": {}}))
    with pytest.raises(GhDeleteUnreadable, match="no query"):
        gh_delete_routes(f"gh api graphql --input {body}")


def test_a_request_body_variables_with_a_zero_oid_are_seen(tmp_path: Path) -> None:
    body = tmp_path / "body.json"
    body.write_text(json.dumps({"query": _UPDATE_BY_AFTER_OID, "variables": {"o": _ZERO}}))
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(f"gh api graphql --input {body}")


@pytest.mark.parametrize(
    "command",
    [
        "gh api graphql -F query=@-",
        'gh api graphql -f query="mutation { $OP }"',
        'gh api graphql -f query="mutation { x$OP }"',
        'gh api graphql -f query="mutation { $(echo y) }"',
        "gh api graphql -F query=@/dev/stdin",
    ],
)
def test_a_query_that_is_not_a_literal_document_is_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)


def test_a_graphql_variable_definition_is_not_taken_for_a_shell_variable() -> None:
    command = "gh api graphql -f query='query($a: String!\n $b: Int) { viewer { login } }'"
    assert gh_delete_routes(command) == []


def test_a_fifo_query_is_refused_without_blocking(tmp_path: Path) -> None:
    fifo = tmp_path / "q.fifo"
    os.mkfifo(fifo)
    with pytest.raises(GhDeleteUnreadable, match="regular file"):
        gh_delete_routes(f"gh api graphql -F query=@{fifo}")


def test_an_oversized_query_file_is_refused(tmp_path: Path) -> None:
    big = tmp_path / "big.graphql"
    big.write_text("query { viewer { login } }" + " " * (2 * 1024 * 1024))
    with pytest.raises(GhDeleteUnreadable, match="larger than"):
        gh_delete_routes(f"gh api graphql -F query=@{big}")


def test_a_relative_query_file_is_read_from_the_working_directory(tmp_path: Path) -> None:
    (tmp_path / "q.graphql").write_text(_DELETE_MUTATION)
    with pytest.raises(GhDeleteUnreadable, match="delete-branch --remote-only"):
        gh_delete_routes("gh api graphql -F query=@q.graphql", cwd=tmp_path)
    (tmp_path / "q.graphql").write_text("query { viewer { login } }")
    assert gh_delete_routes("gh api graphql -F query=@q.graphql", cwd=tmp_path) == []


def test_a_relative_query_file_is_refused_when_the_working_directory_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "q.graphql").write_text("query { viewer { login } }")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(GhDeleteUnreadable, match="working directory"):
        gh_delete_routes("gh api graphql -F query=@q.graphql")


def test_a_relative_query_file_follows_a_directory_change(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "q.graphql").write_text("query { viewer { login } }")
    command = "cd sub && gh api graphql -F query=@q.graphql"
    assert gh_delete_routes(command, cwd=tmp_path) == []
    (tmp_path / "sub" / "q.graphql").write_text(_DELETE_MUTATION)
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command, cwd=tmp_path)


@pytest.mark.parametrize("endpoint", ["graphql", "/graphql", "https://api.github.com/graphql"])
def test_every_spelling_of_the_graphql_endpoint_is_read(endpoint: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(f"gh api {endpoint} -f query='{_DELETE_MUTATION}'")


def test_a_query_file_is_read_once_for_a_command(tmp_path: Path) -> None:
    query = tmp_path / "q.graphql"
    query.write_text("query { viewer { login } }")
    command = f"gh api graphql -F query=@{query}"
    with request_memo_scope():
        assert gh_delete_routes(command) == []
        query.write_text(_DELETE_MUTATION)
        assert names_a_gh_delete(command) is False
