"""GitHub #516: every call the secret guard COULD NOT JUDGE is allowed with a warning.

The guard's threat model is accidental misuse, not a hostile model. A call it
could not judge (a word it could not place, a link it could not follow, a
deadline, a file it could not open) is allowed and the agent is told what was
not judged. Only a real match denies; that half is pinned by the guard's other
test files. Every call here is plainly benign: each outcome is forced by making
the function that yields it raise or return it, so the tests pin the verdict
each outcome maps to.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils import shell_expansion
from claude_code_hooks_daemon.utils.resolution_failure import (
    LinkUnresolvedError,
    ProcessViewRefusedError,
    ResolutionFailedError,
    UncertainReadRootError,
    UnscannedWordError,
)
from claude_code_hooks_daemon.utils.stdin_file_redirects import StdinFileRedirect

_NOT_FULLY_JUDGED = "could NOT fully judge"
_NOT_JUDGED_AT_RUN = "not judged again when it runs"
_SCRIPT = "#!/usr/bin/env bash\necho hello\n"

#: Each way the scan can end without a verdict, with the words the warning must carry.
_FAILURES: list[tuple[Exception, str]] = [
    (UnscannedWordError("rel/word", "synthetic"), "rel/word"),
    (LinkUnresolvedError("link/word", "synthetic"), "link/word"),
    (UncertainReadRootError("root/word", "synthetic"), "root/word"),
    (ResolutionFailedError("synthetic"), "could not be placed"),
    (shell_expansion.SpanNestingTooDeepError("synthetic"), "nest"),
    (TimeoutError("synthetic"), "deadline"),
]
_IDS = ["unscanned", "link", "read-root", "resolution", "nesting", "timeout"]


def _bash(cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": "echo hello"}, "cwd": str(cwd)}


def _read(cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Read", "tool_input": {"file_path": "notes.txt"}, "cwd": str(cwd)}


def _write(cwd: Path) -> dict[str, Any]:
    return {
        "tool_name": "Write",
        "tool_input": {"file_path": str(cwd / "b.bash"), "content": _SCRIPT},
        "cwd": str(cwd),
    }


def _raising(error: Exception) -> Any:
    def give_up(*_args: object, **_kwargs: object) -> None:
        raise error

    return give_up


def _handle(hook_input: dict[str, Any]) -> GatingResult:
    handler = SecretFileGuardHandler()
    assert handler.matches(hook_input) is True
    return handler.handle(hook_input)


def _warning(result: GatingResult) -> str:
    """The advisory text of an ALLOW that carries one."""
    assert result.decision == Decision.ALLOW, result.reason
    assert result.context
    assert _NOT_FULLY_JUDGED in result.context[0]
    return result.context[0]


class TestBashThatCouldNotBeJudgedWarns:
    @pytest.mark.parametrize(("error", "named"), _FAILURES, ids=_IDS)
    def test_a_scan_that_raised_allows_with_a_warning(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        named: str,
    ) -> None:
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(error))
        assert named in _warning(_handle(_bash(tmp_path)))

    def test_a_literal_recheck_that_ran_out_of_time_allows_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(TimeoutError("a")))
        monkeypatch.setattr(sfm, "find_protected_mention_strict", _raising(TimeoutError("b")))
        assert "re-check" in _warning(_handle(_bash(tmp_path)))

    def test_a_literal_recheck_that_could_not_place_a_word_allows_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(TimeoutError("a")))
        monkeypatch.setattr(
            sfm, "find_protected_mention_strict", _raising(ResolutionFailedError("b"))
        )
        _warning(_handle(_bash(tmp_path)))

    def test_a_passed_scan_deadline_allows_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        _warning(_handle(_bash(tmp_path)))

    def test_an_evaluation_that_returned_after_its_deadline_allows_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", lambda *_a, **_k: None)
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        assert "time" in _warning(_handle(_bash(tmp_path)))

    def test_a_process_own_view_finding_allows_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            SecretFileGuardHandler,
            "_judge_bash",
            lambda *_a, **_k: (sfm.PROCESS_VIEW_PATTERN, "word", "bash"),
        )
        text = _warning(_handle(_bash(tmp_path)))
        assert "process" in text
        assert "descriptors" in text

    def test_a_stdin_file_that_could_not_be_read_is_an_advisory_finding(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            SecretFileGuardHandler, "_read_stdin_file", staticmethod(lambda _candidates: None)
        )
        found = SecretFileGuardHandler()._stdin_file_finding(
            StdinFileRedirect("bash", "input.sh"),
            ("anything-protected-is-not-named-here",),
            str(tmp_path),
            (str(tmp_path),),
            stdin_depth=0,
        )
        assert found is not None
        assert found[2] == guard_module._ADVISORY_ROUTE
        assert "input.sh" in found[1]

    def test_a_stdin_file_named_by_an_expansion_is_an_advisory_finding(
        self, tmp_path: Path
    ) -> None:
        found = SecretFileGuardHandler()._stdin_file_finding(
            StdinFileRedirect("bash", None),
            ("anything-protected-is-not-named-here",),
            str(tmp_path),
            (str(tmp_path),),
            stdin_depth=0,
        )
        assert found is not None
        assert found[2] == guard_module._ADVISORY_ROUTE

    def test_an_unjudged_stdin_file_survives_to_the_verdict(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unjudged = ("<not-judged>", "a file fed to an interpreter", guard_module._ADVISORY_ROUTE)
        monkeypatch.setattr(
            SecretFileGuardHandler, "_interpreted_input_mention", lambda *_a, **_k: unjudged
        )
        assert "interpreter" in _warning(_handle(_bash(tmp_path)))


class TestReadThatCouldNotBeJudgedWarns:
    @pytest.mark.parametrize(("error", "_named"), _FAILURES, ids=_IDS)
    def test_a_scan_that_raised_allows_with_a_warning(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        _named: str,
    ) -> None:
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(error))
        _warning(_handle(_read(tmp_path)))

    def test_a_process_own_view_allows_with_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            guard_module, "refuse_process_view", _raising(ProcessViewRefusedError("v"))
        )
        assert "descriptors" in _warning(_handle(_read(tmp_path)))


class TestAuthoredScriptThatCouldNotBeJudgedWarns:
    @pytest.mark.parametrize(("error", "_named"), _FAILURES, ids=_IDS)
    def test_a_scan_that_raised_allows_with_a_warning(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        _named: str,
    ) -> None:
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(error))
        assert _NOT_JUDGED_AT_RUN in _warning(_handle(_write(tmp_path)))
