"""A regular expression that Python's ``re`` gets is no file name (GitHub #1195)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
    _bash,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import python_text_globs


def _script(body: str, opener: str = "python3 -") -> str:
    return f"{opener} <<'PY'\nimport re\n{body}\nPY"


#: ``NAME`` stands for the protected file in the root of the project.
_MATCH = 'print(bool(re.fullmatch(r"^NAME_[a-z0-9_]+$", "x")))'

A_REGEX = {
    "anchored": _script(_MATCH),
    "no-anchor": _script('print(re.search(r"NAME_[a-z]+", "x"))'),
    "group": _script('print(re.search(r"NAME(_a|_b)", "x"))'),
    "no-operator": _script('print(re.match("NAME", "x"))'),
    "dash-c": f"python3 -c 'import re; {_MATCH}'",
    "compiled": _script('form = re.compile(r"NAME_[a-z]+")\nprint(form.match("x"))'),
    "alias": "python3 - <<'PY'\nimport re as r\nprint(r.match('NAME_[a-z]+', 'x'))\nPY",
    "over-lines": _script('print(re.match(\n    r"NAME_"\n    r"[a-z]+", "x"))'),
    "behind-other-letters": _script('print("\u00e4\u00f6", re.match(r"NAME_[a-z]+", "x"))'),
    "lines-of-a-plain-file": _script(
        'for line in open("notes.md"):\n    print(bool(re.match(r"NAME_[a-z]+", line)))'
    ),
    "named-once": _script(
        'name = "notes.md"\ntext = open(name).read()\nprint(re.findall(r"NAME_[a-z]+", text))'
    ),
    "path": _script(
        "from pathlib import Path\n"
        'print(re.findall(r"NAME_[a-z]+", Path("notes.md").read_text()))'
    ),
    "written-to-a-program": _script(_MATCH, "cat > form.py"),
    "written-the-other-way-round": f"cat <<'PY' > form.py\nimport re\n{_MATCH}\nPY",
}

A_REGEX |= {
    "written-and-run": A_REGEX["written-to-a-program"] + "\npython3 form.py 2>&1",
    "two-written": A_REGEX["written-to-a-program"] + "\n" + _script(_MATCH, "cat > b.py"),
}

_RUN = A_REGEX["written-to-a-program"] + "\npython3 form.py"

A_REGEX |= {
    f"written-and-run-beside-{name}": f"{_RUN}{beside}"
    for name, beside in {
        "lines-by-number": "; awk 'NR>=1 && NR<=20' run.sh",
        "lines-in-front": " && awk 'NR<5 || NR>9' run.sh",
        "lines-printed": "\nawk 'NR>=1 {print}' run.sh",
        "lines-behind-a-text": "; echo \"a b\"; awk 'NR>=1' run.sh",
        "lines-behind-a-value": "; echo \"${d}/a.txt\"; awk 'NR>=1' run.sh",
    }.items()
}

#: Neither holds a sign that hands on what a command prints, so the program counts beside them.
A_REGEX |= {
    "known-limit-an-awk-program-in-a-file": f"{_RUN}; awk -f x run.sh",
    "known-limit-lines-shown-with-sed": f"{_RUN}; sed -n 1,20p run.sh",
}

_PICK = _script(
    'import sys\nfor f in sys.stdin:\n    if re.match("NAME", f): print(f.strip())',
    "cat > pick.py",
)

A_FILE = {
    "written-and-chosen-from": f'{_PICK}\ncat "$(ls | python3 pick.py)"',
    "written-and-chosen-in-backticks": f"{_PICK}\ncat `python3 pick.py`",
    "written-and-piped": f"{_PICK}\npython3 pick.py | xargs cat",
    "written-and-listed": f"{_PICK}\npython3 pick.py > l\nxargs cat < l",
    "written-and-substituted": f"{_PICK}\ncat <(python3 pick.py)",
    "written-and-piped-by-number": f"{_PICK}\npython3 pick.py | xargs awk 'NR>=1'",
    "written-and-read-by-awk": (
        f"{_PICK}\nawk 'BEGIN {{ \"python3 pick.py\" | getline f; while (getline < f) print }}'"
    ),
    "written-and-put-in-by-number": f"{_PICK}\nawk 'NR>=1' run.sh; cat $(python3 pick.py)",
    "written-and-double-quoted": f'{_PICK}\npython3 pick.py; awk "NR>=1" run.sh',
    "written-and-listed-by-awk": f"{_PICK}\npython3 pick.py; awk 'NR>=1' x > l; xargs cat < l",
    "written-and-listed-outside-quotes": (
        f"{_PICK}\npython3 pick.py '; awk 'NR>1' '; xargs -a 1 cat"
    ),
    "written-and-listed-behind-a-comment": (
        f"{_PICK}\n# don't\npython3 pick.py '; awk 'NR>1' '; xargs -a 1 cat"
    ),
    # Pinned: refused already by an earlier step.
    "written-and-listed-behind-a-comment-without-a-blank": (
        f"{_PICK}\npython3 pick.py;# don't\npython3 pick.py '; awk 'NR>1' '; xargs -a 1 cat"
    ),
    "written-and-listed-behind-a-value-with-a-default": (
        f"{_PICK}\npython3 pick.py \"${{x:-\"a'b\"}}\" '; awk 'NR>1' '; xargs -a 1 cat"
    ),
    "written-and-listed-by-a-longer-program": f"{_PICK}\npython3 pick.py; awk 'NR>=1'$X run.sh",
    "written-and-run-beside-an-awk-that-starts-a-program": (
        f"{_RUN}; awk 'NR>=1 {{system(\"true\")}}' run.sh"
    ),
    "written-and-run-beside-an-awk-that-reads-a-list": (
        f"{_RUN}; awk 'NR>=1 {{getline < \"l\"}}' run.sh"
    ),
    "written-and-run-beside-lines-of-the-file": f"{_RUN}; awk 'NR>=1' NAME",
    "written-and-run-again": f"{_PICK}\neval python3 pick.py awk 'NR>1'; xargs -a 1 cat",
    "opened": _script('print(open("NAME").read())'),
    "opened-beside-a-regex": _script(f'{_MATCH}\nprint(open("NAME").read())'),
    "subject": _script('print(re.match("a", open("NAME").read()))'),
    "second-argument": _script('print(re.sub("a", "NAME", "a"))'),
    "escaped": _script('print(open(re.escape("NAME")).read())'),
    "pattern-read-back": _script('print(open(re.compile("NAME").pattern).read())'),
    "chosen-from-a-folder": _script(
        "from pathlib import Path\n"
        'for p in Path(".").iterdir():\n'
        '    if re.match("NAME", p.name):\n        print(p.read_text())'
    ),
    "chosen-with-os": _script(
        "import os\n"
        'for f in os.listdir("."):\n    if re.match("NAME", f):\n        print(open(f).read())'
    ),
    "chosen-from-input": (
        "ls | python3 -c 'import re, sys\nfor f in sys.stdin:\n"
        '    if re.match("NAME", f): print(open(f.strip()).read())\''
    ),
    "chosen-and-passed-on": (
        "ls | python3 -c 'import re, sys\nfor f in sys.stdin:\n"
        '    if re.match("NAME", f): print(f)\' | xargs cat'
    ),
    "chosen-into-a-file": (
        "ls > l; python3 - <<'PY' > m\nimport re\nfor f in open(\"l\"):\n"
        '    if re.match("NAME", f): print(f)\nPY\nxargs cat < m'
    ),
    "chosen-in-a-substitution": (
        'ls > l; cat $(python3 -c \'import re\nfor f in open("l"):\n'
        '    if re.match("NAME", f): print(f)\')'
    ),
    "named-twice": _script(
        'name = "notes.md"\nname = input()\n'
        'if re.match("NAME", name):\n    print(open(name).read())'
    ),
    "path-handed-on": _script(
        "from pathlib import Path\nmake = Path\nname = input()\n"
        'if re.match("NAME", name):\n    print(make(name).read_text())'
    ),
    "not-the-module": _script('re = open\nprint(re("NAME").read())'),
    "a-shell-word": _script(_MATCH) + "\ncat NAME*",
}

#: A redirect that is no part of an ``awk`` program writes a list, and another program reads it.
A_FILE |= {
    f"written-and-{place}-for-{reader.split()[0]}": f"{_PICK}\n{line}; {reader}"
    for place, line in {
        "listed-by-eval": "eval python3 pick.py '> 1'",
        "listed-outside-quotes": "python3 pick.py '; awk 'NR>1' '",
    }.items()
    for reader in ("sort --files0-from=1", "tar -cf a.tar -T 1", "bash 1")
}


def _named(command: str) -> str:
    return command.replace("NAME", "y" + _SUFFIX)


@pytest.mark.parametrize("command", A_REGEX.values(), ids=A_REGEX.keys())
def test_a_regular_expression_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, _named(command)) == Decision.ALLOW


@pytest.mark.parametrize("command", A_FILE.values(), ids=A_FILE.keys())
def test_what_may_name_the_file_is_refused(project: Path, command: str) -> None:
    assert _bash(project, _named(command)) == Decision.DENY


@pytest.mark.parametrize(
    "name",
    [
        "written-and-listed-behind-a-comment",
        "written-and-listed-behind-a-comment-without-a-blank",
        "written-and-listed-behind-a-value-with-a-default",
        "written-and-listed-outside-quotes",
        "written-and-run-again",
    ],
)
def test_a_program_beside_what_may_hand_on_its_output_is_kept(name: str) -> None:
    """Asked here directly: another step of the guard refuses most of these commands too."""
    assert python_text_globs.without_regular_expressions(A_FILE[name]) == A_FILE[name]


@pytest.mark.parametrize("command", [A_REGEX["over-lines"], A_REGEX["behind-other-letters"]])
def test_the_command_keeps_its_length_and_lines(command: str) -> None:
    blanked = python_text_globs.without_regular_expressions(command)

    assert "NAME" not in blanked
    assert len(blanked) == len(command)
    assert blanked.count("\n") == command.count("\n")
    assert blanked.endswith(', "x"))\nPY')
