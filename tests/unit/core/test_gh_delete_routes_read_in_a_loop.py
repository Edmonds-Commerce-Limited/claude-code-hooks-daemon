"""A ``gh api`` read in a ``for`` loop over written-out words is judged with each of them."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_LOOP = "for r in 111 222; do "
_ADDRESS = "repos/o/n/actions/runs/$r/jobs"
_REFS = "repos/o/n/git/refs/heads/$r"
_FILTER = "--jq '.jobs[]|select(.conclusion!=\"success\")|[.name,.id]|@tsv'"

_ALLOWED = {
    "address": f'{_LOOP}gh api "{_ADDRESS}"; done',
    "timeout": f'{_LOOP}timeout 25 gh api "{_ADDRESS}"; done',
    "query-behind-it": f'{_LOOP}gh api "{_ADDRESS}?per_page=100"; done',
    "filter": f'{_LOOP}gh api "{_ADDRESS}" {_FILTER}; done',
    "whole-line": f'{_LOOP}timeout 25 gh api "{_ADDRESS}?per_page=100" {_FILTER}; done',
    "braces": f'{_LOOP}gh api "{_ADDRESS.replace("$r", "${r}")}?per_page=100"; done',
    "something-printed-before": f'{_LOOP}echo "$r"; gh api "{_ADDRESS}?per_page=100"; done',
    "line-breaks": f'for r in 111 222\ndo\ngh api "{_ADDRESS}?per_page=100"\ndone',
}

_REFUSED = {
    "delete-of-a-named-branch": f'for r in main dev; do gh api -X DELETE "{_REFS}"; done',
    "delete-with-the-long-option": f'for r in main dev; do gh api --method DELETE "{_REFS}"; done',
    "delete-behind-the-address": f'for r in main dev; do gh api "{_REFS}" -X DELETE; done',
    "delete-with-a-timeout-and-a-filter": (
        f'for r in main dev; do timeout 25 gh api -X DELETE "{_REFS}" {_FILTER}; done'
    ),
    "delete-beside-the-read": (
        f'{_LOOP}gh api "{_ADDRESS}?per_page=100"; gh api -X DELETE "{_REFS}"; done'
    ),
    "delete-behind-the-loop": (
        f'{_LOOP}gh api "{_ADDRESS}?per_page=100"; done; '
        "gh api -X DELETE repos/o/n/git/refs/heads/main"
    ),
    "method-from-the-word": (
        'for r in GET DELETE; do gh api -X "$r" "repos/o/n/git/refs/heads/a"; done'
    ),
    "method-from-the-bare-word": (
        "for r in GET DELETE; do gh api -X $r repos/o/n/git/refs/heads/a; done"
    ),
    "option-from-the-word": (
        'for r in -XDELETE; do gh api "$r" "repos/o/n/git/refs/heads/a"; done'
    ),
    "option-from-the-bare-word": (
        "for r in '-X DELETE'; do gh api $r repos/o/n/git/refs/heads/a; done"
    ),
    "words-out-of-a-substitution": (
        'for r in $(cat list); do gh api "$r" "repos/o/n/git/refs/heads/a"; done'
    ),
    "words-out-of-a-variable": (
        'for r in $LIST; do gh api "$r" "repos/o/n/git/refs/heads/a"; done'
    ),
    "set-again-in-the-loop": (
        'for r in 111; do r=-XDELETE; gh api "$r" "repos/o/n/git/refs/heads/a"; done'
    ),
    "read-again-in-the-loop": (
        'for r in 111; do read r; gh api "$r" "repos/o/n/git/refs/heads/a"; done'
    ),
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED)
def test_a_read_of_each_word_of_a_loop_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED)
def test_a_delete_through_a_loop_is_still_judged(command: str) -> None:
    assert names_a_gh_delete(command) is True
