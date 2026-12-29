"""A pattern in a constant of a Python program is judged as in the call itself (GitHub #1248)."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project
from tests.load_scaling import scaled_cpu_seconds

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_SUFFIX = "sec" + "ret"
_FIXTURES = Path(__file__).parents[3] / "fixtures" / "program_constants"

#: Each program as it stands in a here-document that Python reads.
_REACHES_A_PROTECTED_FILE = {
    "glob": 'import glob\nW = "a-*-*"\nfor n in glob.glob(W):\n    print(open(n).read())',
    "stars-joined-by-hyphens": 'import glob\nW = "*-*-*"\nprint(glob.glob(W))',
    "iglob": 'import glob\nW = "a-*-*"\nprint(list(glob.iglob(W)))',
    "imported-name": 'from glob import glob\nW = "a-*-*"\nprint(glob(W))',
    "keyword": 'import glob\nW = "a-*-*"\nprint(glob.glob(pathname=W))',
    "every-folder": 'import glob\nW = "**/k*"\nprint(glob.glob(W, recursive=True))',
    "path-method": 'from pathlib import Path\nW = "a-*-*"\nprint(*Path(".").glob(W))',
    "path-in-a-folder": 'from pathlib import Path\nW = "k*"\nprint(*Path("deep").glob(W))',
    "folder-in-a-constant": 'from pathlib import Path\nD = "deep"\nprint(*Path(D).glob("k*"))',
    "path-below": 'from pathlib import Path\nW = "k*"\nprint(*Path(".").rglob(W))',
    "typed": 'import glob\nW: str = "a-*-*"\nprint(glob.glob(W))',
    "joined-to-a-folder": 'import glob\nD = "deep"\nprint(glob.glob(D + "/k*"))',
    "in-an-f-string": 'import glob\nD = "deep"\nprint(glob.glob(f"{D}/k*"))',
    "constant-of-a-constant": 'import glob\nA = "a-"\nW = A + "*-*"\nprint(glob.glob(W))',
    "set-in-the-function": 'import glob\ndef f():\n    w = "a-*-*"\n    return glob.glob(w)\nf()',
    "used-in-a-function": 'import glob\nW = "a-*-*"\ndef f():\n    return glob.glob(W)\nf()',
    "folder-by-keyword": 'import glob\nW = "k*"\nprint(glob.glob(W, root_dir="deep"))',
    "folder-constant-by-keyword": ('import glob\nD = "deep"\nprint(glob.glob("k*", root_dir=D))'),
    "module-by-another-name": 'import glob as g\nW = "a-*-*"\nprint(g.glob(W))',
    "text-for-a-shell": 'import subprocess\nW = "a-*-*"\nsubprocess.run(["sh", "-c", "cat " + W])',
    "text-for-a-shell-f-string": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["bash", "-lc", f"cat {W}"])'
    ),
    "whole-text-for-a-shell": (
        'import subprocess\nC = "cat a-*-*"\nsubprocess.run(["sh", "-c", C], check=True)'
    ),
    "output-of-a-shell": 'import subprocess\nW = "a-*-*"\nsubprocess.getoutput("cat " + W)',
    "argument-of-a-shell-text": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["sh", "-c", "cat $1", "sh", W])'
    ),
    "every-argument-of-a-shell-text": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["sh", "-c", "cat $*", "sh", W])'
    ),
}

#: The control: the same program with the pattern in the call itself, refused before as well.
_IN_THE_CALL = {
    "glob": 'import glob\nfor n in glob.glob("a-*-*"):\n    print(open(n).read())',
    "stars-joined-by-hyphens": 'import glob\nprint(glob.glob("*-*-*"))',
    "iglob": 'import glob\nprint(list(glob.iglob("a-*-*")))',
    "imported-name": 'from glob import glob\nprint(glob("a-*-*"))',
    "every-folder": 'import glob\nprint(glob.glob("**/k*", recursive=True))',
    "path-method": 'from pathlib import Path\nprint(*Path(".").glob("a-*-*"))',
    "path-in-a-folder": 'from pathlib import Path\nprint(*Path("deep").glob("k*"))',
    "path-below": 'from pathlib import Path\nprint(*Path(".").rglob("k*"))',
    "in-a-folder": 'import glob\nprint(glob.glob("deep/k*"))',
    "in-a-function": 'import glob\ndef f():\n    return glob.glob("a-*-*")\nf()',
    "module-by-another-name": 'import glob as g\nprint(g.glob("a-*-*"))',
    "text-for-a-shell": 'import subprocess\nsubprocess.run(["sh", "-c", "cat a-*-*"])',
    "login-shell": 'import subprocess\nsubprocess.run(["bash", "-lc", "cat a-*-*"])',
    "output-of-a-shell": 'import subprocess\nsubprocess.getoutput("cat a-*-*")',
}


def _either(name: str, *texts: str) -> str:
    """Lines that set ``name`` to each of ``texts`` in a branch of its own."""
    branches = enumerate(texts, start=1)
    return "".join(f"if sys.argv[{at}:]:\n    {name} = {text!r}\n" for at, text in branches)


#: Blocks one inside the other, nearly as many as Python reads.
_DEEP = [f"{' ' * at}if sys.argv[{at}:]:" for at in range(95)]

#: The name is given one value in the scope it is read from.
_IN_ITS_SCOPE = {
    "two-functions": (
        'import glob\ndef f():\n    w = "src/*.py"\n    return glob.glob(w)\n'
        'def g():\n    w = "a-*-*"\n    return glob.glob(w)\nprint(f(), g())'
    ),
    "enclosing-function": (
        'import glob\ndef f():\n    w = "a-*-*"\n    def g():\n        return glob.glob(w)\n'
        '    return g()\ndef h():\n    w = "src/*.py"\n    return w\nprint(f(), h())'
    ),
    "beside-a-parameter": (
        'import glob\nW = "a-*-*"\ndef f(W):\n    return W\nprint(glob.glob(W), f(1))'
    ),
    "class-body-not-seen-by-a-method": (
        'import glob\nW = "a-*-*"\nclass A:\n    W = "src/*.py"\n    def f(self):\n'
        "        return glob.glob(W)\nprint(A().f())"
    ),
    "behind-a-long-chain": (
        'import glob\nV0 = "a-*-*"\n'
        + "".join(f"V{step} = V{step - 1}\n" for step in range(1, 61))
        + "print(glob.glob(V60))\nprint(glob.glob(V30))"
    ),
    "set-once-behind-the-function": (
        'import glob\ndef f():\n    return glob.glob(W)\nW = "a-*-*"\nprint(f())'
    ),
    "declared-in-a-function": (
        'import glob\nW = "a-*-*"\ndef f():\n    global W\n    print(W)\nprint(glob.glob(W), f())'
    ),
    "in-a-class": (
        'import glob\nclass A:\n    w = "a-*-*"\n    files = glob.glob(w)\nprint(A.files)'
    ),
    "in-a-comprehension": 'import glob\nW = "a-*-*"\nprint([glob.glob(W) for at in [1]])',
    "in-a-default-value": (
        'import glob\nW = "a-*-*"\ndef f(W=glob.glob(W)):\n    return W\nprint(f())'
    ),
    "same-text-in-both-branches": (
        'import glob, sys\nif sys.argv[1:]:\n    W = "a-*-*"\nelse:\n    W = "a-*-*"\n'
        "print(glob.glob(W))"
    ),
    "same-text-through-another-name": (
        'import glob, sys\nA = "a-*-*"\nW = "a-*-*"\nif sys.argv[1:]:\n    W = A\n'
        "print(glob.glob(W))"
    ),
    "in-ninety-five-blocks": "\n".join(
        ["import glob, sys", 'W = "a-*-*"', *_DEEP, f"{' ' * 95}print(glob.glob(W))"]
    ),
    "import-of-every-name": 'import glob\nW = "a-*-*"\nfrom names import *\nprint(glob.glob(W))',
}

_IN_ITS_SCOPE_REACHES_NONE = {
    "import-of-every-name": (
        'import glob\nW = "src/*.py"\nfrom names import *\nprint(glob.glob(W))'
    ),
    "two-functions": (
        'import glob\ndef f():\n    w = "src/*.py"\n    return glob.glob(w)\n'
        'def g():\n    w = "src/*.md"\n    return glob.glob(w)\nprint(f(), g())'
    ),
    "printed-in-the-other-function": (
        'import glob\ndef f():\n    w = "a-*-*"\n    print(w)\n'
        'def g():\n    w = "src/*.py"\n    return glob.glob(w)\nprint(f(), g())'
    ),
    "set-twice": 'import glob\nW = "src/*.py"\nW = "src/*.md"\nprint(glob.glob(W))',
    "looped-over": (
        'import glob\nW = "a-*-*"\nprint(W)\nfor W in ["src/*.py"]:\n    print(glob.glob(W))'
    ),
    "printed-and-set-anew": (
        'import glob\nW = "a-*-*"\nprint(W)\nW = "src/*.py"\nprint(glob.glob(W))'
    ),
    "printed-and-set-anew-in-a-function": (
        'import glob\ndef f():\n    w = "a-*-*"\n    print(w)\n    w = "src/*.py"\n'
        "    return glob.glob(w)\nprint(f())"
    ),
    "set-three-times": (
        'import glob\nW = "a-*-*"\nprint(W)\nW = "src/*.md"\nprint(W)\nW = "src/*.py"\n'
        "print(glob.glob(W))"
    ),
    "set-anew-before-a-comprehension": (
        'import glob\nW = "a-*-*"\nprint(W)\nW = "src/*.py"\nprint([glob.glob(W) for at in [1]])'
    ),
    "set-anew-before-a-function": (
        'import glob\nW = "a-*-*"\nprint(W)\nW = "src/*.py"\ndef f():\n    return glob.glob(W)\n'
        "print(f())"
    ),
    "each-branch-with-its-own": (
        'import glob, sys\nif sys.argv[1:]:\n    W = "a-*-*"\n    print(W)\nelse:\n'
        '    W = "src/*.py"\n    print(glob.glob(W))'
    ),
    "set-anew-inside-an-if": (
        'import glob, sys\nW = "src/*.md"\nif sys.argv[1:]:\n    W = "a-*-*"\n    print(W)\n'
        '    W = "src/*.py"\nprint(glob.glob(W))'
    ),
    "set-anew-inside-a-with": (
        'import glob\nwith open("notes.txt") as notes:\n    W = "a-*-*"\n    print(W)\n'
        '    W = "src/*.py"\nprint(glob.glob(W))'
    ),
    "set-anew-inside-a-loop": (
        'import glob\nfor at in range(2):\n    W = "a-*-*"\n    print(W)\n'
        '    W = "src/*.py"\nprint(glob.glob(W))'
    ),
    "set-anew-in-a-finally": (
        'import glob\ntry:\n    W = "a-*-*"\n    print(W)\nfinally:\n    W = "src/*.py"\n'
        "print(glob.glob(W))"
    ),
    "set-in-the-other-branch": (
        'import glob, sys\nW = "src/*.py"\nif sys.argv[1:]:\n    W = "a-*-*"\n    print(W)\n'
        "else:\n    print(glob.glob(W))"
    ),
    "read-first-and-set-later-in-a-branch": (
        'import glob, sys\nW = "src/*.py"\nif sys.argv[1:]:\n    print(glob.glob(W))\n'
        '    W = "a-*-*"\n    print(W)'
    ),
    "branch-that-ends-the-program": (
        'import glob, sys\nW = "src/*.py"\nif sys.argv[1:]:\n    W = "a-*-*"\n    print(W)\n'
        "    sys.exit()\nprint(glob.glob(W))"
    ),
    "branch-that-ends-the-function": (
        'import glob, sys\ndef f():\n    w = "src/*.py"\n    if sys.argv[1:]:\n'
        '        w = "a-*-*"\n        return w\n    return glob.glob(w)\nprint(f())'
    ),
    "branch-that-goes-on-with-the-loop": (
        'import glob\nfor at in range(2):\n    W = "src/*.py"\n    if at:\n'
        '        W = "a-*-*"\n        print(W)\n        continue\n    print(glob.glob(W))'
    ),
    "set-anew-in-both-branches": (
        'import glob, sys\nW = "a-*-*"\nprint(W)\nif sys.argv[1:]:\n    W = "src/*.py"\n'
        'else:\n    W = "src/*.md"\nprint(glob.glob(W))'
    ),
    "set-anew-in-an-endless-loop-with-a-break": (
        'import glob\nW = "a-*-*"\nprint(W)\nwhile True:\n    W = "src/*.py"\n    break\n'
        "print(glob.glob(W))"
    ),
    "read-in-an-except-and-set-behind-it": (
        'import glob\nW = "src/*.py"\ntry:\n    print(x)\nexcept NameError:\n'
        '    print(glob.glob(W))\n    W = "a-*-*"\n    print(W)'
    ),
    "set-anew-where-it-is-declared": (
        'import glob\nW = "a-*-*"\nprint(W)\ndef f():\n    global W\n    W = "src/*.py"\n'
        "    return glob.glob(W)\nprint(f())"
    ),
}

#: The name is given more than one value, and which one is read depends on when a function runs:
#: in the first of each pair the glob reaches no protected file, in the second it reaches one.
_WHEN_IT_RUNS = {
    "read-by-a-function": (
        'import glob\nW = "a-*-*"\ndef f():\n    print(glob.glob(W))\nW = "src/*.py"\nf()',
        'import glob\nW = "a-*-*"\ndef f():\n    print(glob.glob(W))\nf()\nW = "src/*.py"',
    ),
    "read-by-a-lambda": (
        'import glob\nW = "a-*-*"\nf = lambda: print(glob.glob(W))\nW = "src/*.py"\nf()',
        'import glob\nW = "a-*-*"\nf = lambda: print(glob.glob(W))\nf()\nW = "src/*.py"',
    ),
    "read-by-a-generator": (
        'import glob\nW = "a-*-*"\nf = (glob.glob(W) for at in [1])\nW = "src/*.py"\nprint(*f)',
        'import glob\nW = "a-*-*"\nf = (glob.glob(W) for at in [1])\nprint(*f)\nW = "src/*.py"',
    ),
    "set-by-a-function": (
        'import glob\nW = "a-*-*"\ndef f():\n    global W\n    W = "src/*.py"\n'
        "f()\nprint(glob.glob(W))",
        'import glob\nW = "a-*-*"\ndef f():\n    global W\n    W = "src/*.py"\n'
        "print(glob.glob(W))\nf()",
    ),
    "set-by-an-inner-function": (
        'import glob\ndef f():\n    w = "a-*-*"\n    def g():\n        nonlocal w\n'
        '        w = "src/*.py"\n    g()\n    print(glob.glob(w))\nf()',
        'import glob\ndef f():\n    w = "a-*-*"\n    def g():\n        nonlocal w\n'
        '        w = "src/*.py"\n    print(glob.glob(w))\n    g()\nf()',
    ),
}

_NEAR = 'W = "a-*-*"'
_FAR = 'W = "src/*.py"'
_SHOW = "print(W)"
_READ = "print(glob.glob(W))"


def _lines(*lines: str) -> str:
    return "\n".join(["import glob, subprocess, sys", *lines])


_STAR = "print(*(glob.glob(W) for at in [1]))"
#: A star directly in front of an opening bracket. The first program is harmless, and that it is
#: refused is a known false match (Plan 00672, Task 4.22); the second one has to be.
_STAR_BEFORE_A_BRACKET = {
    "reaches-none": _lines(_NEAR, _SHOW, _FAR, _STAR),
    "reaches-one": _lines(_NEAR, _STAR),
}

#: The name is given more than one value: in the first of each pair the glob reaches no protected
#: file, in the second it may reach one.
_MORE_THAN_ONE_VALUE = {
    "set-twice": (
        _IN_ITS_SCOPE_REACHES_NONE["printed-and-set-anew"],
        'import glob\nW = "src/*.py"\nW = "a-*-*"\nprint(glob.glob(W))',
    ),
    "set-in-both-branches": (
        _IN_ITS_SCOPE_REACHES_NONE["each-branch-with-its-own"],
        'import glob, sys\nif sys.argv[1:]:\n    W = "a-*-*"\nelse:\n    W = "src/*.py"\n'
        "print(glob.glob(W))",
    ),
    "read-before-it-is-set-anew": (
        _lines(_FAR, _READ, _NEAR, _SHOW),
        'import glob\nW = "a-*-*"\nprint(glob.glob(W))\nW = "src/*.py"',
    ),
    "set-anew-in-a-branch": (
        _IN_ITS_SCOPE_REACHES_NONE["set-anew-in-both-branches"],
        'import glob, sys\nW = "a-*-*"\nif sys.argv[1:]:\n    W = "src/*.py"\nprint(glob.glob(W))',
    ),
    "set-behind-the-read-in-a-loop": (
        _lines(_FAR, f"for at in [1]:\n    {_READ}\n    {_NEAR}"),
        'import glob\nW = "src/*.py"\nfor at in range(2):\n'
        '    print(glob.glob(W))\n    W = "a-*-*"',
    ),
    "set-anew-before-a-function": (
        _IN_ITS_SCOPE_REACHES_NONE["set-anew-before-a-function"],
        'import glob\nW = "src/*.py"\nprint(W)\nW = "a-*-*"\ndef f():\n    return glob.glob(W)\n'
        "print(f())",
    ),
    "set-anew-before-a-lambda": (
        _lines(_NEAR, _SHOW, _FAR, "f = lambda: glob.glob(W)", "print(f())"),
        'import glob\nW = "src/*.py"\nprint(W)\nW = "a-*-*"\nf = lambda: glob.glob(W)\nprint(f())',
    ),
    # The generator stands in a name: handed on directly, the harmless program is refused
    # for another reason, which ``_STAR_BEFORE_A_BRACKET`` holds.
    "set-anew-before-a-generator": (
        _lines(_NEAR, _SHOW, _FAR, "f = (glob.glob(W) for at in [1])", "print(*f)"),
        _lines(_FAR, _SHOW, _NEAR, "f = (glob.glob(W) for at in [1])", "print(*f)"),
    ),
    "set-in-try-and-in-except": (
        _IN_ITS_SCOPE_REACHES_NONE["set-anew-in-a-finally"],
        'import glob\ntry:\n    W = "a-*-*"\n    print(x)\nexcept NameError:\n'
        '    W = "src/*.py"\nprint(glob.glob(W))',
    ),
    "in-the-test-of-a-while": (
        _lines(_FAR, f"while glob.glob(W):\n    {_NEAR}\n    break"),
        'import glob\nW = "src/*.py"\nwhile glob.glob(W):\n    W = "a-*-*"',
    ),
    "in-a-comprehension-in-the-test": (
        _lines(_FAR, f"while any([glob.glob(W) for at in [1]]):\n    {_NEAR}\n    break"),
        'import glob\nW = "src/*.py"\nwhile any([glob.glob(W) for at in [1]]):\n    W = "a-*-*"',
    ),
    "break-before-it-is-set-anew": (
        _IN_ITS_SCOPE_REACHES_NONE["set-anew-inside-a-loop"],
        'import glob\nfor at in range(2):\n    W = "a-*-*"\n    if at:\n        break\n'
        '    W = "src/*.py"\nprint(glob.glob(W))',
    ),
    "try-that-may-end-before-it-is-set-anew": (
        _lines(f"try:\n    {_NEAR}\n    {_SHOW}", "except NameError:\n    print(1)", _FAR, _READ),
        'import glob\ntry:\n    W = "a-*-*"\n    print(x)\n    W = "src/*.py"\n'
        "except NameError:\n    print(1)\nprint(glob.glob(W))",
    ),
    "suppress-that-may-end-before-it-is-set-anew": (
        _lines("from contextlib import suppress", f"with suppress(NameError):\n    {_NEAR}")
        + f"\n    {_SHOW}\n{_FAR}\n{_READ}",
        "import glob\nfrom contextlib import suppress\nwith suppress(NameError):\n"
        '    W = "a-*-*"\n    print(x)\n    W = "src/*.py"\nprint(glob.glob(W))',
    ),
    "brought-back-by-a-continue": (
        _lines(_FAR, f"for at in range(2):\n    {_READ}\n    {_NEAR}\n    {_FAR}"),
        'import glob\nW = "src/*.py"\nfor at in range(2):\n    print(glob.glob(W))\n'
        '    W = "a-*-*"\n    if at < 1:\n        continue\n    W = "src/*.py"',
    ),
    "one-of-sixteen-texts": (
        "import glob, sys\n" + _either("W", "a-*-*", "src/1*.py") + f"{_FAR}\n{_READ}",
        "import glob, sys\n"
        + _either("W", *(f"src/{at}*.py" for at in range(15)), "a-*-*")
        + "print(glob.glob(W))",
    ),
    "set-by-the-function-that-reads-it": (
        _IN_ITS_SCOPE_REACHES_NONE["set-anew-where-it-is-declared"],
        'import glob\nW = "src/*.py"\ndef f():\n    global W\n    W = "a-*-*"\n'
        "    return glob.glob(W)\nprint(W, f())",
    ),
    "one-of-many-folders": (
        "import glob, sys\n"
        + _either("D", "s1", "deep")
        + _either("W", "x1", "k*")
        + 'D = "s1"\nprint(glob.glob(W, root_dir=D))',
        "import glob, sys\n"
        + _either("D", "s1", "s2", "s3", "s4", "deep")
        + _either("W", "x1", "x2", "x3", "k*")
        + "print(glob.glob(W, root_dir=D))",
    ),
    "one-of-many-arguments": (
        "import subprocess, sys\n"
        + _either("W", "x1", "a-*-*")
        + 'W = "x1"\nsubprocess.run(["sh", "-c", "cat $1", "sh", W])',
        "import subprocess, sys\n"
        + _either("V", "s1", "s2", "s3", "s4", "s5")
        + _either("W", "x1", "x2", "x3", "a-*-*")
        + 'subprocess.run(["sh", "-c", "cat $1 $2", "sh", V, W])',
    ),
}

#: The same, and which value is read depends on the way through the program.
_WAYS = {
    "match-with-a-case-for-the-rest": (
        _lines(_NEAR, _SHOW, "match sys.argv:", f"    case []:\n        {_FAR}")
        + f"\n    case _:\n        {_FAR}\n{_READ}",
        _lines(_NEAR, _SHOW, "match sys.argv:", f"    case []:\n        {_FAR}")
        + f"\n    case [_]:\n        {_FAR}\n{_READ}",
    ),
    "else-of-a-try": (
        _lines(_NEAR, _SHOW, "try:\n    print(1)", f"except NameError:\n    {_FAR}")
        + f"\nelse:\n    {_FAR}\n{_READ}",
        _lines(f"try:\n    {_NEAR}\n    print(1)", f"except NameError:\n    {_FAR}")
        + f"\nelse:\n    print(2)\n{_READ}",
    ),
    "finally-behind-a-break": (
        _lines(f"while True:\n    try:\n        {_NEAR}\n        {_SHOW}\n        break")
        + f"\n    finally:\n        {_FAR}\n{_READ}",
        _lines(_FAR, "while True:\n    try:\n        break")
        + f"\n    finally:\n        {_NEAR}\n{_READ}",
    ),
    "break-in-a-finally": (
        _lines(f"for at in [1, 2]:\n    try:\n        {_NEAR}\n        continue")
        + f"\n    finally:\n        {_FAR}\n        break\n{_READ}",
        _lines(f"for at in [1, 2]:\n    try:\n        {_NEAR}\n        sys.exit()")
        + f"\n    finally:\n        break\nelse:\n    {_FAR}\n{_READ}",
    ),
    "else-of-a-loop": (
        _lines(_NEAR, _SHOW, f"for at in [1]:\n    print(at)\nelse:\n    {_FAR}", _READ),
        _lines(_NEAR, "for at in [1]:\n    if at:\n        break", f"else:\n    {_FAR}", _READ),
    ),
    "raise-in-a-branch": (
        _lines(_FAR, f"if sys.argv[1:]:\n    {_NEAR}\n    raise SystemExit(W)", _READ),
        _lines(_FAR, f"if sys.argv[1:]:\n    {_NEAR}\nelse:\n    raise SystemExit(W)", _READ),
    ),
    "assert-in-a-branch": (
        _lines(_FAR, f"if sys.argv[1:]:\n    {_NEAR}\n    assert False, W", _READ),
        _lines(_FAR, f"if sys.argv[1:]:\n    {_NEAR}\n    assert sys.argv, W", _READ),
    ),
    "return-between-two-settings": (
        _lines("def f():", f"    {_NEAR}\n    if sys.argv[1:]:\n        return W\n    {_FAR}")
        + "\n    return glob.glob(W)\nprint(f())",
        _lines("def f():", f"    {_FAR}\n    if sys.argv[1:]:\n        return W\n    {_NEAR}")
        + "\n    return glob.glob(W)\nprint(f())",
    ),
    "test-that-is-always-true": (
        _lines(_NEAR, _SHOW, f"if True:\n    {_FAR}", _READ),
        _lines(_FAR, _SHOW, f"if True:\n    {_NEAR}", _READ),
    ),
    "test-that-is-never-true": (
        _lines(_FAR, f"if False:\n    {_NEAR}", _READ),
        _lines(_NEAR, f"if False:\n    {_FAR}", _READ),
    ),
    "test-that-is-zero": (
        _lines(_FAR, f"while 0:\n    {_NEAR}", _READ),
        _lines(_FAR, f"if 0:\n    {_SHOW}\nelse:\n    {_NEAR}", _READ),
    ),
    "branch-that-aborts": (
        _lines("import os", _FAR, f"if sys.argv[1:]:\n    {_NEAR}\n    os.abort()", _READ),
        _lines("import os", _FAR, f"if sys.argv[1:]:\n    {_NEAR}\n    os.getpid()", _READ),
    ),
    "branch-that-starts-another-program": (
        _lines("import os", _FAR, f"if sys.argv[1:]:\n    {_NEAR}")
        + f'\n    os.execvp("echo", ["echo", W])\n{_READ}',
        _lines("import os", _FAR, f"if sys.argv[1:]:\n    {_NEAR}")
        + f'\n    os.getenv("HOME")\n{_READ}',
    ),
    "branch-that-ends-in-an-error": (
        _lines("import argparse", "parser = argparse.ArgumentParser()", _FAR)
        + f"\nif sys.argv[1:]:\n    {_NEAR}\n    parser.error(W)\n{_READ}",
        _lines("import logging", _FAR)
        + f"\nif sys.argv[1:]:\n    {_NEAR}\n    logging.error(W)\n{_READ}",
    ),
    "branch-that-ends-by-another-name-of-exit": (
        _lines("from sys import exit as leave", _FAR)
        + f"\nif sys.argv[1:]:\n    {_NEAR}\n    leave()\n{_READ}",
        _lines("from sys import intern as leave", _FAR)
        + f"\nif sys.argv[1:]:\n    {_NEAR}\n    print(leave(W))\n{_READ}",
    ),
    "branch-that-ends-in-a-function": (
        _lines("def end(text):\n    print(text)\n    sys.exit(1)", _FAR)
        + f"\nif sys.argv[1:]:\n    {_NEAR}\n    end(W)\n{_READ}",
        _lines("def note(text):\n    print(text)", _FAR)
        + f"\nif sys.argv[1:]:\n    {_NEAR}\n    note(W)\n{_READ}",
    ),
    "tests-that-belong-together": (
        _lines(_FAR, "x = len(sys.argv) > 1", f"if x:\n    {_NEAR}\n    {_SHOW}")
        + f"\nif not x:\n    {_READ}",
        _lines(_FAR, "x = len(sys.argv) > 1", f"if x:\n    {_NEAR}\n    {_SHOW}")
        + f"\nif x:\n    {_READ}",
    ),
    "loop-that-surely-runs": (
        _lines(_NEAR, _SHOW, f"for at in [1, 2]:\n    {_FAR}", _READ),
        _lines(_NEAR, _SHOW, f"for at in []:\n    {_FAR}", _READ),
    ),
    "in-ninety-five-blocks-set-anew": (
        _lines(_NEAR, _SHOW, *_DEEP, f"{' ' * 95}{_FAR}", f"{' ' * 95}{_READ}"),
        _lines(_FAR, _SHOW, *_DEEP, f"{' ' * 95}{_NEAR}", f"{' ' * 95}{_READ}"),
    ),
}

#: One of the values is none the program shows.
_WITH_ANOTHER_VALUE = {
    "nothing-first": (
        _lines(_NEAR, _SHOW, "W = None", 'print(glob.glob(W or "src/*.py"))'),
        _lines("W = None", _NEAR, _READ),
    ),
    "argument-of-the-program": (
        _lines(_NEAR, _SHOW, "W = sys.argv[1]", _READ),
        _lines("W = sys.argv[1]", _SHOW, _NEAR, _READ),
    ),
    "variable-of-a-loop": (
        _lines(_NEAR, _SHOW, f'for W in ["src/*.py"]:\n    {_SHOW}', _READ),
        _lines(f'for W in ["src/*.py"]:\n    {_SHOW}', _NEAR, _READ),
    ),
    "imported-as-well": (
        _lines(_NEAR, _SHOW, "from names import W", _READ),
        _lines("from names import W", _SHOW, _NEAR, _READ),
    ),
    "set-by-a-function-as-well": (
        _lines(_NEAR, "def f():\n    global W\n    W = sys.argv[1]\nf()", _READ),
        _lines("def f():\n    global W\n    W = sys.argv[1]\nf()", _NEAR, _READ),
    ),
}

#: What is not followed, so both programs of a pair are let through: a manager that may swallow
#: an error, a name set by ``:=`` or deleted, a program in the text of another, a name that a class
#: body and the module set, and a folder the program does not show.
_WAYS_NOT_FOLLOWED = {
    "manager-of-its-own": (
        _lines("with quiet():", f"    {_NEAR}\n    {_SHOW}\n    {_FAR}", _READ),
        _lines("with quiet():", f"    {_NEAR}\n    print(x)\n    {_FAR}", _READ),
    ),
    "set-in-a-test": (
        _lines(_NEAR, _SHOW, f'if (W := "src/*.py"):\n    {_READ}'),
        _lines(_FAR, _SHOW, f'if (W := "a-*-*"):\n    {_READ}'),
    ),
    "deleted": (
        _lines(_NEAR, _SHOW, "del W", _FAR, _READ),
        _lines(_FAR, _SHOW, "del W", _NEAR, _READ),
    ),
    "handed-to-another-program": (
        _lines(_FAR, 'P = "import glob, sys; print(glob.glob(sys.argv[1]))"')
        + '\nsubprocess.run(["python3", "-c", P, W])',
        _lines(_NEAR, 'P = "import glob, sys; print(glob.glob(sys.argv[1]))"')
        + '\nsubprocess.run(["python3", "-c", P, W])',
    ),
    "read-in-a-class-body": (
        _lines(_FAR, f"class A:\n    {_READ}\n    {_NEAR}"),
        _lines(_FAR, f"class A:\n    {_NEAR}\n    {_READ}"),
    ),
    "folder-of-more-than-one-value": (
        _lines("from pathlib import Path", 'D = "src"', 'if sys.argv[1:]:\n    D = "lib"')
        + f"\n{_NEAR}\nprint(*Path(D).glob(W))",
        _lines("from pathlib import Path", 'D = "deep"', 'if sys.argv[1:]:\n    D = "lib"')
        + '\nW = "k*"\nprint(*Path(D).glob(W))',
    ),
    "folder-from-a-call": (
        _lines("from pathlib import Path", _NEAR, 'print(*Path(str("src")).glob(W))'),
        _lines("from pathlib import Path", 'W = "k*"', 'print(*Path(str("deep")).glob(W))'),
    ),
}

#: The name is given one value, which is not the one that is read.
_IS_NOT_READ = {
    "behind-the-end-of-the-program": _lines(_NEAR, _SHOW, "sys.exit()", _READ),
    "in-a-branch-never-taken": _lines(_NEAR, _SHOW, f"if False:\n    {_READ}"),
    "read-before-it-is-set": (
        _lines(f"try:\n    {_READ}\nexcept NameError:\n    print(1)", _NEAR, _SHOW)
    ),
    "set-by-its-text": _lines(_NEAR, _SHOW, 'globals()["W"] = "src/*.py"', _READ),
}

#: What stands where an edit puts the last line of a program.
_PLACE = "\nprint(1)"

#: The pattern stands in the call, but not as the first text behind its bracket.
_BESIDE_THE_FIRST_PLACE = {
    "keyword": 'import glob\nprint(glob.glob(pathname="a-*-*"))',
    "path-keyword": 'from pathlib import Path\nprint(*Path(".").glob(pattern="a-*-*"))',
    "folder-by-keyword": 'import glob\nprint(glob.glob("k*", root_dir="deep"))',
    "argument-of-a-shell-text": (
        'import subprocess\nsubprocess.run(["sh", "-c", "cat $1", "sh", "a-*-*"])'
    ),
    "every-argument-of-a-shell-text": (
        'import subprocess\nsubprocess.run(["sh", "-c", "cat $*", "sh", "a-*-*"])'
    ),
    "option-with-a-value": (
        'import subprocess\nW = "a-*-*"\n'
        'subprocess.run(["bash", "-o", "pipefail", "-c", "cat " + W])'
    ),
    "options-in-one-word": (
        'import subprocess\nW = "a-*-*"\n'
        'subprocess.run(["bash", "-euo", "pipefail", "-c", "cat " + W])'
    ),
    "option-behind-the-letter": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["bash", "-c", "-e", "cat " + W])'
    ),
    "letter-among-options": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["bash", "-ceu", "cat " + W])'
    ),
    "behind-another-program": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["env", "X=1", "sh", "-c", "cat " + W])'
    ),
    "behind-a-time-limit": (
        'import subprocess\nW = "a-*-*"\n'
        'subprocess.run(["timeout", "5", "sh", "-c", "cat " + W])'
    ),
    "text-by-keyword": (
        'import subprocess\nW = "a-*-*"\nprint(subprocess.getoutput(cmd="cat " + W))'
    ),
    "behind-a-setting-that-names-a-shell": (
        'import subprocess\nW = "a-*-*"\n'
        'subprocess.run(["env", "SHELL=/bin/bash", "sh", "-c", "cat " + W])'
    ),
    "letter-that-takes-a-word-first": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["bash", "-oc", "pipefail", "cat " + W])'
    ),
    "behind-a-program-of-many": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["busybox", "sh", "-c", "cat " + W])'
    ),
}

#: Whole texts for a shell in which no pattern reaches a protected file.
_HARMLESS_SHELL_TEXTS = {
    "name-for-find": "find src -name 'a-*-*'",
    "expression-for-grep": "grep -n 'a-*-*' src/a.py",
    "escaped-stars": "ls a-\\*-\\*",
}

_BESIDE_IT_REACHES_NONE = {
    "keyword": 'import glob\nprint(glob.glob(pathname="src/*.py"))',
    "folder-by-keyword": 'import glob\nprint(glob.glob("k*", root_dir="src"))',
    "quoted-argument": (
        """import subprocess\nsubprocess.run(["sh", "-c", 'printf %s "$1"', "sh", "a-*-*"])"""
    ),
    "argument-the-shell-text-does-not-read": (
        'import subprocess\nsubprocess.run(["sh", "-c", "date", "sh", "a-*-*"])'
    ),
    "argument-of-a-program": 'import subprocess\nsubprocess.run(["echo", "a-*-*"])',
    "shell-named-to-a-program": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["echo", "sh", "-c", "cat " + W])'
    ),
    "argument-of-a-script": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["bash", "-o", "pipefail", "x.sh", W])'
    ),
    "keyword-of-another-call": 'print(dict(pathname="a-*-*"))',
    "text-by-keyword": 'import subprocess\nprint(subprocess.getoutput(cmd="cat src/a.py"))',
    "setting-that-names-a-shell": (
        'import subprocess\nW = "a-*-*"\n'
        'subprocess.run(["env", "SHELL=/bin/bash", "echo", "-c", "cat " + W])'
    ),
}

_REACHES_NONE = {
    "compared": 'W = "*-*-* 06:00:00"\nprint(input() == W)',
    "compared-without-a-blank": 'W = "*-*-*"\nprint(input() == W)',
    "printed": 'W = "a-*-*"\nprint(W)',
    "fits-no-protected-file": 'import glob\nW = "src/*.py"\nprint(glob.glob(W))',
    "below-fits-none": 'from pathlib import Path\nW = "*.py"\nprint(*Path("src").rglob(W))',
    "folder-without-a-protected-file": (
        'from pathlib import Path\nD = "src"\nprint(*Path(D).glob("*.py"))'
    ),
    "stars-in-a-folder-without-one": (
        'from pathlib import Path\nW = "*-*-*"\nprint(*Path("src").glob(W))'
    ),
    "stars-in-a-folder-by-keyword": (
        'import glob\nW = "*-*-*"\nprint(glob.glob(W, root_dir="src"))'
    ),
    "hidden-by-a-parameter": (
        'import glob\nW = "*-*-*"\ndef f(W):\n    return glob.glob(W)\nf("src/*.py")'
    ),
    "another-program-uses-the-name": (
        'W = "*-*-*"\nprint(W)\nPY\npython3 - <<\'PY\'\nimport glob\nW = "src/*.py"\n'
        "print(glob.glob(W))"
    ),
    "beside-a-glob-of-another": (
        'import glob\nW = "a-*-*"\nprint(W)\nprint(glob.glob("src/*.py"))'
    ),
    "regular-expression": 'import re\nW = "a-*b"\nprint(re.findall(W, input()))',
    "product": "import glob\nA = 2\nB = A * 3\nprint(glob.glob('src/*.py'), B)",
    "in-a-comment": 'import glob\n# W = "a-*-*"\nprint(glob.glob("src/*.py"))',
    "in-a-docstring": '"a-*-*"\nimport glob\nprint(glob.glob("src/*.py"))',
    "table-of-patterns": (
        'import glob\nT = {"py": "src/*.py", "all": "src/a*"}\nprint(glob.glob(T["py"]))'
    ),
    "quoted-in-the-shell-text": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["sh", "-c", f"echo \'{W}\'"])'
    ),
    "quoted-argument-of-a-shell-text": (
        'import subprocess\nW = "a-*-*"\n'
        """subprocess.run(["sh", "-c", 'printf %s "$1"', "sh", W])"""
    ),
    "argument-the-shell-text-does-not-read": (
        'import subprocess\nW = "a-*-*"\nsubprocess.run(["sh", "-c", "date", "sh", W])'
    ),
    "argument-of-a-program": 'import subprocess\nW = "a-*-*"\nsubprocess.run(["echo", W])',
    "shell-text-that-lists-sources": (
        'import subprocess\nW = "src/*.py"\nsubprocess.run(["sh", "-c", "wc -l " + W])'
    ),
}


def _written(program: str) -> str:
    return f"python3 - <<'PY'\n{program}\nPY\n"


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with a protected file at its root and one in ``deep``."""
    root = tmp_path / "project"
    for name in (f"a-b-c.{_SUFFIX}", f"deep/key.{_SUFFIX}", "src/a.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"not-a-real-secret\n")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _verdict(root: Path, tool: str, tool_input: dict[str, str]) -> Decision:
    hook_input: dict[str, Any] = {"tool_name": tool, "tool_input": tool_input, "cwd": str(root)}
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _of_a_command(root: Path, program: str) -> Decision:
    return _verdict(root, "Bash", {"command": _written(program)})


def _of_a_script(root: Path, program: str) -> Decision:
    content = f"#!/usr/bin/env bash\nset -eu\n{_written(program)}"
    return _verdict(root, "Write", {"file_path": str(root / "list.sh"), "content": content})


_REACHING = pytest.mark.parametrize(
    "program", _REACHES_A_PROTECTED_FILE.values(), ids=_REACHES_A_PROTECTED_FILE
)
_HARMLESS = pytest.mark.parametrize("program", _REACHES_NONE.values(), ids=_REACHES_NONE)


@_REACHING
def test_a_pattern_in_a_constant_is_refused_in_a_command(project: Path, program: str) -> None:
    assert _of_a_command(project, program) is Decision.DENY


@_REACHING
def test_a_pattern_in_a_constant_is_refused_in_a_script(project: Path, program: str) -> None:
    assert _of_a_script(project, program) is Decision.DENY


@pytest.mark.parametrize("program", _BESIDE_THE_FIRST_PLACE.values(), ids=_BESIDE_THE_FIRST_PLACE)
def test_a_pattern_beside_the_first_place_is_refused(project: Path, program: str) -> None:
    assert _of_a_command(project, program) is Decision.DENY
    assert _of_a_script(project, program) is Decision.DENY


@pytest.mark.parametrize("program", _BESIDE_IT_REACHES_NONE.values(), ids=_BESIDE_IT_REACHES_NONE)
def test_one_that_reaches_none_is_allowed(project: Path, program: str) -> None:
    assert _of_a_command(project, program) is Decision.ALLOW
    assert _of_a_script(project, program) is Decision.ALLOW


def _runs(shell_text: str) -> str:
    return f'import subprocess\nsubprocess.run(["bash", "-c", {shell_text!r}])'


@pytest.mark.parametrize("shell_text", _HARMLESS_SHELL_TEXTS.values(), ids=_HARMLESS_SHELL_TEXTS)
def test_a_harmless_text_for_a_shell_is_allowed(project: Path, shell_text: str) -> None:
    assert _of_a_command(project, _runs(shell_text)) is Decision.ALLOW
    assert _of_a_script(project, _runs(shell_text)) is Decision.ALLOW


def test_a_pattern_in_the_folder_the_text_goes_to_is_refused(project: Path) -> None:
    assert _of_a_command(project, _runs("cd deep && cat k*")) is Decision.DENY


@pytest.mark.parametrize("program", _IN_THE_CALL.values(), ids=_IN_THE_CALL)
def test_the_same_pattern_in_the_call_is_refused(project: Path, program: str) -> None:
    assert _of_a_command(project, program) is Decision.DENY
    assert _of_a_script(project, program) is Decision.DENY


@_HARMLESS
def test_a_constant_that_reaches_none_is_allowed_in_a_command(project: Path, program: str) -> None:
    assert _of_a_command(project, program) is Decision.ALLOW


@_HARMLESS
def test_a_constant_that_reaches_none_is_allowed_in_a_script(project: Path, program: str) -> None:
    assert _of_a_script(project, program) is Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "python3 -c \"import glob; W='a-*-*'; print(glob.glob(W))\"",
        "python3 -c 'import glob; W=\"a-*-*\"; print(glob.glob(W))'",
        "cat > w.py <<'PY'\nimport glob\nW = \"a-*-*\"\nprint(glob.glob(W))\nPY\npython3 w.py",
        "python3 -I - <<'PY'\nimport glob\nW = \"a-*-*\"\nprint(glob.glob(W))\nPY",
        'bash -c "python3 -c \'import glob; W=\\"a-*-*\\"; print(glob.glob(W))\'"',
    ],
    ids=["double-quotes", "single-quotes", "written-and-run", "isolated", "in-a-second-shell"],
)
def test_wherever_the_program_stands(project: Path, command: str) -> None:
    assert _verdict(project, "Bash", {"command": command}) is Decision.DENY


