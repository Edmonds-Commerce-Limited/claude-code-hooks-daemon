"""A gh api call is judged only when it could delete or move a branch."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteNotCanonical,
    GhDeleteUnreadable,
    gh_delete_routes,
    names_a_gh_delete,
)

_ZERO = "0" * 40
_REFS = "repos/a/b/git/refs/heads/x"


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/a/b/issues/1/comments -f body=hi",
        "gh api repos/a/b/pulls",
        "gh api -X GET repos/a/b",
        "gh api user",
    ],
)
def test_a_gh_api_call_with_no_trigger_token_is_no_route(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize(
    "command",
    [
        f"gh api {_REFS}",
        f"gh api -X GET {_REFS}",
        "gh api repos/a/b/git/refs",
        "gh api -X DELETE repos/a/b/issues/1/labels/bug",
        "gh api -X DELETE repos/a/b/releases/1",
        "gh api -X POST repos/a/b/issues/1/comments -f body=hi",
        "gh api -X PATCH repos/a/b/issues/1 -f state=closed",
        "gh api -X DELETE",
        "gh api repos/a/b/branches/topic/rename -X POST -f new_name=other",
        "gh api repos/a/b/branches/topic",
        "gh repo delete a/b --yes",
        "gh repo sync a/b",
    ],
)
def test_a_gh_call_carrying_a_trigger_token_that_is_no_canonical_form_is_refused(
    command: str,
) -> None:
    """Accepted over-refusal: the whole-command rule does not tell a harmless call from the rest."""
    with pytest.raises(GhDeleteNotCanonical, match="canonical form"):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        f"gh api -X PATCH {_REFS} -F force=true -f sha=1",
        f"gh api --method PATCH {_REFS}",
        f"gh api {_REFS} -X patch",
        f"gh api -X POST {_REFS} -f force=true",
        f"gh api {_REFS} -F force=true",
        f"gh api {_REFS} --raw-field force=true",
        f"gh api {_REFS} --field=force=true",
        f"gh api -X POST {_REFS} --input body.json",
        f"gh api {_REFS} --input -",
        f"gh api -X ${{M}} {_REFS}",
        f"gh api -X $M {_REFS}",
        f"gh api {_REFS} -X",
        "gh api -X DELETE repos/{owner}/{repo}/git/refs/heads/x",
        "gh api -X DELETE /repos/a/b/git/refs/heads/x",
        "gh api -X DELETE https://api.github.com/repos/a/b/git/refs/heads/x",
        "gh api -X DELETE repos/a/b/git/refs/heads/x extra",
        "gh api -X DELETE $ENDPOINT",
        "gh api $ENDPOINT -F force=true",
        "gh api -X $M $ENDPOINT",
        f"gh api -X DELETE {_REFS} --hostname example.invalid",
        f"GH_REPO=o/n gh api -X DELETE {_REFS}",
        'gh api graphql -f query=\'mutation { updateRefs(input: {repositoryId: "r", '
        f'refUpdates: [{{name: "refs/heads/t", afterOid: "{_ZERO}"}}]}}) {{ clientMutationId }} }}\'',
        "gh api graphql --input -",
        "gh -R a/b api graphql -f query='mutation { updateRefs(input: {}) { clientMutationId } }'",
    ],
)
def test_a_gh_api_call_that_could_delete_or_move_a_branch_is_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        f"gh api -X PATCH {_REFS} -F force=true -f sha=1",
        f"gh api -X POST {_REFS} -f force=true",
    ],
)
def test_a_move_of_a_ref_names_git_push_as_the_guarded_route(command: str) -> None:
    with pytest.raises(GhDeleteNotCanonical, match="git push"):
        gh_delete_routes(command)


def test_the_canonical_api_delete_is_still_a_route() -> None:
    (route,) = gh_delete_routes("gh api --hostname github.com -X DELETE repos/a/b/git/refs/heads/x")
    assert route.kind == "api"
    assert route.repository == "a/b"
    assert route.ref == "x"
    assert route.host == "github.com"
