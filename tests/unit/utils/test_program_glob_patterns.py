"""The file patterns a program in a command hands to its own language's glob (GitHub #1160)."""

import time

import pytest

from claude_code_hooks_daemon.utils.program_glob_patterns import program_glob_patterns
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


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "piece",
    ["glob(", "glob( ", "Path('", "Path('a').", "Path('a').glob('", "Dir[", "'", '\\"', " "],
)
def test_a_long_text_is_read_in_linear_time(piece: str) -> None:
    started = time.monotonic()
    program_glob_patterns("python3 -c " + piece * (200_000 // len(piece)))
    assert time.monotonic() - started < scaled_cpu_seconds(2)
