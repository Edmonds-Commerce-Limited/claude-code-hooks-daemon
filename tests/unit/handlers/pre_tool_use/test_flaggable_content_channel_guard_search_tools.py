"""FlaggableContentChannelGuardHandler judges the Grep tool too (Plan 00650 Task 2.3).

In Code Mode a script calls ``Grep`` directly. ``Grep`` is ripgrep: it prints
the content of matching lines (or, in ``files_with_matches``/``count`` mode,
answers whether a file holds the pattern, which is still a content oracle), so
it is judged exactly as the Bash rule judges ``rg -e PATTERN -g GLOB -- PATH``.
``Glob`` lists file NAMES only, never content, so it is left alone, as
``ls``/``find`` are on the Bash side.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.unknown_verdict_asserts import assert_unknown_verdict

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use import (
    flaggable_content_channel_guard as guard_module,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.flaggable_content_channel_guard import (
    FlaggableContentChannelGuardHandler,
)

_ROOT = "/repo"
_FLAGGED_GLOB = "tests/fixtures/cyber-flag/**"
_GUARD = "flaggable_content_channel_guard"


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture
def handler(monkeypatch: pytest.MonkeyPatch) -> FlaggableContentChannelGuardHandler:
    monkeypatch.setattr(guard_module, "resolve_project_root", lambda: _ROOT)
    instance = FlaggableContentChannelGuardHandler()
    instance._flaggable_path_globs = [_FLAGGED_GLOB, "*.rules"]
    return instance


def _call(tool: str, tool_input: dict[str, Any], cwd: str | None = _ROOT) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "tool_name": tool,
        "tool_input": tool_input,
    }
    if cwd is not None:
        payload["cwd"] = cwd
    return payload


class TestGrepNamingTheFlaggedDirectory:
    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "x", "path": "tests/fixtures/cyber-flag/a.txt"},
            {"pattern": "x", "path": "/repo/tests/fixtures/cyber-flag/a.txt"},
            {"pattern": "x", "path": "tests/fixtures/cyber-flag"},
            {"pattern": "x", "file_path": "tests/fixtures/cyber-flag/a.txt"},
            {"pattern": "x", "path": "firewall/edge.rules", "output_mode": "count"},
        ],
    )
    def test_denied_as_a_content_search(
        self, handler: FlaggableContentChannelGuardHandler, tool_input: dict[str, Any]
    ) -> None:
        hook_input = _call("Grep", tool_input)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert RuleID.FLAGGABLE_CONTENT_CHANNEL in (result.reason or "")


class TestGrepWhoseRootReachesTheFlaggedDirectory:
    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "x"},
            {"pattern": "x", "path": "."},
            {"pattern": "x", "path": "tests"},
            {"pattern": "x", "path": "/repo"},
            {"pattern": "x", "glob": "**/*.txt"},
            {"pattern": "x", "path": "tests", "glob": "fixtures/cyber-flag/**"},
            {"pattern": "x", "glob": "!other/**"},
            # A positive filter cannot be proven to miss the flagged files: the flaggable
            # glob covers every file under the directory, `*.py` included.
            {"pattern": "x", "glob": "*.py"},
            # `type` filters by extension the same way; Bash `rg -t py foo` is judged alike.
            {"pattern": "x", "type": "py"},
            # ripgrep anchors a `-g` glob at its working directory, not the search root, so
            # `!cyber-flag/**` under `tests/fixtures` excludes nothing (probed on rg 14).
            {"pattern": "x", "path": "tests/fixtures", "glob": "!cyber-flag/**"},
            # Fail closed: a cwd-anchored exclusion under a narrower root is not trusted
            # either, because the Grep tool's working directory is not documented.
            {"pattern": "x", "path": "tests", "glob": "!tests/fixtures/cyber-flag/**"},
        ],
    )
    def test_denied(
        self, handler: FlaggableContentChannelGuardHandler, tool_input: dict[str, Any]
    ) -> None:
        hook_input = _call("Grep", tool_input, cwd=_ROOT)
        # The unanchored "*.rules" glob reaches every search; judge the directory glob alone.
        handler._flaggable_path_globs = [_FLAGGED_GLOB]
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    @pytest.mark.parametrize(
        ("tool_input", "cwd"),
        [
            ({"pattern": "x"}, _ROOT),
            ({"pattern": "x", "path": "tests"}, _ROOT),
            ({"pattern": "x"}, "/repo/tests"),
            ({"pattern": "x", "type": "py"}, _ROOT),
            ({"pattern": "x", "path": "/repo/tests/fixtures"}, "/repo/src"),
        ],
    )
    def test_deny_names_a_grep_glob_that_really_gets_through(
        self,
        handler: FlaggableContentChannelGuardHandler,
        tool_input: dict[str, Any],
        cwd: str,
    ) -> None:
        handler._flaggable_path_globs = [_FLAGGED_GLOB]
        reason = handler.handle(_call("Grep", tool_input, cwd=cwd)).reason or ""
        suggested = "!**/cyber-flag/**"
        assert f'`glob: "{suggested}"`' in reason
        assert "`path`" in reason
        retried = _call("Grep", {**tool_input, "glob": suggested}, cwd=cwd)
        assert handler.matches(retried) is False

    def test_root_inside_the_flagged_directory_says_so(
        self, handler: FlaggableContentChannelGuardHandler
    ) -> None:
        handler._flaggable_path_globs = [_FLAGGED_GLOB]
        hook_input = _call("Grep", {"pattern": "x"}, cwd="/repo/tests/fixtures/cyber-flag")
        assert "inside the flagged directory" in (handler.handle(hook_input).reason or "")


class TestGrepMatchesTheBashRgVerdict:
    @pytest.mark.parametrize(
        ("tool_input", "command"),
        [
            ({"pattern": "foo", "path": "tests"}, "rg foo tests"),
            ({"pattern": "foo", "path": "src"}, "rg foo src"),
            ({"pattern": "foo"}, "rg foo"),
            ({"pattern": "foo", "type": "py"}, "rg -t py foo"),
            ({"pattern": "foo", "glob": "!**/cyber-flag/**"}, "rg foo -g '!**/cyber-flag/**'"),
        ],
    )
    def test_same_verdict(
        self, handler: FlaggableContentChannelGuardHandler, tool_input: dict[str, Any], command: str
    ) -> None:
        handler._flaggable_path_globs = [_FLAGGED_GLOB]
        bash = _call("Bash", {"command": command})
        assert handler.matches(_call("Grep", tool_input)) is handler.matches(bash)


class TestGrepThatCannotReachTheFlaggedDirectory:
    @pytest.mark.parametrize(
        ("tool_input", "cwd"),
        [
            ({"pattern": "x", "path": "src"}, _ROOT),
            ({"pattern": "x", "path": "src", "glob": "**/*.py"}, _ROOT),
            ({"pattern": "x"}, "/repo/src"),
            ({"pattern": "x", "glob": "!tests/fixtures/cyber-flag/**"}, _ROOT),
            ({"pattern": "x", "path": ".", "glob": "!tests/fixtures/cyber-flag/**"}, _ROOT),
            ({"pattern": "x", "path": "/var/log"}, _ROOT),
            ({"pattern": "x", "glob": "!**/cyber-flag/**"}, _ROOT),
            ({"pattern": "x", "glob": "!cyber-flag"}, _ROOT),
            ({"pattern": "x", "path": "tests", "glob": "!**/cyber-flag/**"}, _ROOT),
            ({"pattern": "x", "path": "tests/fixtures", "glob": "!cyber-flag"}, _ROOT),
            ({"pattern": "x", "type": "py", "glob": "!**/cyber-flag/**"}, _ROOT),
            ({"pattern": "x", "glob": "!**/fixtures/**"}, _ROOT),
        ],
    )
    def test_allowed(
        self,
        handler: FlaggableContentChannelGuardHandler,
        tool_input: dict[str, Any],
        cwd: str,
    ) -> None:
        handler._flaggable_path_globs = [_FLAGGED_GLOB]
        assert handler.matches(_call("Grep", tool_input, cwd=cwd)) is False


class TestGrepWithNoPathAndNoCwd:
    def test_allowed_with_an_advisory(
        self, handler: FlaggableContentChannelGuardHandler, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No path and no cwd: the root cannot be placed, the same unknown as a Bash ``rg x``."""
        handler._flaggable_path_globs = [_FLAGGED_GLOB]
        hook_input = _call("Grep", {"pattern": "x"}, cwd=None)
        assert handler.matches(hook_input) is True
        assert_unknown_verdict(handler.handle(hook_input), caplog, _GUARD, "could not be placed")