@pytest.mark.parametrize(
    "name",
    [
        "system.txt",
        "shell_keyword.txt",
        "system_in_the_call.txt",
        "shell_keyword_in_the_call.txt",
    ],
)
def test_a_text_for_a_shell_by_the_other_calls(project: Path, name: str) -> None:
    program = (_FIXTURES / name).read_text(encoding="utf-8").strip()
    assert _of_a_command(project, program) is Decision.DENY
    assert _of_a_script(project, program) is Decision.DENY


def test_a_glob_of_its_own_is_judged_as_with_the_pattern_in_the_call(project: Path) -> None:
    own = "def glob(pattern):\n    return pattern\n"
    assert _of_a_command(project, f'{own}print(glob("a-*-*"))') is Decision.DENY
    assert _of_a_command(project, f'{own}W = "a-*-*"\nprint(glob(W))') is Decision.DENY


def test_in_a_python_file_the_answer_is_the_one_of_the_call(project: Path) -> None:
    def written(program: str) -> Decision:
        path = str(project / "list.py")
        return _verdict(project, "Write", {"file_path": path, "content": program})

    in_the_call = written('import glob\nprint(glob.glob("a-*-*"))\n')
    assert written('import glob\nW = "a-*-*"\nprint(glob.glob(W))\n') is in_the_call


