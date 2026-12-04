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

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core import Decision

__all__ = ["project"]

_BASH = "/bin/bash"
#: One local ``bash -c`` glob expansion answers in milliseconds; the ceiling only
#: stops a wedged shell from hanging the suite.
_BASH_EXPAND_TIMEOUT = Timeout.PROCESS_SAMPLE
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
    patterns: list[str] = list(_REVIEWED)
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
        timeout=_BASH_EXPAND_TIMEOUT,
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
    assert missed == [], f"bash reads a protected file through these: {missed}"


#: Whole commands reaching the group through other routes: a quote seam, a nested
#: ``bash -c``, ``eval`` with single- and double-quoted bodies. Tokens: OP ``(``,
#: CP ``)``, ST ``*``, BS backslash, DQ double quote, SQ single quote.
_ROUTE_SHAPES = (
    "bash -O extglob -c SQcat kit/lib/@OPxSQDQSQDQSQCPSQDQSQDQSQ/|.STCPSQ",
    "bash -O extglob -c SQcat kit/lib/@OPxSQDQSQDQSQCPSQDQSQDQSQ/|STCPSQ",
    "bash -O extglob -c SQcat kit/lib/@OPxSQDQCPDQSQ/|.STCPSQ",
    "shopt -s extglob; cat kit/lib/@OPxDQBSCPDQ/|.STCP",
    "bash -c DQbash -O extglob -c SQcat kit/lib/@OPxBSDQBSBSCPBSDQ/|.STCPSQDQ",
    "bash -c DQbash -O extglob -c SQcat kit/lib/@OP/|.STCPSQDQ",
    "bash -O extglob -c SQeval DQcat kit/lib/@OPxBSBSCP/|.STCPDQSQ",
    "bash -O extglob -c SQeval DQcat kit/lib/@OP/|.STCPDQSQ",
    "bash -O extglob -c SQeval SQBSSQSQcat kit/lib/@OP/|STCPSQBSSQSQSQ",
    "bash -O extglob -c SQcat kit/lib/@OPx`echo`/|.STCPSQ",
    "bash -O extglob -c SQcat kit/lib/@OPx$HOME/|.STCPSQ",
    "bash -O extglob -c SQcat kit/lib/@OPx[a-z]/|.STCPSQ",
    "bash -O extglob -c SQcat kit/lib/.!OP/|zfooCPSQ",
    "bash -O extglob -c SQcat kit/lib/@OP.STCP@OP/|xCPSQ",
)
_TOKENS = (("OP", "("), ("CP", ")"), ("ST", "*"), ("BS", "\\"), ("DQ", '"'), ("SQ", "'"))


def _rendered(shape: str) -> str:
    for token, text in _TOKENS:
        shape = shape.replace(token, text)
    return shape


@pytest.mark.skipif(not Path(_BASH).exists(), reason="no /bin/bash")
def test_no_route_to_a_protected_file_is_allowed(project: Project) -> None:
    lib = project.kit / "lib"
    for name in (*_HARMLESS_NAMES, _DOT_PROTECTED):
        (lib / name).write_bytes(b"DUMMY\n")
    reachable = 0
    missed: list[str] = []
    for shape in _ROUTE_SHAPES:
        command = _rendered(shape)
        done = subprocess.run(
            [_BASH, "-c", command.replace("cat ", "echo ")],
            cwd=project.root,
            capture_output=True,
            text=True,
            timeout=_BASH_EXPAND_TIMEOUT,
            check=False,
        )
        names = {Path(word).name for word in done.stdout.split()}
        if done.returncode != 0 or not names & _PROTECTED_NAMES:
            continue
        reachable += 1
        if _bash(command, project.root) != Decision.DENY:
            missed.append(command)
    assert reachable >= 5, "the routes must reach a protected file through several shapes"
    assert (
        missed == []
    ), f"bash reads a protected file through these, the guard allowed them: {missed}"
