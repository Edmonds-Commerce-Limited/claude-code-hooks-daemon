"""Names piped into a program that only filters text read no file (GitHub #1186).

``ls`` and ``readlink`` print names, never the content of a file. A pipe into ``grep``,
``sort`` or ``wc`` changes nothing about that. A pipe that can turn a name into a read
(``xargs cat``, a shell, a loop) keeps the names judged.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _host_independent_deadlines,
    _reset_disclosure_tracker,
    handler,
)
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard_give_up_9 import project
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard_names_a_file import (
    _assert_denied,
    _judge,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler, project)

_TEXT_ONLY = [
    "ls -l /proc/*/cwd | grep workspace",
    "ls -l /proc/*/cwd | cat",
    "ls -l /proc/*/cwd | sort",
    "ls -l /proc/*/cwd | wc -l",
    "ls -l /proc/*/cwd | cut -c1-20",
    "ls -d /proc/*/cwd | grep workspace",
    "readlink /proc/*/cwd",
    "readlink /proc/*/cwd | grep workspace",
    "ls -l /proc/*/cwd 2>&1 | grep workspace | sort -u | head -n 5",
    "ls -l /proc/*/cwd | grep workspace; echo done",
    "bash -c 'ls -l /proc/*/cwd | grep workspace'",
    "ls @A@ | wc -l",
    "ls @A@ | grep --color=never --count DETAIL",
    "ls -l @DIR@/* | grep DETAIL",
    "stat @A@ | grep Size > out.txt",
]

_MAY_BECOME_A_READ = [
    "ls @A@ | grep DETAIL | xargs cat",
    "ls @A@ | sort | sh",
    "ls @A@ | cat | while read f; do cat $f; done",
    "ls @A@ | { cat; } | sh",
    "ls @A@ | (sort) | sh",
    "(ls @A@ | sort) | sh",
    "for f in a; do ls @A@ | sort; done | sh",
    "x=$(ls @A@ | sort); echo $x",
    "source <(ls @A@ | sort)",
    "bash -c 'ls @A@ | sort' | sh",
    "ls @A@ | sort > >(sh)",
    "ls @A@ | wc --files0-from=-",
    "ls @A@ | sort --files0-from -",
    "ls @A@ | sort --compress-program=sh",
    "ls @A@ | wc --f=-",
    "ls @A@ | sort --co sh",
    "ls @A@ | tee run.sh",
    "ls @A@ | $FILTER",
    "ls @DIR@ | cat @A@",
    "cat @A@ | wc -l",
]


@pytest.mark.parametrize("command", _TEXT_ONLY)
def test_names_that_only_reach_text_filters_are_allowed(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    decision, said = _judge(handler, project, command)
    assert decision == Decision.ALLOW, said
    assert "could NOT" not in said


@pytest.mark.parametrize("command", _MAY_BECOME_A_READ)
def test_names_that_can_be_read_or_run_stay_denied(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    _assert_denied(handler, project, command)