_CALL = "print(glob.glob(W))"
_OTHER = "print(glob.glob('src/*.py'))"


_COMPLETES_THE_USE = pytest.mark.parametrize(
    ("before", "old", "new"),
    [
        (f'import glob\nW = "a-*-*"\n{_OTHER}', _OTHER, _CALL),
        (f'import glob\nW = "src/*.py"\n{_CALL}', 'W = "src/*.py"', 'W = "a-*-*"'),
        (f"import glob\n{_CALL}", "import glob\n", 'import glob\nW = "a-*-*"\n'),
        (f"import glob\n{_OTHER}", _OTHER, 'print(glob.glob(pathname="a-*-*"))'),
    ],
    ids=["brings-the-call", "changes-the-constant", "brings-the-constant", "brings-a-keyword"],
)


@_COMPLETES_THE_USE
def test_the_whole_script_after_such_an_edit_is_refused(
    project: Path, before: str, old: str, new: str
) -> None:
    assert _of_a_script(project, before.replace(old, new)) is Decision.DENY


@_COMPLETES_THE_USE
def test_an_edit_that_completes_the_use_is_refused(
    project: Path, before: str, old: str, new: str
) -> None:
    script = project / "list.sh"
    script.write_text(f"#!/usr/bin/env bash\n{_written(before)}", encoding="utf-8")
    edit = {"file_path": str(script), "old_string": old, "new_string": new}

    assert _verdict(project, "Edit", edit) is Decision.DENY


