"""What stands beside a ``gh api`` read, in each shape of a line that only reads (GitHub #1241).

Every row is refused. The reads of the lines alone are rows of the other files of this family.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_REF = "repos/o/n/git/refs/heads"
_REFS = "git/matching-refs/heads/main"
_FIND = "| grep -E 'error|delete|force'"
_PLAIN = "gh api repos/o/n/commits/main"
_LOOP = f"for j in 111 222; do gh api repos/o/n/actions/jobs/$j/logs {_FIND}; done"
_VALUE = f"cd . && K=repos/o/n; gh api $K/{_REFS}"
#: A line that only reads, and a delete that is written in the same shape.
_SHAPES = {
    "filter": (
        r"gh api repos/o/n/commits --jq '.a\n'",
        rf"gh api -X DELETE {_REF}/main --jq '.a\n'",
    ),
    "value": (_VALUE, "cd . && B=repos/o/n; gh api -X DELETE $B/git/refs/heads/main"),
    "program-behind": (
        "gh api repos/o/n/tarball/0123abc > a.tgz && tar -xzf a.tgz",
        f"gh api -X DELETE {_REF}/main > b.txt && rm -f b.txt",
    ),
    "inner-read": (
        f'gh api "repos/o/n/commits/$({_PLAIN} --jq .sha)" {_FIND}',
        f'gh api -X DELETE "{_REF}/$({_PLAIN} --jq .sha)"',
    ),
    "loop": (_LOOP, f"for b in main dev; do gh api -X DELETE {_REF}/$b; done"),
    "loop-quoted": (_LOOP, f'for b in main dev; do gh api -X DELETE "{_REF}/$b"; done'),
    "statements-in-the-address": (
        f'gh api "repos/o/n/contents/a?ref=$(test -f a && echo main || echo dev)" {_FIND}',
        f'gh api -X DELETE "{_REF}/$(test -f a && echo main || echo dev)"',
    ),
    "two-names": (
        f"{_VALUE}; for j in 111 222; do gh api $K/actions/jobs/$j/logs {_FIND}; done",
        "B=repos/o/n; for b in x y; do gh api -X DELETE $B/git/refs/heads/$b; done",
    ),
}
_PLACES = {
    "first": "{delete}; {read}; {plain}",
    "in-the-middle": "{plain}; {delete}; {read}",
    "last": "{plain}; {read}; {delete}",
}
#: Each stands beside a line that only reads: no read, no listed program, or a call that hides.
_BESIDE = {
    "call-that-writes": "gh issue close 1",
    "call-that-may-write": "gh api repos/o/n/issues -f title=a",
    "program-that-is-not-listed": "make",
    "bare-expansion": "gh api $X",
    "bare-expansion-behind-an-address": "gh api repos/o/n/commits/main $X",
    "method-from-an-expansion": 'gh api -X "$M" repos/o/n/commits/main',
    "method-from-a-substitution": 'gh api -X "$(cat m)" repos/o/n/commits/main',
    "body-from-a-file": "gh api repos/o/n/issues --input a.json",
}
_READ_OF_A_VALUE = f"gh api $K/{_REFS}"
_VALUES = {
    "method-and-address": f"cd . && K='-X DELETE repos/o/n'; {_READ_OF_A_VALUE}",
    "address-and-method": f"cd . && K='repos/o/n -X DELETE'; {_READ_OF_A_VALUE}",
    "second-word": f"cd . && K='repos/o/n a'; {_READ_OF_A_VALUE}",
    "from-a-substitution": f"cd . && K=$(cat k); {_READ_OF_A_VALUE}",
    "set-behind-the-call": f"cd . && {_READ_OF_A_VALUE}; K=repos/o/n",
    "other-value-in-a-condition": f"{_VALUE}; if test -f a; then K=$X; fi; {_READ_OF_A_VALUE}",
    "other-value-behind-or": f"{_VALUE}; test -f a || K=$X; {_READ_OF_A_VALUE}",
    "exported": f"cd . && export K=$X; {_READ_OF_A_VALUE}",
    "exported-plain": f"cd . && export K=repos/o/n; {_READ_OF_A_VALUE}",
    "declared": f"cd . && declare K=$X; {_READ_OF_A_VALUE}",
    "declared-plain": f"cd . && declare K=repos/o/n; {_READ_OF_A_VALUE}",
}


@pytest.mark.parametrize("place", _PLACES)
@pytest.mark.parametrize("shape", _SHAPES)
def test_a_delete_beside_reads_is_one_wherever_it_stands(shape: str, place: str) -> None:
    read, delete = _SHAPES[shape]
    command = _PLACES[place].format(read=read, delete=delete, plain=_PLAIN)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("beside", _BESIDE.values(), ids=_BESIDE)
@pytest.mark.parametrize("read", [_LOOP, _VALUE], ids=["loop", "value"])
@pytest.mark.parametrize("line", ["{read}; {beside}", "{beside}; {read}"], ids=["last", "first"])
def test_a_line_with_more_than_reads_is_judged_as_before(line: str, read: str, beside: str) -> None:
    assert names_a_gh_delete(line.format(read=read, beside=beside)) is True


@pytest.mark.parametrize("command", _VALUES.values(), ids=_VALUES)
def test_an_address_whose_value_is_not_sure_is_judged_as_before(command: str) -> None:
    assert names_a_gh_delete(command) is True
