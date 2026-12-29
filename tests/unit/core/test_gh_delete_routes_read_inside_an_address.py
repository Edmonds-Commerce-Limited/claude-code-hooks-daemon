"""A read whose quoted address asks another read for a part of it.

In double quotes the address stays one word, and what the substitution runs is judged as a command
of its own. Without them it may become several words, an option among them.
"""

import time

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete
from tests.load_scaling import scaled_cpu_seconds
from tests.unit.core.test_gh_delete_routes_get_shapes_851 import _DELETES

_RUNS = "repos/o/r/actions/runs"
_PLAIN = f"gh api {_RUNS} --jq .id"
_QUOTED = f"gh api '{_RUNS}' --jq '.runs[0].id'"
_LOG = "timeout 25 gh api repos/o/r/actions/jobs/1/logs | grep -c -E 'a|b'"
_INSIDE = f"{_RUNS}/$(timeout 25 {_PLAIN})/jobs"

_ALLOWED = {
    "plain-inner-read": f'gh api "{_RUNS}/$({_PLAIN})/jobs"',
    "time-limit-inside": f'gh api "{_RUNS}/$(timeout 25 {_PLAIN})/jobs"',
    "time-limit-on-both": f'timeout 25 gh api "{_RUNS}/$(timeout 25 {_PLAIN})/jobs"',
    "filter-in-single-quotes": f'gh api "{_RUNS}/$({_QUOTED})/jobs"',
    "filter-behind-the-address-too": f"gh api \"{_RUNS}/$({_QUOTED})/jobs\" --jq '.jobs[].id'",
    "three-reads": f'timeout 25 {_PLAIN}; timeout 25 gh api "{_INSIDE}"; {_LOG}',
}
_REFUSED = {
    "address-without-quotes": f"gh api {_RUNS}/$({_PLAIN})/jobs",
    "three-reads-without-quotes": f"timeout 25 {_PLAIN}; timeout 25 gh api {_INSIDE}; {_LOG}",
    "method-quoted": f'gh api -X "$({_QUOTED})" {_RUNS}',
    "method-without-quotes": f"gh api -X $({_QUOTED}) {_RUNS}",
    "whole-option-quoted": f'gh api "$({_QUOTED})" {_RUNS}',
    "whole-option-without-quotes": f"gh api $({_QUOTED}) {_RUNS}",
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED.keys())
def test_a_read_inside_a_quoted_address_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED.keys())
def test_a_word_that_may_be_an_option_is_still_judged(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("delete", _DELETES)
@pytest.mark.parametrize(
    "call",
    [
        'gh api "repos/o/r/$({delete})"',
        "gh api repos/o/r/$({delete})",
        'gh api -X "$({delete})" repos/o/r',
        'gh api "$({delete})" repos/o/r',
        "gh api \"repos/o/r/$({delete} --jq '.a')\"",
    ],
    ids=["address", "address-without-quotes", "method", "whole-option", "with-a-quoted-filter"],
)
def test_a_delete_inside_the_substitution_is_found(call: str, delete: str) -> None:
    assert names_a_gh_delete(call.replace("{delete}", delete)) is True


@pytest.mark.perf_sweep
@pytest.mark.parametrize("part", ["'a' ", "$('a' ", "' ", "'a'$("])
def test_the_time_stays_in_proportion_to_the_text(part: str) -> None:
    command = f'gh api "repos/o/r/$({part * 4000}'
    started = time.process_time()
    names_a_gh_delete(command)
    assert time.process_time() - started < scaled_cpu_seconds(2)