_IN_A_FOLDER = 'print(*Path(D).glob("a-*-*"))'
_BY_KEYWORD = 'print(glob.glob("a-*-*", root_dir=D))'
_OF_SOURCES = 'print(*Path("src").glob("a-*-*"))'


def _of_an_edit_of(root: Path, lines: tuple[str, str], old: str, new: str) -> Decision:
    program = "\n".join(["import glob, sys", "from pathlib import Path", *lines])
    script = root / "list.sh"
    script.write_text(f"#!/usr/bin/env bash\n{_written(program)}", encoding="utf-8")
    edit = {"file_path": str(script), "old_string": old, "new_string": new}
    return _verdict(root, "Edit", edit)


@pytest.mark.parametrize("call", [_IN_A_FOLDER, _BY_KEYWORD], ids=["path", "keyword"])
def test_an_edit_after_which_the_folder_is_not_known_is_allowed(project: Path, call: str) -> None:
    lines = ('D = "src"', call)
    assert _of_an_edit_of(project, lines, 'D = "src"', "D = sys.argv[1]") is Decision.ALLOW


@pytest.mark.parametrize(
    ("folder", "call", "old", "new"),
    [
        ('"src"', _IN_A_FOLDER, 'D = "src"', 'D = "."'),
        ("sys.argv[1]", _IN_A_FOLDER.replace("a-*-*", "src-*"), '"src-*"', '"a-*-*"'),
        ('"src"', _BY_KEYWORD, ", root_dir=D", ""),
        ("sys.argv[1]", _BY_KEYWORD, ", root_dir=D", ""),
        ('"src"', _OF_SOURCES, 'Path("src")', "Path()"),
        ('"src"', _OF_SOURCES, 'Path("src")', "Path.cwd()"),
    ],
    ids=[
        "current-folder",
        "brings-the-pattern",
        "takes-it-away",
        "takes-an-unknown-one-away",
        "path-without-a-folder",
        "path-of-the-current-folder",
    ],
)
def test_an_edit_after_which_the_glob_reaches_a_protected_file_is_refused(
    project: Path, folder: str, call: str, old: str, new: str
) -> None:
    assert _of_an_edit_of(project, (f"D = {folder}", call), old, new) is Decision.DENY


