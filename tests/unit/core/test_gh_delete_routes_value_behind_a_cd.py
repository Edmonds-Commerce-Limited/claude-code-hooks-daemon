"""The address of a ``gh api`` read in a variable that is set behind a ``cd`` and ``&&``."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_REFS = "git/matching-refs/heads/main"
_SET = "cd . && K=repos/o/n; "
_READ = f"gh api $K/{_REFS}"
_DELETE = "gh api -X DELETE $K/git/refs/heads/main"

_ALLOWED = {
    "bare": _SET + _READ,
    "other-folder": f"cd src && K=repos/o/n; {_READ}",
    "set-behind-a-semicolon": f"cd .; K=repos/o/n; {_READ}",
    "set-in-front": f"K=repos/o/n; cd . && {_READ}",
    "no-change-of-folder": f"K=repos/o/n; {_READ}; gh api $K/commits/main",
    "filter": f"{_SET}{_READ} --jq '.[].ref'",
    "in-braces": f"{_SET}gh api ${{K}}/{_REFS}",
    "in-double-quotes": f'{_SET}gh api "$K/{_REFS}"',
    # Allowed by the older check, which reads the address here.
    "address-without-a-name": f'gh api repos/o/n/{_REFS} --jq ".a$M"',
    "sleep-in-front": f"sleep 5; {_SET}{_READ}",
    "sleep-between": f"{_SET}sleep 5; {_READ}",
    "line-break": f"cd . && K=repos/o/n\n{_READ}",
    "two-values": "cd . && K=repos/o/n && B=heads/main; gh api $K/git/matching-refs/$B",
    "value-in-a-value": f"cd src && O=a/b && K=repos/$O; {_READ}",
    # The older check refused this read because it could not read the text; it is one GET of one
    # address.
    "word-that-is-no-address": f"cd . && K=repos; gh api $K/o/n/{_REFS}",
    "in-a-pipe": f"{_SET}{_READ} | cat",
    "pipe-to-grep": f"{_SET}{_READ} | grep main",
    "pipe-to-cut": f"{_SET}{_READ} | cut -c 1-80",
    "two-reads": (
        f"{_SET}{_READ} --jq '.[].ref' | cut -c 1-80; "
        "gh api $K/commits/main --jq '.sha' | cut -c 1-12"
    ),
}

_REFUSED = {
    "delete": _SET + _DELETE,
    "delete-with-a-filter": f"{_SET}{_DELETE} --jq '.a'",
    "delete-behind-a-read": f"{_SET}{_READ}; {_DELETE}",
    "delete-with-a-pipe-to-grep": f"{_SET}{_DELETE} | grep main",
    "delete-with-a-pipe-to-cut": f"{_SET}{_DELETE} | cut -c 1-80",
    "delete-behind-a-read-with-a-pipe": (
        f"{_SET}{_READ} --jq '.[].ref' | cut -c 1-80; {_DELETE} --jq '.a' | cut -c 1-12"
    ),
    "delete-in-front-of-a-read-with-a-pipe": (
        f"{_SET}{_DELETE} --jq '.a' | cut -c 1-12; {_READ} --jq '.[].ref' | cut -c 1-80"
    ),
    "field": f"{_SET}{_READ} -F force=true",
    "method-in-a-variable": f"cd . && M=DELETE; gh api -X $M repos/o/n/{_REFS}",
    "address-and-method-in-variables": f"cd . && M=DELETE && K=repos/o/n; gh api -X $M $K/{_REFS}",
    "read-method-that-may-not-be-set": f"cd . && M=GET; gh api -X $M repos/o/n/{_REFS}",
    "delete-of-a-word-that-is-no-address": f"cd . && K=repos; gh api -X DELETE $K/o/n/{_REFS}",
    "delete-of-a-branch-behind-a-word-that-is-no-address": (
        "cd . && K=repos; gh api -X DELETE $K/o/n/git/refs/heads/x"
    ),
    "value-with-an-option-in-front": f"cd src && K='-X DELETE repos/o/n'; {_READ}",
    "value-with-an-option-behind": f"cd src && K='repos/o/n -X DELETE'; {_READ}",
    "value-with-a-blank": f"cd src && K='repos/o/n a'; {_READ}",
    "value-with-a-star": f"cd src && K=repos/o/*; {_READ}",
    "value-with-a-substitution": f"cd src && K=repos/o/$(a); {_READ}",
    "value-with-an-unknown-variable": f"cd src && K=repos/$O/n; {_READ}",
    "filter-with-a-variable": f'{_SET}{_READ} --jq ".a$M"',
    "joined-filter-with-a-variable": f'{_SET}{_READ} --jq=".a$M"',
    "template-with-a-variable": f'{_SET}{_READ} --template ".a$M"',
    "filter-with-a-substitution": f'{_SET}{_READ} --jq ".a$(cat a)"',
    "set-twice": f"{_SET}K=repos/o/m; {_READ}",
    "set-before-as-well": f"K=-XDELETE; {_SET}{_READ}",
    "set-by-read": f"{_SET}read K; {_READ}",
    "behind-or": f"cd . || K=repos/o/n; {_READ}",
    "or-in-front": f"cd . || cd .. && K=repos/o/n; {_READ}",
    "in-a-condition": f"if cd .; then K=repos/o/n; fi; {_READ}",
    "in-a-subshell": f"(cd . && K=repos/o/n); {_READ}",
    "file-of-values-in-front": f". ./a && K=repos/o/n; {_READ}",
    "file-of-values-between": f"{_SET}. ./a; {_READ}",
    "file-of-values-behind-a-cd": f"cd . && . ./a; K=repos/o/n; {_READ}",
    "unknown-program-in-front": f"a && K=repos/o/n; {_READ}",
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED)
def test_a_read_of_an_address_set_behind_a_cd_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED)
def test_a_delete_or_an_unsure_value_is_still_judged(command: str) -> None:
    assert names_a_gh_delete(command) is True