class TestGlobListsNamesOnly:
    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "tests/fixtures/cyber-flag/**"},
            {"pattern": "**/*", "path": "tests/fixtures/cyber-flag"},
            {"pattern": "**/*.rules"},
            {"pattern": "**/*.txt"},
        ],
    )
    def test_never_judged(
        self, handler: FlaggableContentChannelGuardHandler, tool_input: dict[str, Any]
    ) -> None:
        assert handler.matches(_call("Glob", tool_input)) is False


class TestInertWithoutGlobs:
    def test_grep_is_not_judged_when_nothing_is_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(guard_module, "resolve_project_root", lambda: _ROOT)
        instance = FlaggableContentChannelGuardHandler()
        assert instance.matches(_call("Grep", {"pattern": "x"})) is False

    def test_malformed_grep_input_is_not_judged(
        self, handler: FlaggableContentChannelGuardHandler
    ) -> None:
        hook_input = _call("Grep", {})
        hook_input["tool_input"] = "tests/fixtures/cyber-flag"
        assert handler.matches(hook_input) is False


class TestAcceptanceTestsCoverTheSearchTools:
    def test_a_grep_deny_and_a_glob_allow_are_declared(
        self, handler: FlaggableContentChannelGuardHandler
    ) -> None:
        declared = {
            (test.tool_payload.tool_name, test.expected_decision)
            for test in handler.get_acceptance_tests()
            if test.tool_payload is not None
        }
        assert ("Grep", Decision.DENY) in declared
        assert ("Glob", Decision.ALLOW) in declared