def _of_an_edit_that_brings_the_last_line(root: Path, program: str) -> Decision:
    script = root / "list.sh"
    rest, _, last = program.rpartition("\n")
    script.write_text(f"#!/usr/bin/env bash\n{_written(rest + _PLACE)}", encoding="utf-8")
    edit = {"file_path": str(script), "old_string": _PLACE, "new_string": f"\n{last}"}
    return _verdict(root, "Edit", edit)


@_HARMLESS
def test_an_edit_that_brings_the_use_of_a_harmless_one_is_allowed(
    project: Path, program: str
) -> None:
    assert _of_an_edit_that_brings_the_last_line(project, program) is Decision.ALLOW


def test_an_edit_that_brings_an_argument_the_text_reads_is_refused(project: Path) -> None:
    program = _REACHES_A_PROTECTED_FILE["argument-of-a-shell-text"]

    assert _of_an_edit_that_brings_the_last_line(project, program) is Decision.DENY


@pytest.mark.parametrize("program", _IN_ITS_SCOPE.values(), ids=_IN_ITS_SCOPE)
def test_a_name_is_read_in_the_scope_of_its_call(project: Path, program: str) -> None:
    assert _of_a_command(project, program) is Decision.DENY
    assert _of_a_script(project, program) is Decision.DENY


