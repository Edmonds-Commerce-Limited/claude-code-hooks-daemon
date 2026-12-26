"""Which words of a ``go test`` command are patterns for test names."""

import pytest

from claude_code_hooks_daemon.utils.go_test_patterns import go_test_pattern_indexes

_PATTERN = "'Test(A|B).*'"


@pytest.mark.parametrize(
    ("words", "indexes"),
    [
        (["test", "-run", _PATTERN], [2]),
        (["test", "--run", _PATTERN, "./..."], [2]),
        (["test", "./...", "-run", _PATTERN], [3]),
        (["test", "-v", "-count=1", "-run", _PATTERN, "./..."], [4]),
        (["test", f"-run={_PATTERN}"], [1]),
        (["test", f"--run={_PATTERN}", "./x"], [1]),
        (["test", "'-run=Test.*'"], [1]),
        (["test", "-run", "'^$'", "-bench", "'.*'"], [2, 4]),
        (["test", "-skip", _PATTERN, "-list", _PATTERN], [2, 4]),
        (["test", "-test.run", _PATTERN], [2]),
        (["-C", "sub", "test", "-run", _PATTERN], [4]),
        (["-C=sub", "test", "-run", _PATTERN], [3]),
    ],
)
def test_the_patterns_are_found(words: list[str], indexes: list[int]) -> None:
    assert go_test_pattern_indexes(words) == indexes


@pytest.mark.parametrize(
    "words",
    [
        [],
        ["test"],
        ["test", "-run"],
        ["test", _PATTERN],
        ["test", "-exec", _PATTERN],
        ["test", "-coverprofile", _PATTERN],
        ["test", "-args", "-run", _PATTERN],
        ["test", "--args", f"-run={_PATTERN}"],
        ["run", "-run", _PATTERN],
        ["vet", "-list", _PATTERN],
        ["-C"],
        ["$verb", "-run", _PATTERN],
    ],
)
def test_no_other_word_is_a_pattern(words: list[str]) -> None:
    assert go_test_pattern_indexes(words) == []
