"""A backslash in the output filter of a ``gh api`` call that only reads hides no option.

The filter counts only as one single-quoted word of a call that this shell reads itself. Every
refused command has a twin that is allowed, so the refusal comes from what is named beside it.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete
from tests.unit.core.test_gh_delete_routes_get_shapes_851 import _DELETES

#: A value the guard does not put in, so the address stays one it cannot read.
_FRONT = "cd src && R=n; "
_ADDRESS = "repos/o/$R/git/matching-refs/heads/main"
_FILTER = r"'.a\n'"
_READ = f"gh api {_ADDRESS} --jq {_FILTER}"

_ALLOWED = {
    "long-name": _READ,
    "letter": f"gh api {_ADDRESS} -q {_FILTER}",
    "template": f"gh api {_ADDRESS} --template {_FILTER}",
    "template-letter": f"gh api {_ADDRESS} -t {_FILTER}",
    "in-front-of-the-address": f"gh api --jq {_FILTER} {_ADDRESS}",
    "in-a-pipe": f"{_READ} | cat",
    "in-a-list": f"{_READ}; echo done",
    "in-a-substitution": f'x=$({_READ}); echo "$x"',
    "behind-a-time-limit": f"timeout 25 {_READ}",
    "program-of-a-shell": f'sh -c "{_READ}"',
    # The older check refused this read because it could not read the text; it is one GET of one
    # address.
    "filter-in-double-quotes": rf'gh api {_ADDRESS} --jq ".a\\n"',
}

_REFUSED = {
    "escaped-option-behind": rf"{_READ} -\X POST",
    "escaped-option-in-front": rf"gh api -\X POST {_ADDRESS} --jq {_FILTER}",
    "delete-with-a-filter-in-double-quotes": rf'gh api -X DELETE {_ADDRESS} --jq ".a\\n"',
    # Two conditions hold it: the filter is not written out, and the call in it is no GET.
    # That each does so by itself is read in the code only.
    "filter-in-double-quotes-that-deletes": (
        f'gh api {_ADDRESS} --jq ".a$(gh api -X DELETE repos/o/n/git/refs/heads/x)"'
    ),
    "option-word-in-another-text": rf"""gh api {_ADDRESS} -H "a --jq '" -\X POST -H "'" """,
    "text-run-again": f"eval {_READ}",
    "writing-option-in-front": f"gh api -X POST {_ADDRESS} --jq {_FILTER}",
    "writing-option-behind": f"{_READ} -f a=b",
    "method-in-a-variable": f'{_READ} -X "$M"',
    "here-document": f"{_READ} <<'EOF'\nx\nEOF",
    "read-again-elsewhere": f"ssh h {_READ}",
    "read-again-behind-an-escaped-end": rf"ssh h a\; {_READ}",
    "filter-with-an-embedded-quote": rf"gh api {_ADDRESS} --jq '.a\n'\''b'",
    "filter-with-a-substitution": f"gh api {_ADDRESS} --jq {_FILTER}$(cat a)",
    "second-option-behind-the-filter": rf"{_READ} --me\thod POST",
    "second-call-with-an-escaped-option": rf"{_READ}; gh api -\X POST {_ADDRESS}",
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED)
def test_a_backslash_in_the_filter_of_a_read_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(_FRONT + command) is False


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED)
def test_a_call_that_may_write_is_still_judged(command: str) -> None:
    assert names_a_gh_delete(_FRONT + command) is True


@pytest.mark.parametrize(
    "command",
    [
        f"gh api -X DELETE {_ADDRESS} --jq {_FILTER}",
        f"{_READ} --method POST",
        f"{_READ} -F force=true",
        f"gh api -X DELETE repos/o/$R/git/refs/heads/main --jq {_FILTER}",
    ],
    ids=["method-in-front", "method-behind", "field", "deleting-path"],
)
def test_no_delete_that_was_refused_is_allowed_now(command: str) -> None:
    assert names_a_gh_delete(_FRONT + command) is True


@pytest.mark.parametrize("command", _DELETES)
def test_a_read_with_a_filter_in_front_hides_no_delete(command: str) -> None:
    assert names_a_gh_delete(f"{_FRONT}{_READ}\n{command}") is True


def test_known_limit_a_read_in_a_condition_is_refused() -> None:
    """A line with a condition is judged as a whole."""
    assert names_a_gh_delete(f"{_FRONT}if {_READ}; then echo yes; fi") is True