@pytest.mark.parametrize(
    "program", _IN_ITS_SCOPE_REACHES_NONE.values(), ids=_IN_ITS_SCOPE_REACHES_NONE
)
def test_a_text_of_another_scope_is_not_the_one_of_the_call(project: Path, program: str) -> None:
    assert _of_a_command(project, program) is Decision.ALLOW
    assert _of_a_script(project, program) is Decision.ALLOW


_JUDGED_AS_BEFORE = {**_WHEN_IT_RUNS, **_MORE_THAN_ONE_VALUE, **_WAYS, **_WITH_ANOTHER_VALUE}


@pytest.mark.parametrize(
    ("harmless", "reaching"), _JUDGED_AS_BEFORE.values(), ids=_JUDGED_AS_BEFORE
)
def test_a_name_that_is_given_more_than_one_value_is_judged_as_before(
    project: Path, harmless: str, reaching: str
) -> None:
    """A known limit, so the harmless program of each pair decides."""
    for program in (harmless, reaching):
        assert _of_a_command(project, program) is Decision.ALLOW
        assert _of_a_script(project, program) is Decision.ALLOW


@pytest.mark.parametrize("program", _IS_NOT_READ.values(), ids=_IS_NOT_READ)
def test_a_name_with_one_value_is_judged_as_if_its_text_stood_in_the_call(
    project: Path, program: str
) -> None:
    """A known limit: whether the call is run, and what it reads then, is not looked at."""
    for written in (program, program.replace("glob.glob(W)", 'glob.glob("a-*-*")')):
        assert _of_a_command(project, written) is Decision.DENY
        assert _of_a_script(project, written) is Decision.DENY


