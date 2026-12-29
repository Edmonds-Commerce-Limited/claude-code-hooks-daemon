"""A script that cannot be read in full is still judged by the names in it.

The rule of these rows: what a Write or an Edit is refused for here, the full judgement refuses
as well. A script the full judgement allows is never refused because it could not be read in
full; it is allowed with the note.

``CAUSES`` raises each cause of a give-up at the one place where the scan is called, so those
rows show what follows a cause and not that a script reaches it. ``UNREAD`` is a real script
that cannot be read in full: nothing is replaced in the rows that use it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.resolution_failure import (
    ComputedGroupError,
    IncompleteScanWithCauseError,
    LinkUnresolvedError,
    PlacementRaisedError,
    ReadRootDeadlineError,
    ResolutionFailedError,
    UncertainReadRootError,
    UnscannedWithCauseError,
    UnscannedWordError,
)
from claude_code_hooks_daemon.utils.shell_expansion import (
    SpanNestingTooDeepError,
    TooManyToEnumerateError,
    UnresolvableBraceQuotingError,
)

_PROTECTED = "id_" + "rsa"
_PLAIN = "notes.txt"
_TOP = "#!/usr/bin/env bash\nset -euo pipefail\n"
#: A quote and a brace in an expansion, and a group below it: not read with certainty.
UNREAD = _TOP + "name=\"${1/'{'/x}\"\nawk '{ print $1 }' list.txt\n"
_NOTE = "could NOT fully judge"
_NAMES_CHECKED = "written out in the text this call puts in were still judged"

CAUSES = [
    UnscannedWordError("word", "synthetic"),
    UnscannedWithCauseError("word", "synthetic", "synthetic"),
    ComputedGroupError("word", "synthetic", "synthetic"),
    LinkUnresolvedError("word", "synthetic"),
    ReadRootDeadlineError("word", "synthetic"),
    UncertainReadRootError("word", "synthetic"),
    IncompleteScanWithCauseError("synthetic", "synthetic"),
    PlacementRaisedError("synthetic"),
    ResolutionFailedError("synthetic"),
    SpanNestingTooDeepError("synthetic"),
    UnresolvableBraceQuotingError("synthetic"),
    TimeoutError("synthetic"),
    TooManyToEnumerateError("synthetic"),
    RuntimeError("synthetic"),
]
READS = {
    # Refused today by the look at the plain words.
    "cat": "cat {name}\n",
    # Refused today by the look at the plain words.
    "input redirect": "while read -r line; do echo x; done < {name}\n",
    "behind a file test": "if [ -f {name} ]; then\n  cat {name}\nfi\n",
}
#: Each names the protected file and reads nothing from it, or reads a folder that holds it.
HARMLESS = {
    "only a file test": "if [ -f {name} ]; then\n  echo there\nfi\n",
    "the text of a search": "grep -n '{name}' list.txt\n",
    "compared as an ending": 'if [[ "$1" == *{name} ]]; then\n  echo x\nfi\n',
    "a search of the folder": "grep -rn word .\n",
    "a copy of the folder": "cp -r . ../copy\n",
    "a packed folder": "tar -cf ../all.tar .\n",
}
#: Refused in full, and kept as a doubt here: each needs a reading this script did not get.
DOUBTS = {
    "quotes in the name": "cat {head}''{tail}\n",
    "an escape in the name": "cat {head}\\{tail}\n",
    "a star only the index answers": "cat *\n",
}
#: Refused in full as well: the name stands in it as a word, or a group spells it out.
#: The simple reader of groups comes before the one that gives up, so it finds the group here too.
NAMED = {
    # Refused today by the look at the plain words.
    "a comment": "# see {name}\ntrue\n",
    # Refused today by the look at the plain words.
    "a printed text": "echo {name}\n",
    # Refused today by the look at the plain words.
    "compared as a whole name": 'if [[ "$1" == {name} ]]; then\n  echo x\nfi\n',
    # Refused today by the simple reader of groups.
    "a brace group": "cat {head}{{tail},x}\n",
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    root.mkdir()
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / _PLAIN).write_bytes(b"DUMMY\n")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _filled(line: str, name: str) -> str:
    """``line`` with ``name`` in it, whole or in the two parts the line asks for."""
    filled = line.replace("{name}", name)
    return filled.replace("{head}", name[:3]).replace("{tail}", name[3:])


def _call(root: Path, tool: str, script: str, name: str = "run.sh") -> dict[str, Any]:
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    fields: dict[str, Any] = {"file_path": str(target), "content": script}
    if tool == "Edit":
        target.write_text(_TOP + "true\n", encoding="utf-8")
        fields = {"file_path": str(target), "old_string": "true\n", "new_string": script}
    return {"tool_name": tool, "tool_input": fields, "cwd": str(root)}


def _verdict(hook_input: dict[str, Any]) -> tuple[Decision, str]:
    """The decision on one call, and every text the agent sees."""
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, f"{result.reason or ''}{' '.join(result.context or [])}"


def _give_up_for(monkeypatch: pytest.MonkeyPatch, cause: Exception) -> None:
    def give_up(*_args: object, **_kwargs: object) -> None:
        raise cause

    monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("cause", CAUSES, ids=lambda exc: type(exc).__name__)
class TestEveryCauseOfAGiveUp:
    def test_a_read_by_name_is_refused(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, tool: str, cause: Exception
    ) -> None:
        _give_up_for(monkeypatch, cause)
        decision, text = _verdict(_call(project, tool, f"cat {_PROTECTED}\n"))
        assert decision == Decision.DENY, text

    def test_a_read_of_a_plain_file_is_allowed_with_the_note(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, tool: str, cause: Exception
    ) -> None:
        _give_up_for(monkeypatch, cause)
        decision, text = _verdict(_call(project, tool, f"cat {_PLAIN}\n"))
        assert decision == Decision.ALLOW
        assert _NOTE in text
        assert _NAMES_CHECKED in text


@pytest.mark.parametrize("tool", ["Write", "Edit"])
class TestAScriptThatCannotBeReadInFull:
    @pytest.mark.parametrize("read", READS)
    def test_a_read_by_name_is_refused(self, project: Path, tool: str, read: str) -> None:
        line = READS[read].replace("{name}", _PROTECTED)
        decision, text = _verdict(_call(project, tool, UNREAD + line))
        assert decision == Decision.DENY, text

    @pytest.mark.parametrize("read", READS)
    def test_the_same_with_a_plain_file_is_allowed_with_the_note(
        self, project: Path, tool: str, read: str
    ) -> None:
        line = READS[read].replace("{name}", _PLAIN)
        decision, text = _verdict(_call(project, tool, UNREAD + line))
        assert decision == Decision.ALLOW
        assert _NOTE in text

    @pytest.mark.parametrize("line", HARMLESS)
    def test_what_the_full_judgement_allows_is_allowed_with_the_note(
        self, project: Path, tool: str, line: str
    ) -> None:
        script = HARMLESS[line].replace("{name}", _PROTECTED)
        assert _verdict(_call(project, tool, _TOP + script)) == (Decision.ALLOW, "")
        decision, text = _verdict(_call(project, tool, UNREAD + script))
        assert decision == Decision.ALLOW, text
        assert _NOTE in text

    @pytest.mark.parametrize("line", NAMED)
    def test_what_the_full_judgement_refuses_is_refused(
        self, project: Path, tool: str, line: str
    ) -> None:
        script = _filled(NAMED[line], _PROTECTED)
        assert _verdict(_call(project, tool, _TOP + script))[0] == Decision.DENY
        assert _verdict(_call(project, tool, UNREAD + script))[0] == Decision.DENY
        plain = _filled(NAMED[line], _PLAIN)
        assert _verdict(_call(project, tool, _TOP + plain)) == (Decision.ALLOW, "")
        decision, text = _verdict(_call(project, tool, UNREAD + plain))
        assert decision == Decision.ALLOW
        assert _NOTE in text

    @pytest.mark.parametrize("line", DOUBTS)
    def test_what_needs_the_full_reading_keeps_the_note(
        self, project: Path, tool: str, line: str
    ) -> None:
        script = _filled(DOUBTS[line], _PROTECTED)
        assert _verdict(_call(project, tool, _TOP + script))[0] == Decision.DENY
        decision, text = _verdict(_call(project, tool, UNREAD + script))
        assert decision == Decision.ALLOW, text
        assert _NOTE in text


def test_an_edit_beside_a_read_that_stood_there_is_allowed(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = project / "run.sh"
    target.write_text(UNREAD + f"cat {_PROTECTED}\ntrue\n", encoding="utf-8")
    _give_up_for(monkeypatch, UnresolvableBraceQuotingError("synthetic"))
    fields = {"file_path": str(target), "old_string": "true\n", "new_string": "echo done\n"}
    hook_input = {"tool_name": "Edit", "tool_input": fields, "cwd": str(project)}
    decision, text = _verdict(hook_input)
    assert decision == Decision.ALLOW, text
    assert _NOTE in text


def test_an_edit_that_only_takes_quotes_out_of_a_name_is_allowed(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In full it counts as a line that stood there already, so it is no new read."""
    target = project / "run.sh"
    target.write_text(_TOP + f"cat {_PROTECTED[:3]}''{_PROTECTED[3:]}\n", encoding="utf-8")
    fields = {
        "file_path": str(target),
        "old_string": f"''{_PROTECTED[3:]}",
        "new_string": _PROTECTED[3:],
    }
    hook_input = {"tool_name": "Edit", "tool_input": fields, "cwd": str(project)}
    assert _verdict(hook_input) == (Decision.ALLOW, "")
    _give_up_for(monkeypatch, RuntimeError("synthetic"))
    decision, text = _verdict(hook_input)
    assert decision == Decision.ALLOW, text
    assert _NOTE in text


