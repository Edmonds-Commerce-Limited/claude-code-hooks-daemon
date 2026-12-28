"""The file patterns a program in a command hands to its own language's glob (GitHub #1160)."""

import time
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.utils import program_constants, program_texts
from claude_code_hooks_daemon.utils.program_glob_patterns import program_glob_patterns
from claude_code_hooks_daemon.utils.request_memo import request_memo_scope
from tests.load_scaling import scaled_cpu_seconds

_FOUND = {
    "python, single quotes": ("python3 -c \"import glob; glob.glob('dem*')\"", ["dem*"]),
    "python, escaped double quotes": ('python3 -c "import glob; glob.glob(\\"dem*\\")"', ["dem*"]),
    "python, double quotes in single": ("python3 -c 'glob.glob(\"dem*\")'", ["dem*"]),
    "python, a keyword argument after it": (
        "python3 -c \"glob.iglob('lib/k*', recursive=True)\"",
        ["lib/k*"],
    ),
    "python, a raw string": ("python3 -c \"glob.glob(r'dem*')\"", ["dem*"]),
    "python, a path method": ("python3 -c \"Path().glob('dem*')\"", ["dem*"]),
    "python, a path with a folder": ("python3 -c \"Path('lib').glob('k*')\"", ["lib/k*"]),
    "python, every folder below": (
        "python3 -c \"Path('lib').rglob('k*')\"",
        ["lib/k*", "lib/*/k*"],
    ),
    "python, two stars": ("python3 -c \"glob.glob('**/k*')\"", ["k*", "*/k*"]),
    "python, a heredoc": ("python3 - <<'E'\nglob.glob('dem*')\nE", ["dem*"]),
    "python, white space": ("python3 - <<'E'\nglob.glob(\n    'dem*',\n)\nE", ["dem*"]),
    "ruby, a call": ("ruby -e 'Dir.glob(\"dem*\")'", ["dem*"]),
    "ruby, no brackets": ("ruby -e 'Dir.glob \"dem*\"'", ["dem*"]),
    "ruby, an index": ("ruby -e 'Dir[\"dem*\"]'", ["dem*"]),
    "node": ("node -e \"require('fs').globSync('dem*')\"", ["dem*"]),
    "perl": ("perl -e 'print glob(\"dem*\")'", ["dem*"]),
    "php": ("php -r 'print_r(glob(\"dem*\"));'", ["dem*"]),
    "two calls": ("python3 -c \"glob.glob('a*'); glob.glob('b*')\"", ["a*", "b*"]),
}

_NONE = {
    "no interpreter": "grep -n \"glob.glob('dem*')\" src",
    "everything in a folder": "python3 -c \"glob.glob('*')\"",
    "everything in a named folder": "python3 -c \"glob.glob('lib/*')\"",
    "everything below": "python3 -c \"Path('.').rglob('*')\"",
    "no pattern": "python3 -c \"glob.glob('lib/a.py')\"",
    "a value the program computes": "python3 -c \"glob.glob(f'{d}/k*')\"",
    "a variable": 'python3 -c "glob.glob(pattern)"',
    "another call": "python3 -c \"print('dem*')\"",
    "a longer name": "python3 -c \"myglob('dem*')\"",
}


@pytest.mark.parametrize(("command", "patterns"), _FOUND.values(), ids=_FOUND.keys())
def test_a_pattern_that_spells_part_of_a_name_is_found(command: str, patterns: list[str]) -> None:
    assert program_glob_patterns(command) == patterns


@pytest.mark.parametrize("command", _NONE.values(), ids=_NONE.keys())
def test_what_names_no_file_is_not(command: str) -> None:
    assert program_glob_patterns(command) == []


def test_a_command_is_cut_into_its_texts_once() -> None:
    command = "python3 -c \"import glob; W='dem*'; glob.glob(W)\""
    reader = program_texts._Reader
    with patch.object(program_texts, "_Reader", wraps=reader) as cutting:
        assert program_glob_patterns(command) == ["dem*"]
    assert cutting.call_count == 1


def test_the_two_readers_of_a_request_share_the_texts_and_the_programs() -> None:
    command = "python3 -c \"import glob; W='dem*'; glob.glob(W)\""
    reader, read = program_texts._Reader, program_constants.ProgramConstants
    with (
        request_memo_scope(),
        patch.object(program_texts, "_Reader", wraps=reader) as cutting,
        patch.object(program_constants, "ProgramConstants", wraps=read) as reading,
    ):
        assert program_glob_patterns(command) == ["dem*"]
        assert len(program_constants.constant_uses(command).globs) == 1
    assert (cutting.call_count, reading.call_count) == (1, 1)


_WORDS = {
    "glob-without-a-text": ("glob('a')", 0),
    "run-without-a-text": ("run('a')", 0),
    "the-same-program": ("\"glob('a')\"", 1),
    "other-programs": ("\"glob('a{}')\"", 200),
    "other-texts-for-a-shell": ("\"system('a{}')\"", 200),
}


@pytest.mark.parametrize(("word", "programs"), _WORDS.values(), ids=_WORDS)
def test_a_word_is_parsed_if_it_holds_a_text_and_only_once(word: str, programs: int) -> None:
    """The shell takes the quotes of the first two. The command itself is parsed as well.

    Once is meant for equal words of one text, in one shell.
    """
    words = " ".join(word.replace("{}", str(at)) for at in range(200))
    read = program_constants.parsed
    with patch.object(program_constants, "parsed", wraps=read) as parsing:
        program_constants.constant_uses(f"python3 -c {words}")
    assert parsing.call_count == 1 + programs


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "piece",
    ["glob(", "glob( ", "Path('", "Path('a').", "Path('a').glob('", "Dir[", "'", '\\"', " "],
)
def test_a_long_text_is_read_in_linear_time(piece: str) -> None:
    started = time.monotonic()
    program_glob_patterns("python3 -c " + piece * (200_000 // len(piece)))
    assert time.monotonic() - started < scaled_cpu_seconds(2)
