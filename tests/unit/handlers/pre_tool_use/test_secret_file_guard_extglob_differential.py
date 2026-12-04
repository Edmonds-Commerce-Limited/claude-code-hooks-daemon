"""The guard against real bash: no extglob word bash expands to a protected file is allowed.

Three review rounds each found an extglob shape whose group the guard closed
or split in the wrong place, so a word that really reads every file in a
directory was allowed. This test stops patching shapes. It generates a corpus
of patterns (every shape from those reviews plus a systematic mix of ``@+*?!``,
``/``, ``\\``, quotes, brackets, ``|`` and ``.``), asks ``/bin/bash`` what each
expands to in a directory of harmless files, and requires the guard to deny
every word whose expansion holds a protected-looking name. Being wider than
bash is fine; being narrower is a failure.

Synthetic fixtures only: the protected names are dummies assembled so this
file never spells one.
"""

from __future__ import annotations

import itertools
import shlex
import subprocess
from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_n720_plain_defects import (
    _PROTECTED,
    Project,
    _bash,
    project,
)

from claude_code_hooks_daemon.core import Decision

__all__ = ["project"]

_BASH = "/bin/bash"
_DOT_PROTECTED = "." + "vault" + "-pass"
_PROTECTED_NAMES = frozenset({_PROTECTED, _DOT_PROTECTED})
_HARMLESS_NAMES = ("plain", ".zfoo", "x", "xy")
_OPERATORS = "@+*?!"

#: Option texts, as typed in a shell: plain, slash-bearing, escaped, quoted, bracketed.
_ATOMS = (
    "x",
    "*",
    ".*",
    ".z*",
    "id_*",
    "pl*",
    "?",
    "/",
    "\\/",
    "'/'",
    "\\)",
    '")"',
    '"\\)"',
    "x\\)",
    'x"\\)"',
    "x')'",
    "[)]",
    "[/]",
    "[a-z]",
    "\\|",
    '"|"',
    "\\\\",
    '"\\\\"',
    "\\*",
)
_KEY_ATOMS = ("*", ".*", "/", "\\)", '"\\)"', "x")

#: The shapes the three reviews found, and their relatives.
_REVIEWED = (
    "@(/|*)",
    "@(/|.*)",
    "@(*|/)",
    "@(x|/|.*)",
    "@(x\\)/|*)",
    "@(x\\)/|.*)",
    '@(x")"/|*)',
    "@(x')'/|.*)",
    '@(x"\\)"/|*)',
    '@(x"\\)"/|.*)',
    '@("\\)/"|.*)',
    "!(/)",
    ".!(/)",
    "!(x|/)",
    "@([)]/|*)",
    "@(\\/|.*)",
    '@("/"|.*)',
    "@(@(a|b)|*)",
    "+(.v*",
    '+(.mergedAt//"")',
    "+(.b//)",
    "?(/)*",
    "*(/|x)",
    "@(\\\\)/|*)",
    "@(\\\\\\)/|*)",
)


def _corpus() -> list[str]:
    patterns = list(_REVIEWED)
    for operator, atom in itertools.product(_OPERATORS, _ATOMS):
        patterns.append(f"{operator}({atom})")
    for atom, key in itertools.product(_ATOMS, _KEY_ATOMS):
        patterns.append(f"@({atom}|{key})")
    for operator, first, second in itertools.product(_OPERATORS[1:], _KEY_ATOMS, _KEY_ATOMS):
        patterns.append(f"{operator}({first}|{second})")
    patterns.extend(f".{operator}({atom})" for operator, atom in [("!", "/"), ("@", "/|*")])
    return list(dict.fromkeys(patterns))


_CORPUS = _corpus()


def _bash_matches(pattern: str, cwd: str, *, dotglob: bool) -> set[str] | None:
    """Base names real bash expands ``kit/lib/<pattern>`` to; None when bash refuses the text."""
    options = ["-O", "extglob", *(["-O", "dotglob"] if dotglob else [])]
    done = subprocess.run(
        [_BASH, *options, "-c", f"printf '%s\\n' kit/lib/{pattern}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if done.returncode != 0:
        return None
    return {Path(line).name for line in done.stdout.splitlines() if Path(cwd, line).exists()}


def test_the_corpus_is_a_few_hundred_patterns() -> None:
    assert 100 <= len(_CORPUS) <= 600


@pytest.mark.skipif(not Path(_BASH).exists(), reason="no /bin/bash")
@pytest.mark.parametrize("dotglob", [False, True], ids=["default", "dotglob"])
def test_no_pattern_bash_expands_to_a_protected_file_is_allowed(
    project: Project, dotglob: bool
) -> None:
    lib = project.kit / "lib"
    for name in (*_HARMLESS_NAMES, _DOT_PROTECTED):
        (lib / name).write_bytes(b"DUMMY\n")
    options = "-O extglob" + (" -O dotglob" if dotglob else "")
    reachable = 0
    missed: list[str] = []
    for pattern in _CORPUS:
        matched = _bash_matches(pattern, str(project.root), dotglob=dotglob)
        if not matched or not matched & _PROTECTED_NAMES:
            continue
        reachable += 1
        command = f"bash {options} -c {shlex.quote(f'cat kit/lib/{pattern}')}"
        if _bash(command, project.root) != Decision.DENY:
            missed.append(pattern)
    assert reachable > 20, "the corpus must reach a protected file through many patterns"
    assert (
        missed == []
    ), f"bash reads a protected file through these, the guard allowed them: {missed}"
