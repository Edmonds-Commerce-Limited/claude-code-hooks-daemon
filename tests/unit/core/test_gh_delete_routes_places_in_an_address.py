"""Where a value without quotes may stand in the address of a ``gh api`` read (GitHub #1241).

The list of places is closed. A value in any other place is judged as before.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_REF = "git/refs/heads/x"
_FIND = "| grep -E 'error|delete|force'"
_TWENTY = " ".join(f"n{place}" for place in range(20))

#: A read with a value in each place, and the same line with the method of a delete.
_PLACES = {
    "beginning": f"K=repos/o/n; {{call}} $K/commits/main {_FIND}",
    "beginning-first-part": f"K=repos; {{call}} $K/o/n/commits/main {_FIND}",
    "commits": f"for s in 0123abc 4567def; do {{call}} repos/o/n/commits/$s {_FIND}; done",
    "jobs": f"for j in 111 222; do {{call}} repos/o/n/actions/jobs/$j/logs {_FIND}; done",
    "matching-refs": f"B=heads/main; {{call}} repos/o/n/git/matching-refs/$B {_FIND}",
    "name-of-the-repository": f"R=n; {{call}} repos/o/$R/commits/main {_FIND}",
    "two-places": f"R=n; s=0123abc; {{call}} repos/o/$R/commits/$s {_FIND}",
    "twenty-jobs": f"for j in {_TWENTY}; do {{call}} repos/o/n/actions/jobs/$j {_FIND}; done",
    "twenty-files": (
        f"R=n; for j in {_TWENTY}; do {{call}} repos/o/$R/commits/main {_FIND} > $j.txt; done"
    ),
    "behind-a-chain-that-ended": f"cd src && K=repos/o/n; {{call}} $K/commits/main {_FIND}",
    # In double quotes a value is one word in any place.
    "in-double-quotes-in-any-place": (
        f'for n in refs; do {{call}} "repos/o/r/git/$n/heads/x" {_FIND}; done'
    ),
}
_ELSEWHERE = {
    "part-of-a-ref-path": f"n=refs; gh api repos/o/r/git/$n/heads/x {_FIND}",
    "part-of-a-ref-path-in-braces": f"n=refs; gh api repos/o/r/git/${{n}}/heads/x {_FIND}",
    "part-of-a-ref-path-from-a-substitution": "gh api repos/o/r/git/$(echo refs)/heads/x",
    "ref-path-in-the-value": f"x=git/refs; gh api repos/o/r/$x/heads/x {_FIND}",
    "ref-path-at-the-beginning": f"K=repos/o/r/git/refs; gh api $K/heads/x {_FIND}",
    "ref-path-at-the-beginning-behind-a-chain": (
        f"cd sub && K=repos/o/r/git/refs; gh api $K/heads/x {_FIND}"
    ),
    "branch-of-a-ref-path": f"b=x; gh api repos/o/r/git/refs/heads/$b {_FIND}",
    "commits-below-a-ref-path": f"s=x; gh api repos/o/r/git/refs/heads/commits/$s {_FIND}",
    "above-behind-commits": f"s=../git/refs/heads/x; gh api repos/o/r/commits/$s {_FIND}",
    "above-behind-jobs": f"j=../../git/refs; gh api repos/o/r/actions/jobs/$j {_FIND}",
    "above-behind-matching-refs": (
        f"B=../refs/heads/x; gh api repos/o/r/git/matching-refs/$B {_FIND}"
    ),
    "above-behind-the-owner": f"R=n/{_REF}; gh api repos/o/$R {_FIND}",
    # What a value may hold there: no part that begins with a dot, and no more parts than named.
    "dot-first-at-the-beginning": f"K=repos/.o/n; gh api $K/commits/main {_FIND}",
    "dot-first-behind-commits": f"s=.a; gh api repos/o/r/commits/$s {_FIND}",
    "dot-first-behind-jobs": f"j=.1; gh api repos/o/r/actions/jobs/$j/logs {_FIND}",
    "dot-first-behind-matching-refs": f"B=heads/.a; gh api repos/o/r/git/matching-refs/$B {_FIND}",
    "dot-first-behind-the-owner": f"R=.n; gh api repos/o/$R/commits/main {_FIND}",
    "slash-behind-commits": f"s=a/b; gh api repos/o/r/commits/$s {_FIND}",
    "slash-behind-jobs": f"j=1/a; gh api repos/o/r/actions/jobs/$j {_FIND}",
    "slash-behind-the-owner": f"R=n/a; gh api repos/o/$R/commits/main {_FIND}",
    "two-parts-at-the-beginning": f"K=repos/o; gh api $K/n/commits/main {_FIND}",
    "longer-path-at-the-beginning": f"K=repos/o/n/commits; gh api $K/main {_FIND}",
    "other-word-at-the-beginning": f"K=orgs/o/n; gh api $K/commits/main {_FIND}",
    "more-behind-the-value": f"s=a; gh api repos/o/r/commits/$s.b {_FIND}",
    # Known limit, Task 4.40.
    "known-limit-branch-behind-branches": (
        f"for b in main dev; do gh api repos/o/n/branches/$b {_FIND}; done"
    ),
    # One good value and one that is not, in one loop: each value has to fit its place.
    "one-of-two-above-behind-commits": (
        f"for s in 0123abc ../git/refs/heads/x; do gh api repos/o/r/commits/$s {_FIND}; done"
    ),
    # Two conditions hold it: H is no known program, and a substitution is not one word.
    # Read in the code only.
    "substitution-named-like-a-variable": f"H=x; gh api repos/o/n/commits/$(H) {_FIND}",
    # Known limit: a name that may stand for more than 20 texts.
    "known-limit-more-than-twenty-texts": (
        f"for j in {_TWENTY} n20; do gh api repos/o/n/actions/jobs/$j {_FIND}; done"
    ),
    "known-limit-more-than-twenty-texts-in-two-places": (
        f"for j in {_TWENTY} n20; do gh api repos/o/$j/commits/$j {_FIND}; done"
    ),
    "known-limit-more-than-twenty-files": (
        f"R=n; for j in {_TWENTY} n20; do gh api repos/o/$R/commits/main {_FIND} > $j.txt; done"
    ),
    "last-of-twenty-one-above-behind-commits": (
        f"for s in {_TWENTY} ../git/refs/heads/x; do gh api repos/o/r/commits/$s {_FIND}; done"
    ),
}
#: Allowed by the older check too: no word of a delete stands in the line.
_ALLOWED_BEFORE = {
    "loop-in-a-loop": "for a in b c; do for d in e f; do gh api repos/$a/$d; done; done",
    "part-of-a-ref-path": "n=refs; gh api repos/o/r/git/$n/heads/x",
    "part-of-a-ref-path-in-braces": "n=refs; gh api repos/o/r/git/${n}/heads/x",
    "ref-path-at-the-beginning": "K=repos/o/r/git/refs; gh api $K/heads/x",
    "branch-of-a-ref-path": "b=x; gh api repos/o/r/git/refs/heads/$b",
    "above-behind-commits": "s=../git/refs/heads/x; gh api repos/o/r/commits/$s",
    "above-behind-jobs": "j=../../git/refs; gh api repos/o/r/actions/jobs/$j",
    "above-behind-matching-refs": "B=../refs/heads/x; gh api repos/o/r/git/matching-refs/$B",
    "above-behind-the-owner": "R=n/git/refs/heads/x; gh api repos/o/$R",
    "in-double-quotes": 'n=refs; gh api "repos/o/r/git/$n/heads/x"',
    "branch-behind-branches": "for b in main dev; do gh api repos/o/n/branches/$b; done",
}


@pytest.mark.parametrize("line", _PLACES.values(), ids=_PLACES)
def test_a_value_in_a_named_place_is_read(line: str) -> None:
    assert names_a_gh_delete(line.format(call="gh api")) is False


@pytest.mark.parametrize("line", _PLACES.values(), ids=_PLACES)
def test_a_delete_with_a_value_in_that_place_is_one(line: str) -> None:
    assert names_a_gh_delete(line.format(call="gh api -X DELETE")) is True


@pytest.mark.parametrize("command", _ALLOWED_BEFORE.values(), ids=_ALLOWED_BEFORE)
def test_what_the_older_check_allows_in_another_place_stays_allowed(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _ELSEWHERE.values(), ids=_ELSEWHERE)
def test_a_value_in_any_other_place_is_judged_as_before(command: str) -> None:
    assert names_a_gh_delete(command) is True
