"""A corpus of read commands and the read guard's decision for each, in every fixture state.

Run as ``python -m tests.unit.handlers.pre_tool_use.read_guard_corpus`` to print the decision
table for whichever source tree is first on ``PYTHONPATH``: the same table is how a release
is compared with the one before it.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Final
from unittest import mock

from tests.indexed_project import index_project

from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.utils import protected_file_index

PLAN: Final[str] = "CLAUDE/Plan/00001-topic"
_ARTEFACT: Final[str] = "topic-opus-security-DETAIL.md"
_UNSET_VARIABLES: Final[tuple[str, ...]] = ("UNSET", "X", "D", "N", "LOGDIR")

#: (command, is a glob under a directory nothing in the command pins).
#: ``{plan}``, ``{root}``, ``{docs}`` name the fixture project's folders.
UNKNOWN_DIRECTORY_GLOBS: Final[tuple[str, ...]] = (
    'cat "$HOME"/notes/*.md',
    "cat $HOME/notes/*.md",
    "cat $UNSET/*",
    "cat $QDIR/*",
    "cat $X*.log",
    "cat $X/*.md",
    "cat $X/*",
    "cat $X/*.log",
    "cat $X/*.[lm]*",
    "cat $D/*.log",
    "cat $D/[ab]*.log",
    "cat $D/$N*.log",
    "cat ${LOGDIR}/x*.json",
    "P=$(pwd) && cat $P/*",
)

#: Commands with no glob under an unknown directory: v3.80.15's decision stands unchanged.
OTHER_COMMANDS: Final[tuple[str, ...]] = (
    "cat $D/{a,b}.log",
    "cat ${X}.log",
    "cat {plan}/topic-opus-security-DETAIL.md",
    "cat {plan}/*-DETAIL.md",
    "cat {plan}/*",
    "cat docs/*.md",
)

#: Variable-value cases: a variable the command sets is judged by its value.
VARIABLE_VALUE_COMMANDS: Final[tuple[str, ...]] = (
    "P={plan}; cat $P/*",
    "P={plan} && cat $P/*",
    "cd {root} && P={plan}; cat $P/*",
    'P={plan}; cat "$P"/*',
    "P={plan}; cat ${P}/*",
    "D={docs}; cat $D/*",
    "D={docs} && cat $D/*.md",
)

CORPUS: Final[tuple[str, ...]] = UNKNOWN_DIRECTORY_GLOBS + OTHER_COMMANDS + VARIABLE_VALUE_COMMANDS
STATES: Final[tuple[tuple[bool, bool], ...]] = (
    (True, True),
    (True, False),
    (False, True),
    (False, False),
)


def decide(command: str, *, artefact: bool, indexed: bool) -> tuple[str, str]:
    """The guard's (decision, advisory text) for ``command`` in a project in this state.

    ``artefact``: the project holds a protected file. ``indexed``: its index is available.
    The advisory text is empty when there is none.
    """
    with tempfile.TemporaryDirectory() as raw_root, tempfile.TemporaryDirectory() as raw_out:
        root, outside = Path(raw_root), Path(raw_out)
        (root / "docs").mkdir()
        (root / "docs" / "guide.md").write_text("ok")
        if artefact:
            (root / PLAN).mkdir(parents=True)
            (root / PLAN / _ARTEFACT).write_text("raw")
        (outside / "a-opus-security-DETAIL.md").write_text("raw")
        text = (
            command.replace("{plan}", str(root / PLAN))
            .replace("{root}", str(root))
            .replace("{docs}", str(root / "docs"))
        )
        environment = {"QDIR": str(outside)}
        protected_file_index.reset_index_cache()
        handler = guard.QuarantineArtefactReadGuardHandler()
        with (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(guard, "resolve_project_root", lambda: root if indexed else None),
        ):
            for name in _UNSET_VARIABLES:
                os.environ.pop(name, None)
            if indexed:
                index_project(root, handler._effective_globs())
            result = handler.handle(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "corpus",
                    "tool_name": "Bash",
                    "tool_input": {"command": text},
                    "cwd": str(root),
                }
            )
        protected_file_index.reset_index_cache()
    return str(result.decision), " ".join(result.context or [])


def main() -> None:
    """Print the decision table: one row per command and state."""
    print("module:", guard.__file__)
    for command in CORPUS:
        for artefact, indexed in STATES:
            decision, advisory = decide(command, artefact=artefact, indexed=indexed)
            print(f"{command!r}: ({artefact}, {indexed}): ({decision!r}, {bool(advisory)}),")


if __name__ == "__main__":
    main()
