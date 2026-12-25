"""GitHub #851: a `gh api` GET whose quoted address holds a variable deletes nothing.

A double-quoted variable stays one word. With one endpoint, no method but GET, no field and no
input, the call is a GET whatever that word says: as an option it would leave no endpoint.
"""

import time

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    _without_certain_gets,
    names_a_gh_delete,
)
from tests.load_scaling import scaled_cpu_seconds


@pytest.mark.parametrize(
    "command",
    [
        'gh api "$u"',
        'gh api "${u}"',
        'gh api -X GET "$u"',
        'gh api "$u" --method=GET',
        'gh api --paginate "$u"',
        'gh api "$base/jobs?page=1" --jq ".jobs[].name"',
        'gh api "$base/jobs?page=1" --jq \'.jobs[] | select(.x=="$y") | .name\'',
        'gh api "repos/o/n/git/refs/heads/$b"',
        'gh api "repos/$r/git/refs/heads/x" --jq .object.sha',
        'n=$(gh api "$base/jobs" --jq .total_count); echo $n',
        'n=$(gh api "$a"); m=$(gh api "$b"); echo $n $m',
        'gh api "$base/jobs" > out.json',
        'gh api "$base/jobs" 2>&1 | grep x',
        'for p in 1 2; do timeout 25 gh api "$base/jobs?page=$p" 2>/dev/null; done',
        "gh api \"$u\" -H 'Accept: application/vnd.github.raw'",
        'gh api "$(cat f)"',
        'gh api "repos/o/n/git/tags/$(git rev-parse v1)"',
        'gh api "repos/o/n/git/commits/$(git rev-parse "$t^{commit}")" --jq .sha',
        'x=$(gh api "repos/o/n/git/tags/$(git rev-parse v1)"); echo "$x"',
    ],
)
def test_a_certain_get_is_no_delete(command: str) -> None:
    assert not names_a_gh_delete(command)


@pytest.mark.parametrize(
    "command",
    [
        'gh api -X DELETE "$u"',
        'gh api "$u" -X DELETE',
        'gh api -X "$m" repos/o/n',
        'gh api -X"$m" repos/o/n',
        'gh api "-X$m" "$u"',
        'gh api "-X$m"',
        'gh api --method "$m" "$u"',
        'gh api "$m" "$u"',
        'gh api "$m" repos/o/n/git/refs/heads/x',
        'gh api -iXDELETE "$u"',
        "gh api $u",
        'gh api "$u"$v',
        'gh api "repos/o/n" $opts',
        'gh api "$u" $opts',
        'gh api "$u" > $D $opts',
        'gh api "$@"',
        'gh api "$*"',
        'gh api "${a[@]}"',
        'gh api "${@:2}"',
        'gh api "$u" -f x=y',
        'gh api "$u" --input body',
        'gh api "$u" -H "X-HTTP-Method-Override: DELETE"',
        'gh api "repos/o/n/$(gh api -X DELETE repos/o/n/git/refs/heads/x)"',
        'gh api "repos/o/n/$(gh api $v)"',
        'gh api "repos/o/n/$(git rev-parse v1)" -X DELETE',
        "gh api repos/o/n/$(cat f)",
        'gh api "$u" --jq "$(cat f)" $x',
        'gh api "$u" | xargs gh api -X DELETE',
        'gh api "$u" && gh api -X DELETE "$v"',
        'gh api "$u"; gh api $v',
        'eval gh api "$u" $x',
        'bash <<EOF\ngh api "$u"\ngh api $v\nEOF',
        'gh api $(gh api "$u")',
        'gh api "$u" \\\n -X DELETE',
    ],
)
def test_a_call_that_may_delete_stays_one(command: str) -> None:
    assert names_a_gh_delete(command)


def test_a_call_inside_a_quoted_script_is_left_in_the_text() -> None:
    """The inner quotes end the outer ones, so the variable splits into words."""
    command = 'bash -c "x; gh api "$u"; y"'
    assert _without_certain_gets(command) == command


@pytest.mark.perf_sweep
def test_a_long_address_is_read_in_linear_time() -> None:
    started = time.monotonic()
    names_a_gh_delete('gh api "' + "$aaaa" * 5000 + "!")
    assert time.monotonic() - started < scaled_cpu_seconds(5)
