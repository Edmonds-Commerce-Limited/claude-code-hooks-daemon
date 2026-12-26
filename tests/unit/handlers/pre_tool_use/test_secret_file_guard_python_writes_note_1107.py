"""Text a Python program writes into a note holds no file pattern (GitHub #1107).

``python3 -c '...'`` that writes Markdown was refused for a star alone between two spaces.
Bash hands the program on as written, and nothing runs a note. A program that can write to
another file, or that stands beside a command that could run the note, is judged as before.
Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

NOTE = [
    'open("n.md", "w").write("its ** bold")',
    'open("docs/n.md", "a").write("a * b")',
    'open("docs/c++/n+1.md", "a").write("a * b")',
    'open("/srv/docs/n.md", "w").write("a * b")',
    'p = "/srv/n.md"\nopen(p, "w").write("a ** b")',
    'with open("n.txt", "w") as f:\n    f.write("** a")\n    f.writelines(["a **"])',
    'from pathlib import Path\nPath("n.md").write_text("a * b")',
    'import pathlib\np = pathlib.Path("n.md")\np.write_text(p.read_text().replace("* x", "- x"))',
    'open("n.md", "w", encoding="utf-8").write("a * b")',
    'p = "n.md"\nt = open(p).read()\nopen(p, "w").write(t + "a ** b")',
    'from pathlib import Path\nname = "docs/n.md"\nPath(name).write_text("a * b")',
]

_SAID = 'import sys\nopen("n.md", "w").write("a * b")\nprint("a * b", file={})'
NOTE += [_SAID.format("sys.stderr"), _SAID.format("sys.stdout")]

OTHER = [
    _SAID.format('open("n.sh", "w")'),
    _SAID.format("sys.stderr.buffer"),
    _SAID.format("sys.modules"),
    'import sys\nopen("n.md", "w").write("a * b")\nf = sys.stderr\nprint("a * b", file=f)',
    'open("n.sh", "w").write("cat *")',
    'open("n", "w").write("cat *")',
    'open("CMakeLists.txt", "w").write("cat *")',
    'import sys\nopen(sys.argv[1], "w").write("cat *")',
    'name = "n.sh"\nopen(name, "w").write("cat *")',
    'p = "n.md"\np = "n.sh"\nopen(p, "w").write("cat *")',
    'p = "n.md"\np += ".sh"\nopen(p, "w").write("cat *")',
    'p = "n.md"\nfor p in ["n.sh"]:\n    open(p, "w").write("cat *")',
    'p = "n.md"\ndef f(p):\n    open(p, "w").write("cat *")\nf("n.sh")',
    'p = "n.md"\nif (p := "n.sh"):\n    open(p, "w").write("cat *")',
    'p = "n.md"\nmatch "n.sh":\n    case p:\n        open(p, "w").write("cat *")',
    'if 1:\n    p = "n.md"\nopen(p, "w").write("cat *")',
    'p = q = "n.md"\nopen(p + ".sh", "w").write("cat *")',
    'open("n.md", "w").write("x")\nopen("n.sh", "w").write("cat *")',
    'from pathlib import Path\nPath("n.sh").write_text("cat *")',
    'from pathlib import Path\n(Path("n.md").parent / "n.sh").write_text("cat *")',
    'from pathlib import Path as P\nP("n.sh").write_text("cat *")',
    'from pathlib import Path\nq = Path\nq("n.sh").write_text("cat *")',
    'from pathlib import Path\np = Path("n.md")\np.write_text("cat *")\np.replace("n.sh")',
    'from pathlib import Path\np = Path("n.md")\np.write_text("cat *")\np.rename("n.sh")',
    'from pathlib import Path\ntype(Path("n.md"))("n.sh").write_text("cat *")',
    'from pathlib import Path\nPath("n.md").__class__("n.sh").write_text("cat *")',
    'from pathlib import Path\nPath("d/n.md").relative_to("d").write_text("cat *")',
    'from pathlib import Path\nnext(Path("n.md").iterdir()).write_text("cat *")',
    'from pathlib import Path\np = Path("n.md")\np.write_text("cat *")\np.move("n.sh")',
    'import os\nopen("n.md", "w").write("a * b")',
    'open("n.md", "w").write("x")\nopen("n.md", "w", opener=print).write("cat *")',
]


@pytest.mark.parametrize("program", NOTE)
@pytest.mark.parametrize(
    "shape",
    [
        "python3 -c '{}'",
        "cd scripts && python3 -c '{}'",
        "python3 - <<'E'\n{}\nE\n",
        "python3 -c '{}' && wc -l n.md",
        "grep -n x n.md; python3 -c '{}'",
        "python3 - <<'E'\n{}\nE\nwc -l n.md\n",
        "python3 - <<'E'\n{}\nE\ngrep -n x n.md | cut -c1-90\n",
        "python3 -c '{}'; grep x n.md | head -3 | tr a-z A-Z",
        "python3 -c '{}' && cat n.md |& wc -l",
        "python3 -c '{}'; grep x docs/n.md 2>&1 | head",
        "wc -l n.md 2>&1; python3 -c '{}'",
        "set -e\npython3 -c '{}'",
        "set -euo pipefail; cd scripts && python3 - <<'E'\n{}\nE\ntail -90 n.md | head -40\n",
        "set -o pipefail -u && python3 -c '{}'",
        "head -3 n.md && python3 - <<'E'\n{}\nE\ngrep -n bold n.md && tail -2 n.md; stat n.md\n",
        "python3 -I - <<'E'\n{}\nE\n",
        "python3 -I -B -u - <<'E'\n{}\nE\n",
        "python3 -IBq -c '{}'",
        "python3 -I -O -P -b -c '{}'",
        "python3 - <<'E' && grep -n 'a\\|b' n.md | cut -c1-90\n{}\nE\n",
        "cd docs && python3 -E - <<'E'; wc -l n.md\n{}\nE\ntail -2 n.md\n",
        "# change the note; it's done\npython3 -c '{}'  # by hand\n",
        "/usr/bin/python3 - <<'E'\n{}\nE\n",
        "F=n.md\npython3 - <<'E' && grep -n x \"$F\"\n{}\nE\nwc -l ${{F}}\n",
        "d='docs'; python3 -c '{}' && tail -2 $d/n.md",
        "python3 - <<'E'\n{}\nE\ngrep -n 'a\\|-> b' n.md\n",
        "python3 -c '{}'; grep -n \"a > b\" n.md 2>/dev/null | head -3",
        "python3 - <<'E' && grep x n.md 2> /dev/null\n{}\nE\n",
        "python3 -c '{}' && cat n.md >/dev/null 2>&1",
    ],
)
def test_a_star_written_into_a_note_is_text(project: Path, program: str, shape: str) -> None:
    assert _bash(project, shape.format(program)) is Decision.ALLOW


@pytest.mark.parametrize("program", OTHER)
def test_a_star_that_may_be_run_later_stays_refused(project: Path, program: str) -> None:
    assert _bash(project, f"python3 -c '{program}'") is Decision.DENY


@pytest.mark.parametrize(
    "shape",
    [
        "python3 -c '{}' && bash n.md",
        "python3 -c '{}'; . ./n.md",
        "python3 -c '{}' | bash",
        "python3 -c '{}'\nsh n.md",
        "python3 -c '{}' && wc -l n.md && bash n.md",
        "python3 -c '{}' && cat n.md | bash",
        "python3 -c '{}' && cat n.md |& sh",
        "python3 -c '{}' && cat n.md 2>&1 | sh",
        "python3 -c '{}' && cat n.md 1>&1a.sh",
        "python3 -c '{}' && cat n.md 2>&1 > run.sh",
        "python3 -c '{}' && cat n.md | head | python3",
        "python3 -c '{}' && cat n.md | xargs echo",
        "python3 -c '{}' && cat n.md | tee n.sh",
        "python3 -c '{}' && cat n.md | sort",
        "python3 -c '{}' && cat n.md | some-tool",
        "python3 -c '{}' && grep x n.md | cut -c1-9 > run.sh",
        "python3 -c '{}' && grep x n.md | cut -c1-9 >| run.sh",
        "python3 -c '{}' && cat n.md | head & bash n.md",
        "set -- n.md; python3 -c '{}'; . n.md",
        "set -euo pipefail; python3 -c '{}'; bash n.md",
        "python3 -c '{}' && git -c core.pager=./n.md log",
        "python3 -c '{}' && git diff n.md | head -40",
        "python3 -c '{}'; ls $(bash n.md)",
        "python3 -c '{}'; cat n.md > n.sh; ./n.sh",
        "python3 -c '{}'; cat n.md > n.sh",
        "python3 -c '{}' & bash n.md",
        "python3 - <<'E'\n{}\nE\nbash n.md\n",
        "python3 - <<'E'\n{}\nE\nwc -l n.md\n. ./n.md\n",
        "bash -c \"$(python3 -c '{}')\"",
        "python3 - <<'E' && bash n.md\n{}\nE\n",
        "python3 - <<'E' > run.sh\n{}\nE\n",
        "python3 - <<'E' | sh\n{}\nE\n",
        "python3 - <<'E' 2>&1 | sh\n{}\nE\n",
        "python3 - <<'E' & bash n.md\n{}\nE\n",
        "python3 - <<'E' && \\\nbash n.md\n{}\nE\n",
        "python3 - <<'E' && wc -l n.md\n{}\nE\nbash n.md\n",
        "python3 -i - <<'E'\n{}\nE\n",
        "python3 -IO -m n -c '{}'",
        "python3 -X importtime - <<'E'\n{}\nE\n",
        "/usr/bin/python3 -c '{}' && bash n.md",
        "./python3 - <<'E'\n{}\nE\n",
        "echo '\n#' ; bash n.md ; echo '\n'\npython3 -c '{}'",
        "python3 -c '{}' # done\nbash n.md",
        "F=n.md\npython3 -c '{}'\nbash $F",
        "s=bash\npython3 -c '{}'\n$s n.md",
        "s=ls\ns=bash\npython3 -c '{}'\n$s n.md",
        "s=ls bash n.md; python3 -c '{}'",
        "echo 's=ls\n'\npython3 -c '{}'\n$s n.md",
        "GIT_PAGER=./n.md; python3 -c '{}'; git log",
        "PATH=.; python3 -c '{}'; ls",
        "python3 -c '{}'; ${{s:-bash}} n.md",
        "python3 -c '{}' && cat n.md > /dev/null.sh",
        "python3 -c '{}' && cat n.md 2>/dev/null > run.sh",
        "python3 -c '{}' && cat n.md 2>/dev/null | sh",
        "python3 -c '{}' && grep '>' n.md > run.sh",
    ],
)
def test_beside_a_command_that_may_run_the_note_it_stays_refused(project: Path, shape: str) -> None:
    program = 'open("n.md", "w").write("cat *")'
    assert _bash(project, shape.format(program)) is Decision.DENY


_WORDS = ["at", "script", "watch", "bash", "eval", "xargs", "su", "flock"]


@pytest.mark.parametrize("word", _WORDS)
@pytest.mark.parametrize("shape", ["python3 -c '{}'", "python3 - <<'E' && wc -l n.md\n{}\nE\n"])
def test_a_command_named_in_the_text_runs_nothing(project: Path, shape: str, word: str) -> None:
    text = f"**`b`** the {word} text, **(b)**"
    note = f'open("n.md", "w").write("{text}")'
    assert _bash(project, shape.format(note)) is Decision.ALLOW
    assert _bash(project, shape.format(f'print("{text}")')) is Decision.ALLOW
    script = f'open("n.sh", "w").write("{text}")'
    assert _bash(project, shape.format(script)) is Decision.DENY


@pytest.mark.parametrize(
    "shape",
    [
        "python3 -c '{}' | sh",
        "python3 -c '{}' | xargs -0 bash -c",
        "eval \"$(python3 -c '{}')\"",
        "x=$(python3 -c '{}'); bash -c \"$x\"",
        "python3 -c '{}' > n.sh; at -f n.sh now",
        "bash -c 'cat *'; python3 -c '{}'",
        "python3 - <<'E' | sh\n{}\nE\n",
        "x=$(python3 - <<'E'\n{}\nE\n); eval \"$x\"",
        'x=$(python3 - <<"E"\n{}\nE\n)\nbash -c "$x"',
        "eval \"$(python3 - <<'E'\n{}\nE\n)\"",
        "bash -c \"$(python3 - <<'E'\nprint('cat *')\nE\n)\" # {}",
        "x=$(python3 - <<'E'\nprint('cat *') # it's\nE\n); eval \"$x\" # {}",
    ],
)
def test_a_command_beside_the_text_may_run_it(project: Path, shape: str) -> None:
    assert _bash(project, shape.format('print("cat * # at bash")')) is Decision.DENY


def test_an_edit_of_a_note_by_helpers_is_text(project: Path) -> None:
    """Two helpers change one text, and the opening line goes on with a look at the note."""
    command = r"""python3 -I - <<'EOF' && grep -n 'one\|two' /srv/docs/n.md | cut -c1-90
from pathlib import Path

path = Path("/srv/docs/n.md")
text = path.read_text(encoding="utf-8")


def swap(old, new):
    global text
    if text.count(old) != 1:
        raise SystemExit(f"{old!r} is there {text.count(old)} times")
    text = text.replace(old, new)


def add(after, line):
    global text
    swap(after, after + "\n" + line)


swap("* one", "* **one** `a | b` <c>")
add("## Two", "* two [x](y.md)")
path.write_text(text, encoding="utf-8")
EOF
"""
    assert _bash(project, command) is Decision.ALLOW
