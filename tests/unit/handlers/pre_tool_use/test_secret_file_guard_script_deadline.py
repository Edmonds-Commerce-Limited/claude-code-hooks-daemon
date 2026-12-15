"""GitHub #516: a Write or Edit whose scan cannot finish is allowed, with a warning.

The guard's threat model is accidental misuse, not a hostile model, so a scan
that gives up (its deadline passed, a size limit, text it could not read, an
internal error) never blocks the write: it is allowed and the agent is told
what was not judged. For a script the warning also says that its content is not
judged again when it runs. The deadline is simulated by setting it in the past.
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
from claude_code_hooks_daemon.utils.resolution_failure import (
    LinkUnresolvedError,
    ResolutionFailedError,
    UncertainReadRootError,
    UnscannedWordError,
)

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
_NOT_FULLY_JUDGED = "could NOT fully judge"
_NOT_JUDGED_AT_RUN = "not judged again when it runs"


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
    """Every way the scan can give up allows the write and says what was not judged."""

    def test_the_script_is_allowed_silently_when_judged_in_full(self, tmp_path: Path) -> None:
        decision, text, _rule = _verdict(_write(tmp_path / "ok.bash", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
        assert _NOT_FULLY_JUDGED not in text

    def test_a_passed_deadline_allows_the_write_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, text, rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
        assert rule is None
        assert _NOT_FULLY_JUDGED in text
        assert "the scan deadline passed" in text

    def test_the_script_warning_says_the_content_is_not_judged_when_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        _decision, text, _rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert "this script" in text
        assert _NOT_JUDGED_AT_RUN in text

    def test_a_passed_deadline_allows_an_edit_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, text, rule = _verdict(_edit(tmp_path / "b.sh", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
        assert rule is None
        assert _NOT_JUDGED_AT_RUN in text

    def test_a_shebang_script_without_an_extension_is_warned_about_as_a_script(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, text, _rule = _verdict(_write(tmp_path / "run", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
        assert _NOT_JUDGED_AT_RUN in text

    @pytest.mark.parametrize(
        ("raised", "named"),
        [
            (TimeoutError("synthetic deadline"), "the scan deadline passed"),
            (shell_expansion.TooManyToEnumerateError("synthetic cap"), "a size limit"),
            (RuntimeError("synthetic failure"), "an internal error (RuntimeError)"),
        ],
    )
    def test_every_give_up_on_a_script_allows_with_a_warning(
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
        assert decision == Decision.ALLOW, text
        assert rule is None
        assert named in text
        assert _NOT_JUDGED_AT_RUN in text

    def test_unreadable_brace_quoting_on_a_script_warns_it_was_not_parsed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def give_up(*_args: object, **_kwargs: object) -> None:
            raise shell_expansion.UnresolvableBraceQuotingError("synthetic")

        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
        decision, text, rule = _verdict(_write(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
        assert rule is None
        assert "could not be parsed" in text

    def test_an_internal_error_on_a_non_script_write_warns_in_file_wording(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def give_up(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("synthetic failure")

        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
        decision, text, rule = _verdict(_write(tmp_path / "notes.txt", "plain text\n"))
        assert decision == Decision.ALLOW, text
        assert rule is None
        assert _NOT_FULLY_JUDGED in text
        assert "this script" not in text
        assert "this file's path" in text
        assert "an internal error (RuntimeError)" in text

    @pytest.mark.parametrize(
        "raised",
        [
            UnscannedWordError("word", "synthetic"),
            LinkUnresolvedError("word", "synthetic"),
            UncertainReadRootError("word", "synthetic"),
            ResolutionFailedError("synthetic"),
            shell_expansion.SpanNestingTooDeepError("synthetic"),
        ],
        ids=lambda exc: type(exc).__name__,
    )
    @pytest.mark.parametrize("make_call", [_write, _edit], ids=["write", "edit"])
    def test_a_word_the_scan_could_not_place_warns_on_a_script(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        raised: Exception,
        make_call: Any,
    ) -> None:
        def give_up(*_args: object, **_kwargs: object) -> None:
            raise raised

        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
        decision, text, rule = _verdict(make_call(tmp_path / "b.bash", _BENIGN_SCRIPT))
        assert decision == Decision.ALLOW, text
        assert rule is None
        assert _NOT_FULLY_JUDGED in text
        assert _NOT_JUDGED_AT_RUN in text

    def test_a_word_the_scan_could_not_place_warns_on_a_non_script_write(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def give_up(*_args: object, **_kwargs: object) -> None:
            raise ResolutionFailedError("synthetic")

        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
        decision, text, rule = _verdict(_write(tmp_path / "notes.txt", "plain text\n"))
        assert decision == Decision.ALLOW, text
        assert rule is None
        assert "this file's path" in text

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