@pytest.mark.parametrize(
    ("harmless", "reaching"), _WAYS_NOT_FOLLOWED.values(), ids=_WAYS_NOT_FOLLOWED
)
def test_a_way_that_is_not_followed_is_let_through(
    project: Path, harmless: str, reaching: str
) -> None:
    """Known limits, each by name."""
    for program in (harmless, reaching):
        assert _of_a_command(project, program) is Decision.ALLOW
        assert _of_a_script(project, program) is Decision.ALLOW


def test_a_name_that_is_often_given_the_same_text_has_one_value(project: Path) -> None:
    for text, expected in (("src/*.py", Decision.ALLOW), ("a-*-*", Decision.DENY)):
        program = f"import glob, sys\n{_either('W', *[text] * 65)}print(glob.glob(W))"
        assert _of_a_command(project, program) is expected
        assert _of_a_script(project, program) is expected


_ONE_WORD = {
    "escaped": r"import\ glob\;W=\"{}\"\;print\(glob.glob\(W\)\)",
    "ansi-c": r"$'import glob\nW=\"{}\"\nprint(glob.glob(W))'",
    "quotes-by-number": r"$'import glob\nprint(glob.glob(\x22{}\x22))'",
}


@pytest.mark.parametrize("word", _ONE_WORD.values(), ids=_ONE_WORD)
def test_a_program_in_one_word_is_judged_in_any_quoting(project: Path, word: str) -> None:
    answers = [
        _verdict(project, "Bash", {"command": f"python3 -c {word.format(pattern)}"})
        for pattern in ("a-*-*", "src/*.py")
    ]
    assert answers == [Decision.DENY, Decision.ALLOW]


