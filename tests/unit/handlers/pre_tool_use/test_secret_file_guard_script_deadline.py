"""GitHub #516: a script whose scan cannot finish is denied, never written unjudged.

The content of a script is not judged again when it runs, and the Bash route's
literal re-check never reads a Write or Edit. So a scan of authored script
content that gives up (its deadline passed, a size limit, text it could not
read, an internal error) has judged nothing, and the guard fails CLOSED.
The deadline is simulated by setting it in the past.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils import shell_expansion

#: The issue's benign tail: nothing in it reaches a protected file.
_BENIGN_SCRIPT = (
    "#!/usr/bin/env bash\n"
    "set -euo pipefail\n"
    "items=(one two three four five)\n"
    "count=0\n"
    'for item in "${items[@]}"; do\n'
    "  count=$((count + 1))\n"
    '  echo "item ${count}: ${item}"\n'
    "done\n"
)
_SCRIPT_RULE = "R-SECRET-SCRIPT-AUTHOR"


def _write(path: Path, content: str) -> dict[str, Any]:
    return {
        "tool_name": "Write",
        "tool_input": {"file_path": str(path), "content": content},
        "cwd": str(path.parent),
    }


def _edit(path: Path, new_string: str) -> dict[str, Any]:
    return {
        "tool_name": "Edit",
        "tool_input": {"file_path": str(path), "old_string": "x", "new_string": new_string},
        "cwd": str(path.parent),
    }


def _verdict(hook_input: dict[str, Any]) -> tuple[str, str, str | None]:
    """The decision on one call, every text the agent sees, and the rule id."""
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW, "", None
    result = handler.handle(hook_input)
    text = str(result.reason or "") + " ".join(result.context or [])
    return result.decision, text, result.rule


class TestAnAuthoredScriptWhoseScanGivesUp:
    """The script route fails closed on every way its scan can give up."""

    def test_the_script_is_allowed_when_judged_in_full(self, tmp_path: Path) -> None:
        decision, text, _rule = _verdict(_write(tmp_path / "ok.bash", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
        assert "could NOT fully judge" not in text

    def test_a_passed_deadline_denies_the_write(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, text, rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert decision == Decision.DENY, text
        assert rule == _SCRIPT_RULE
        assert "could NOT fully judge" not in text

    def test_the_deny_names_the_deadline_and_what_to_do(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        _decision, text, _rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert "the scan deadline passed" in text
        assert "smaller" in text
        assert "retry" in text.lower()
        assert "No protected pattern matched" not in text

    def test_a_passed_deadline_denies_an_edit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, text, rule = _verdict(_edit(tmp_path / "b.sh", _BENIGN_SCRIPT))
        assert decision == Decision.DENY, text
        assert rule == _SCRIPT_RULE

    def test_a_passed_deadline_denies_a_shebang_script_without_an_extension(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, text, _rule = _verdict(_write(tmp_path / "run", _BENIGN_SCRIPT))
        assert decision == Decision.DENY, text

    @pytest.mark.parametrize(
        ("raised", "named"),
        [
            (TimeoutError("synthetic deadline"), "the scan deadline passed"),
            (shell_expansion.TooManyToEnumerateError("synthetic cap"), "a size limit"),
            (RuntimeError("synthetic failure"), "an internal error (RuntimeError)"),
        ],
    )
    def test_every_give_up_on_a_script_denies(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        raised: Exception,
        named: str,
    ) -> None:
        def give_up(*_args: object, **_kwargs: object) -> None:
            raise raised

        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
        decision, text, rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert decision == Decision.DENY, text
        assert rule == _SCRIPT_RULE
        assert named in text

    def test_unreadable_brace_quoting_on_a_script_denies_as_not_parsed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def give_up(*_args: object, **_kwargs: object) -> None:
            raise shell_expansion.UnresolvableBraceQuotingError("synthetic")

        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
        decision, text, rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert decision == Decision.DENY, text
        assert rule == _SCRIPT_RULE
        assert "could not be parsed" in text

    def test_an_internal_error_on_a_non_script_write_denies_in_file_wording(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def give_up(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("synthetic failure")

        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
        decision, text, rule = _verdict(_write(tmp_path / "notes.txt", "plain text\n"))
        assert decision == Decision.DENY, text
        assert rule != _SCRIPT_RULE
        assert "this script" not in text
        assert "this file" in text
        assert "an internal error (RuntimeError)" in text

    def test_a_non_script_write_is_not_scanned_so_a_deadline_cannot_deny_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, text, _rule = _verdict(_write(tmp_path / "notes.txt", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text

    def test_with_nothing_protected_a_give_up_has_nothing_to_deny(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        monkeypatch.setattr(SecretFileGuardHandler, "_patterns", lambda _self: ())
        decision, text, _rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
