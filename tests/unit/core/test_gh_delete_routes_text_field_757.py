"""GitHub #757: a text field filled from a file is data, and no remote branch delete.

``-f body="$(cat <path>)"`` is one word whatever the file holds, so it cannot add a method,
an endpoint or a field. Everything beside it is judged as before. A PATCH of a literal
endpoint that is no ref, branch or repository changes no branch, like a POST.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_COMMENT = "repos/acme/widget/issues/comments/123"
_REF = "repos/acme/widget/git/refs/heads/topic"

_TEXT_FIELDS = [
    f"gh api -X PATCH {_COMMENT} -f body=hi",
    "gh api -X PATCH repos/acme/widget/issues/7 -f state=closed",
    "gh api -X PATCH repos/acme/widget/milestones/3 -F state=open",
    f'gh api -X PATCH {_COMMENT} -f body="$(cat notes/reply.md)"',
    f'gh api -X PATCH {_COMMENT} -f "body=$(cat notes/reply.md)"',
    f'gh api --method PATCH {_COMMENT} --raw-field body="$(cat reply.md)" --jq .html_url',
    f'gh api {_COMMENT} -X PATCH -F body="$(cat reply.md)"',
    'gh api repos/acme/widget/issues/7 -X PATCH -f title="$(cat t.txt)" -f body="$(cat b.md)"',
    'gh api repos/acme/widget/issues/7/comments -f body="$(cat reply.md)"',
]

_STILL_JUDGED = [
    # A PATCH that could reach a branch.
    "gh api -X PATCH repos/acme/widget -f default_branch=x -f x=git/refs",
    f"gh api -X PATCH {_REF} -f sha=abc",
    "gh api -X PATCH repos/acme/widget/issues/../git/refs/heads/topic -f sha=abc",
    'gh api -X PATCH "$(cat endpoint)" -f body=hi',
    # The endpoint or the method decides, not the field.
    f'gh api -X DELETE {_REF} -f body="$(cat reply.md)"',
    f'gh api -X PATCH {_REF} -f sha=abc -F force=true -f body="$(cat reply.md)"',
    f'gh api -X "$M" {_REF} -f body="$(cat reply.md)"',
    f'gh api -f body="$(cat reply.md)" $(cat args) {_COMMENT}',
    'gh api -f body="$(cat reply.md)" "$(cat endpoint)" -X DELETE',
    # Not one word: the shell splits the value, or the quotes around it are another string's.
    f"gh api -X PATCH {_COMMENT} -f body=$(cat reply.md)",
    f'gh api -H "X: y -f body="$(cat reply.md)" z" {_REF}',
    # The name of the field, or what the substitution runs, is not plain.
    f'gh api -X PATCH {_COMMENT} -f "$(cat reply.md)"',
    f'gh api -X PATCH {_COMMENT} -f body="$(cat a; gh api -X DELETE {_REF})"',
    f'gh api -X PATCH {_COMMENT} -f body="$(gh api -X DELETE {_REF})"',
    'gh api graphql -f query="$(cat q.graphql)"',
    # Another command beside it.
    f'gh api -X PATCH {_COMMENT} -f body="$(cat reply.md)"; gh api -X DELETE {_REF}',
]


@pytest.mark.parametrize("command", _TEXT_FIELDS)
def test_a_text_field_read_from_a_file_is_no_delete(command: str) -> None:
    assert not names_a_gh_delete(command)


@pytest.mark.parametrize("command", _STILL_JUDGED)
def test_what_stands_beside_the_field_is_still_judged(command: str) -> None:
    assert names_a_gh_delete(command)