def test_an_edit_that_completes_a_name_keeps_the_note(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused in full: only the whole line shows the name, and the edit puts in a part."""
    target = project / "run.sh"
    target.write_text(_TOP + f"cat {_PROTECTED[:2]}_notes\n", encoding="utf-8")
    fields = {
        "file_path": str(target),
        "old_string": "_notes",
        "new_string": _PROTECTED[2:],
    }
    hook_input = {"tool_name": "Edit", "tool_input": fields, "cwd": str(project)}
    assert _verdict(hook_input)[0] == Decision.DENY
    _give_up_for(monkeypatch, RuntimeError("synthetic"))
    decision, text = _verdict(hook_input)
    assert decision == Decision.ALLOW, text
    assert _NOTE in text


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("run.bash", "cat {name}\n"),
        ("run", "#!/bin/sh\ncat {name}\n"),
        ("Makefile", "all:\n\tcat {name}\n"),
        (".github/workflows/x.yml", "steps:\n  - run: cat {name}\n"),
    ],
)
def test_every_file_a_shell_reads_is_judged_by_name(
    project: Path, monkeypatch: pytest.MonkeyPatch, name: str, script: str
) -> None:
    _give_up_for(monkeypatch, RuntimeError("synthetic"))
    protected = _call(project, "Write", script.replace("{name}", _PROTECTED), name)
    assert _verdict(protected)[0] == Decision.DENY
    plain = _verdict(_call(project, "Write", script.replace("{name}", _PLAIN), name))
    assert plain[0] == Decision.ALLOW
    assert _NOTE in plain[1]


@pytest.mark.parametrize("name", ["notes.txt", "run.py"])
def test_a_file_no_shell_reads_keeps_the_note(
    project: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _give_up_for(monkeypatch, RuntimeError("synthetic"))
    script = f"print(open('{_PROTECTED}').read())\n"
    decision, text = _verdict(_call(project, "Write", script, name))
    assert decision == Decision.ALLOW, text
    assert _NOTE in text
    assert _NAMES_CHECKED not in text


def test_a_preparing_function_that_fails_leaves_the_note(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_text: str) -> str:
        raise RuntimeError("synthetic")

    monkeypatch.setattr(guard_module, "text_blanked", fail)
    decision, text = _verdict(_call(project, "Write", f"cat {_PROTECTED}\n"))
    assert decision == Decision.ALLOW, text
    assert _NOTE in text
    assert _NAMES_CHECKED not in text


@pytest.mark.parametrize("second", [TimeoutError("synthetic"), RuntimeError("synthetic")])
def test_a_second_failure_ends_in_the_note(
    project: Path, monkeypatch: pytest.MonkeyPatch, second: Exception
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise second

    _give_up_for(monkeypatch, TimeoutError("synthetic"))
    monkeypatch.setattr(SecretFileGuardHandler, "_script_content_mention", fail)
    decision, text = _verdict(_call(project, "Write", f"cat {_PROTECTED}\n"))
    assert decision == Decision.ALLOW, text
    assert _NOTE in text
    assert _NAMES_CHECKED not in text
