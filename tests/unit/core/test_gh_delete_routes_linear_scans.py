"""The scans for ``gh`` words read each statement once, however often it names ``gh``.

Reading the rest of a statement again for each ``gh`` in it takes time with the square of
their number: several seconds for 1500 of them, while a hook is waited for.
"""

import time

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete
from tests.load_scaling import scaled_cpu_seconds

_MANY = 1500
_BOUND_SECONDS = 1.0


@pytest.mark.perf_sweep
@pytest.mark.parametrize("repeated", ["gh api a ", "$(gh api ", "gh pr a ", "$x-gh pr a "])
def test_many_gh_words_in_one_quoted_text_are_judged_in_time(repeated: str) -> None:
    command = f'x "{repeated * _MANY}"'
    start = time.process_time()
    names_a_gh_delete(command)
    assert time.process_time() - start < scaled_cpu_seconds(_BOUND_SECONDS)


@pytest.mark.parametrize(
    ("command", "deletes"),
    [
        ("gh issue view 1 gh pr merge 5 -d", True),
        ("echo a; timeout 5 gh pr merge 5 -d", True),
        ("$x/gh pr merge 5 -d; gh pr view 5", True),
        ("gh pr view 5; git branch -d merge", False),
    ],
)
def test_a_later_gh_word_of_a_statement_still_counts(command: str, deletes: bool) -> None:
    assert names_a_gh_delete(command) is deletes
