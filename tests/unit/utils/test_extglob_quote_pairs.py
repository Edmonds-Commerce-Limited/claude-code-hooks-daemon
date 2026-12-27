"""The extended glob scan pairs quotes inside a substitution on their own (GitHub #1125)."""

from __future__ import annotations

import contextlib
import time

import pytest

from claude_code_hooks_daemon.utils.resolution_failure import IncompleteScanError
from claude_code_hooks_daemon.utils.secret_file_matching import _extglob_words
from tests.load_scaling import scaled_cpu_seconds

#: More text than any command a person writes; read twice over by a quadratic scan it is minutes.
_REPEATS = 4000
_CPU_SECONDS = 5.0


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ('echo "$(grep "^ *(a|b)" f)"', ["*(a|b)"]),
        ('echo "$(cat "$(grep "^ *(a|b)" f)")"', ["*(a|b)"]),
        ('echo "$(cat "a" !(x))"', ["!(x)"]),
        ('echo "$(cat "a)" !(x))" b', ["!(x)"]),
        ('echo "a" !(x) "b"', ["!(x)"]),
        ('echo "$(cat "a" !(x)', ["!(x)"]),
        ('echo "\\$(cat" !(x) "b"', ["!(x)"]),
    ],
)
def test_each_group_is_the_word_bash_reads(text: str, words: list[str]) -> None:
    assert _extglob_words(text) == words


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "text",
    [
        'echo "n: $(grep -c "a" <<< "$out")" @(x);' * _REPEATS,
        '"$( \' " "$( \' " (' * _REPEATS,
        '"$(a "b" (' * _REPEATS,
        '"$(a" (' * _REPEATS,
    ],
    ids=["closed", "beside-apostrophes", "never-closed", "never-closed-short"],
)
def test_a_long_text_is_read_in_time(text: str) -> None:
    before = time.process_time()
    with contextlib.suppress(IncompleteScanError):  # the scan's own bound on what it reads twice
        _extglob_words(text)
    assert time.process_time() - before < scaled_cpu_seconds(_CPU_SECONDS)