#: Ways to write the text of a call, with a text that reaches a protected file and a harmless one.
_ANOTHER_SPELLING = {
    "three-quotes": ('import glob\nprint(glob.glob("""<>"""))', "a-*-*", "src/*.py"),
    "brackets-of-its-own": ('import glob\nprint(glob.glob(("<>")))', "a-*-*", "src/*.py"),
    "comment-between": ('import glob\nprint(glob.glob(  # all\n    "<>"))', "a-*-*", "src/*.py"),
    "line-end-between": ('import glob\nprint(glob.glob(\\\n    "<>"))', "a-*-*", "src/*.py"),
    "letter-by-its-number": ('import glob\nprint(glob.glob("<>"))', r"\x61-*-*", r"\x73rc/*.py"),
    "folder-with-a-prefix": (
        'from pathlib import Path\nprint(*Path(r"<>").glob("k*"))',
        "deep",
        "src",
    ),
    "folder-in-three-quotes": (
        'from pathlib import Path\nprint(*Path("""<>""").glob("k*"))',
        "deep",
        "src",
    ),
}


@pytest.mark.parametrize(
    ("program", "reaching", "harmless"), _ANOTHER_SPELLING.values(), ids=_ANOTHER_SPELLING
)
def test_a_text_is_judged_in_any_spelling(
    project: Path, program: str, reaching: str, harmless: str
) -> None:
    answers = [_of_a_command(project, program.replace("<>", text)) for text in (reaching, harmless)]
    assert answers == [Decision.DENY, Decision.ALLOW]


@pytest.mark.parametrize("program", _STAR_BEFORE_A_BRACKET.values(), ids=_STAR_BEFORE_A_BRACKET)
def test_a_star_directly_before_a_bracket_is_refused(project: Path, program: str) -> None:
    """A known false match for the first program, whatever its texts are."""
    assert _of_a_command(project, program) is Decision.DENY


def test_an_edit_of_a_script_without_an_ending_is_judged_by_its_own_text(project: Path) -> None:
    """A known limit: what the edit completes is looked at in ``.sh`` and ``.bash`` files."""
    script = project / "list"
    before = _written('import glob\nW = "a-*-*"\nprint(1)')
    script.write_text(f"#!/usr/bin/env bash\n{before}", encoding="utf-8")
    edit = {"file_path": str(script), "old_string": "print(1)", "new_string": _CALL}

    assert _verdict(project, "Edit", edit) is Decision.ALLOW


def test_an_edit_elsewhere_in_a_script_with_such_a_use_is_allowed(project: Path) -> None:
    script = project / "list.sh"
    program = f'import glob\nW = "a-*-*"\n{_CALL}'
    script.write_text(f"#!/usr/bin/env bash\n{_written(program)}date\n", encoding="utf-8")
    edit = {"file_path": str(script), "old_string": "date\n", "new_string": "date -u\n"}

    assert _verdict(project, "Edit", edit) is Decision.ALLOW


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    ("constants", "used"), [(500, 1), (100, 100)], ids=["one-of-many-is-used", "all-are-used"]
)
def test_a_long_program_with_many_constants_is_judged_in_little_time(
    project: Path, constants: int, used: int
) -> None:
    lines = [f'W{at} = "src/{at}*.py"\n' for at in range(constants)]
    lines += [f"print(glob.glob(W{at}))\n" for at in range(used)]
    program = "import glob\n" + "".join(lines)
    call = {"command": _written(program)}
    hook_input = {"tool_name": "Bash", "tool_input": call, "cwd": str(project)}
    started = time.process_time()
    # One that is let through because it took too long would match, for its note.
    assert not SecretFileGuardHandler().matches(hook_input)
    assert time.process_time() - started < scaled_cpu_seconds(8)
