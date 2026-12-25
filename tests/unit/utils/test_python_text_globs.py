"""Which glob characters of a Python program in a command can never expand (GitHub #842)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.python_text_globs import groups_are_code, literal_glob_offsets

_FIXTURES = Path(__file__).parents[2] / "fixtures" / "python_text_globs"
#: One program a line, each of which may expand, run or write the text it holds.
_ACTIVE = (_FIXTURES / "globs_runs_or_writes.txt").read_text().splitlines()


def _left(command: str) -> str:
    """The glob characters of ``command`` that may still expand, in order."""
    literal = set(literal_glob_offsets(command))
    return "".join(char for at, char in enumerate(command) if char in "*?[" and at not in literal)


@pytest.mark.parametrize(
    "program",
    [
        'c.sendall(b"* OK ready\\r\\n")',
        'import re\nprint(re.search(r"^x = .*\\\\n", t))',
        "import json, sys\nprint(json.load(sys.stdin)[0], '*')",
        "print(open('a.txt').read()[2:], '* done')",
        "print(open('a.txt', 'r').read()[2:], '* done')",
        "x = 2 * 3 ** 2  # is this it?",
        "from pathlib import Path\nprint(Path('a').read_text()[1:], '*')",
    ],
)
def test_a_program_that_only_computes_and_prints_has_no_glob(program: str) -> None:
    assert _left(f"python3 - <<'E'\n{program}\nE\n") == ""


@pytest.mark.parametrize("program", _ACTIVE)
def test_the_text_of_a_program_that_globs_runs_or_writes_is_kept(program: str) -> None:
    assert "*" in _left(f"python3 - <<'E'\n{program}\nE\n")


@pytest.mark.parametrize(
    ("program", "code"),
    [
        ("print(100*(d[1]))", True),
        ("f(*(a, b)); x = 2+(1)", True),
        ("print(f'{100*(d[1]):.1f} %')", True),
        ("print('*(a|b)')", False),
        ("print(b'*(a|b)')", False),
        ("print(f'*(a|{b})')", False),
        ("print(1)  # *(a|b)", False),
        ("cat -n *(a|b).txt x", False),
        ("print(*(a|b)", False),
        ("ls d*", False),
        ("import json\nprint('all ok?', 100*(d[1]))", True),
        ("import glob\nprint(glob.glob('d*'), 100*(d[1]))", False),
        ("open('a.sh', 'w').write('cat d*' + 2*(b))", False),
    ],
)
def test_a_group_opener_is_code_only_outside_every_text(program: str, code: bool) -> None:
    assert groups_are_code(program) is code


def test_the_code_of_a_program_that_writes_has_no_glob() -> None:
    command = "python3 - <<'E'\ns = s[:a] + '* a' + s[b:] * 2\nopen('x', 'w').write(s)\nE\n"

    assert _left(command) == "*"


@pytest.mark.parametrize(
    "command",
    [
        "python3 -c 'print(\"* a\")'",
        "cd sub && python3 - <<'E'\nprint('* a')\nE\n",
    ],
)
def test_the_program_is_found(command: str) -> None:
    assert _left(command) == ""


@pytest.mark.parametrize(
    "command",
    [
        "python3 -c 'print(\"* a\")' | sh",
        "python3 - <<E\nprint('$(cat *)')\nE\n",
        "python3 -c \"print('$(cat *)')\"",
        "python3 -c 'print(\"* a\"' ",
        "cat <<'E'\nprint('* a')\nE\n",
        "xargs python3 -c 'print(\"* a\")'",
        "python3 -c 'print(\"* a\")' > x.sh; ./x.sh",
        "cat *",
    ],
)
def test_text_a_shell_may_read_is_kept(command: str) -> None:
    assert "*" in _left(command)


def test_a_glob_beside_the_program_is_kept() -> None:
    assert _left("cat *; python3 -c 'print(\"* a\")'") == "*"


def test_text_printed_to_a_file_is_kept() -> None:
    assert _left("python3 -c 'print(\"cat * a\")' > x.sh") == "*"
