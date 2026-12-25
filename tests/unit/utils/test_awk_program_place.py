"""Where the program of an ``awk`` command stands: behind its name and its ``-F`` and ``-v`` options."""

import time

import pytest

from claude_code_hooks_daemon.utils.secret_file_matching import _ends_before_an_awk_program
from tests.load_scaling import scaled_cpu_seconds


@pytest.mark.parametrize(
    "text",
    [
        "awk ",
        "x | gawk  ",
        "/usr/bin/mawk\t",
        "$(awk ",
        "awk -F: ",
        "awk -F : ",
        "awk -F'[, ]+' ",
        'awk -F "a b" ',
        "awk -F: -F'x' ",
        "awk -F awk ",
        "awk 'p' f; awk -F, ",
        "awk -v a=b ",
        "awk -F: -v a=b ",
        "awk -F'a'b ",
    ],
)
def test_a_program_stands_next(text: str) -> None:
    assert _ends_before_an_awk_program(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "awk",
        "awk -F:",
        "awk -F ",
        "awk -F'x ",
        "awk 'p' ",
        "hawk ",
        "awkward ",
    ],
)
def test_no_program_stands_next(text: str) -> None:
    assert not _ends_before_an_awk_program(text)


@pytest.mark.perf_sweep
@pytest.mark.parametrize("repeated", ["\t-F!", " -F awk", " awk", " -F''", " -v a=b"])
def test_a_long_line_is_read_in_linear_time(repeated: str) -> None:
    started = time.monotonic()
    _ends_before_an_awk_program("awk" + repeated * 20000 + "'")
    assert time.monotonic() - started < scaled_cpu_seconds(5)
