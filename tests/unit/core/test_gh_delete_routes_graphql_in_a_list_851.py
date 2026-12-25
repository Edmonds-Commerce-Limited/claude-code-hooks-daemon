"""A GraphQL call in a list is read as it is on its own (GitHub #851).

Two harmless ``gh api graphql`` calls joined by ``&&`` were refused as a possible
branch delete, though each alone passed. A document written out in the command is
read; one that is not, or that deletes or moves a ref, is refused as before.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import GhDeleteUnreadable, gh_delete_routes

_VIEWER = "gh api graphql -f query='query { viewer { login } }'"
_ADD = (
    "gh api graphql -H 'GraphQL-Features: sub_issues' "
    '-f query=\'mutation { addSubIssue(input: {issueId: "a", subIssueId: "b"}) { issue { id } } }\''
)
_WITH_VARIABLE = (
    "gh api graphql -F n=5 "
    '-f query=\'query($n: Int!) { repository(owner: "o", name: "r") { issue(number: $n) { id } } }\''
)
_DELETE = (
    "gh api graphql -f query='mutation { deleteRef(input: {refId: \"a\"}) { clientMutationId } }'"
)
_MOVE = (
    'gh api graphql -f query=\'mutation { updateRef(input: {refId: "a", oid: "b"}) '
    "{ clientMutationId } }'"
)


@pytest.mark.parametrize(
    "command",
    [
        f"{_VIEWER} && {_VIEWER}",
        f"{_ADD} && {_VIEWER}",
        f"{_ADD} --jq '.data' ; {_ADD}",
        f"echo start; {_VIEWER} --jq '.data.viewer.login' 2>&1",
        f"{_WITH_VARIABLE} && {_VIEWER}",
        f'{_VIEWER} && {_WITH_VARIABLE.replace("n=5", chr(39) + "n=5" + chr(39))}',
        _WITH_VARIABLE.replace("n=5", 'n="$N"') + " && echo done",
        "for i in 1 2; do " + _WITH_VARIABLE.replace("n=5", 'n="$i"') + "; done",
        f"{_VIEWER} | jq -r '.data'",
        f"{_VIEWER} && gh pr list",
        f"{_VIEWER} > out.json",
        f"{_VIEWER} 2>&1",
        f"{_VIEWER} > out.json 2>&1",
        f'{_VIEWER} > "$D/out.json"',
        f"D=x && {_VIEWER} > $D/out.json && {_VIEWER} >> $D/out.json",
        f"{_VIEWER} 2>&1 | jq -r '.data' > out.txt; cat out.txt",
    ],
)
def test_a_document_that_can_be_read_is_read(command: str) -> None:
    assert gh_delete_routes(command, Path("/nonexistent")) == []


@pytest.mark.parametrize(
    "command",
    [
        f"{_VIEWER} && {_DELETE}",
        f"{_DELETE} && {_VIEWER}",
        f"{_VIEWER}; {_MOVE}",
        f"for i in 1 2; do {_DELETE}; done",
        f"{_DELETE} > out.json",
        f"{_VIEWER} > out.json && {_DELETE} 2>&1",
        f"{_VIEWER} > out.json; gh api -X DELETE repos/o/r/git/refs/heads/x > o",
        f"{_VIEWER} > out.sh | bash",
        f"bash -c 'gh api -X DELETE repos/o/r/git/refs/heads/x' > o; {_VIEWER}",
        f"echo $(gh api -X DELETE repos/o/r/git/refs/heads/x) > o; {_VIEWER}",
        # What the document says is not written out.
        f'{_VIEWER} && gh api graphql -f query="$Q"',
        f"{_VIEWER} && gh api graphql -f query=$Q",
        f'{_VIEWER} && gh api graphql -f query="mutation {{ a: $M(input: {{}}) {{ id }} }}"',
        'for m in deleteRef; do gh api graphql -f query="mutation { a: $m(input: {}) { id } }"; done',
        f"{_VIEWER} && gh api graphql -F query=@document.graphql",
        f"{_VIEWER} && gh api graphql --input body.json",
        f"{_VIEWER} && gh api graphql",
        # An unquoted value may add words, a quoted one may be the document itself.
        f"{_VIEWER} && {_WITH_VARIABLE.replace('n=5', 'n=$N')}",
        _VIEWER + " && gh api graphql -f \"$FIELD\" -f query='query { viewer { login } }'",
        _VIEWER + " && gh api graphql \"$FIELD\" -f query='query { viewer { login } }'",
        # A name the loop sets is not a variable of the document.
        'for n in x; do gh api graphql -f query="mutation(\\$n: Int) { a: $n }"; done',
        # Another endpoint beside it.
        f"{_VIEWER} && gh api -X DELETE repos/o/r/git/refs/heads/x",
        f"{_VIEWER} && gh api graphql git/refs/heads/x -f query='query {{ a }}'",
    ],
)
def test_what_deletes_moves_or_cannot_be_read_is_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command, Path("/nonexistent"))
