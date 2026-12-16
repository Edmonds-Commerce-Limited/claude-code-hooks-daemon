"""Every process the daemon starts for git carries the no-auto-maintenance settings.

A scan of ``src/`` (a new call site cannot miss) plus synthetic sources proving the
scanner itself sees ``from subprocess import ...``, module-level spawns, a git path
held in a constant, and the ``os`` spawn and exec families.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence
from pathlib import Path

import pytest

import claude_code_hooks_daemon

_SRC = Path(claude_code_hooks_daemon.__file__).parent
#: Names whose presence in a spawn call's argv (after following variables) proves the settings.
_SETTINGS = frozenset({"GIT_NO_AUTO_MAINTENANCE_ARGS", "_git_argv"})
_SPAWNERS: dict[str, frozenset[str]] = {
    "subprocess": frozenset(
        {"run", "Popen", "check_output", "check_call", "call", "getoutput", "getstatusoutput"}
    ),
    "os": frozenset(
        {"system", "popen", "posix_spawn", "posix_spawnp"}
        | {f"exec{s}" for s in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
        | {f"spawn{s}" for s in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
    ),
    "asyncio": frozenset({"create_subprocess_exec", "create_subprocess_shell"}),
}


def _imports(tree: ast.Module) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """``alias -> module`` for ``import x [as y]``; ``name -> (module, attr)`` for from-imports."""
    modules: dict[str, str] = {}
    members: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module in _SPAWNERS:
            for alias in node.names:
                members[alias.asname or alias.name] = (node.module or "", alias.name)
    return modules, members


def _is_spawn(call: ast.Call, modules: dict[str, str], members: dict[str, tuple[str, str]]) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        module = modules.get(func.value.id)
        return module in _SPAWNERS and func.attr in _SPAWNERS[module]
    if isinstance(func, ast.Name) and func.id in members:
        module, attr = members[func.id]
        return attr in _SPAWNERS[module]
    return False


def _assignments(tree: ast.Module) -> dict[str, list[ast.AST]]:
    """Every value assigned to a plain name anywhere in the module."""
    found: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found.setdefault(target.id, []).append(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.value is not None:
                found.setdefault(node.target.id, []).append(node.value)
    return found


def _reachable(exprs: Sequence[ast.AST], assigned: dict[str, list[ast.AST]]) -> list[ast.AST]:
    """Every node of ``exprs``, following each variable to the values assigned to it."""
    seen: set[str] = set()
    nodes: list[ast.AST] = []
    queue = list(exprs)
    while queue:
        for node in ast.walk(queue.pop()):
            nodes.append(node)
            if isinstance(node, ast.Name) and node.id not in seen:
                seen.add(node.id)
                queue.extend(assigned.get(node.id, []))
    return nodes


def _names_git(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
        return False
    text = node.value
    return text == "git" or text.endswith("/git") or text.startswith("git ")


def _carries_settings(node: ast.AST) -> bool:
    return (isinstance(node, ast.Name) and node.id in _SETTINGS) or (
        isinstance(node, ast.Attribute) and node.attr in _SETTINGS
    )


def offenders(source: str) -> list[int]:
    """Line numbers of spawn calls that run git without the settings in their own argv."""
    tree = ast.parse(source)
    modules, members = _imports(tree)
    assigned = _assignments(tree)
    found: list[int] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_spawn(node, modules, members)):
            continue
        argv = [*node.args, *(kw.value for kw in node.keywords)]
        reach = _reachable(argv, assigned)
        if any(_names_git(n) for n in reach) and not any(_carries_settings(n) for n in reach):
            found.append(node.lineno)
    return found


def test_every_git_spawn_in_src_carries_the_settings_in_its_argv() -> None:
    bad = [
        f"{path.relative_to(_SRC)}:{line}"
        for path in sorted(_SRC.rglob("*.py"))
        for line in offenders(path.read_text(encoding="utf-8"))
    ]
    assert bad == [], f"git started without the no-auto-maintenance settings: {bad}"


_GOOD = """
import subprocess
from claude_code_hooks_daemon.utils.git_repo import GIT_NO_AUTO_MAINTENANCE_ARGS
def f(root):
    argv = ["git", *GIT_NO_AUTO_MAINTENANCE_ARGS, "-C", root, "status"]
    return subprocess.run(argv)
"""

_BAD: dict[str, str] = {
    "plain attribute call": "import subprocess\nsubprocess.run(['git', 'status'])\n",
    "from-import": "from subprocess import run\ndef f():\n    run(['git', 'status'])\n",
    "from-import alias": "from subprocess import Popen as P\nP(['git', 'gc'])\n",
    "module alias": "import subprocess as sp\nsp.check_output(['git', 'log'])\n",
    "module level": "import subprocess\nOUT = subprocess.run(['git', 'fetch'])\n",
    "git path in a constant": (
        "import subprocess\nGIT = '/usr/bin/git'\n"
        "def f():\n    subprocess.run([GIT, 'status'])\n"
    ),
    "git resolved by which": (
        "import shutil, subprocess\n"
        "def f():\n    git = shutil.which('git')\n    subprocess.run([git, 'status'])\n"
    ),
    "posix_spawn": "import os\nos.posix_spawn('/usr/bin/git', ['git', 'gc'], {})\n",
    "exec family": "import os\nos.execv('/usr/bin/git', ['git', 'gc'])\n",
    "spawn family": "import os\nos.spawnvp(os.P_WAIT, 'git', ['git', 'gc'])\n",
    "shell string": "import os\nos.system('git gc')\n",
    "settings elsewhere in the function, not in the argv": (
        "import subprocess\n"
        "from claude_code_hooks_daemon.utils.git_repo import GIT_NO_AUTO_MAINTENANCE_ARGS\n"
        "def f():\n    unused = GIT_NO_AUTO_MAINTENANCE_ARGS\n"
        "    subprocess.run(['git', 'status'])\n"
    ),
}


def test_a_spawn_with_the_settings_in_its_argv_passes() -> None:
    assert offenders(_GOOD) == []


def test_a_spawn_of_something_else_passes() -> None:
    assert offenders("import subprocess\nsubprocess.run(['ruff', 'check'])\n") == []


@pytest.mark.parametrize("name", sorted(_BAD))
def test_the_scanner_catches(name: str) -> None:
    assert offenders(_BAD[name]) != []
