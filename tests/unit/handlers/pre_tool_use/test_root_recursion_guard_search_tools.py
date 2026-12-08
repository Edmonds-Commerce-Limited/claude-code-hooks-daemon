"""RootRecursionGuardHandler judges the Grep and Glob tools too (Plan 00650 Task 2.3).

In Claude Code's Code Mode a script calls ``Grep`` and ``Glob`` directly, so a
search rooted at ``/`` arrives as a tool call rather than a Bash command. Both
tools walk the tree below their ``path`` (the payload cwd when none is given),
so a catastrophic root there costs the same walk ``grep -r x /`` does.
"""

from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use import root_recursion_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.root_recursion_guard import (
    RootRecursionGuardHandler,
)

_PROJECT = "/workspace/project"


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture(autouse=True)
def _fixed_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """A HOME outside the project, so ``$HOME`` spelled out is a root."""
    monkeypatch.setenv("HOME", "/home/someone")
    monkeypatch.setattr(guard_module, "resolve_project_root", lambda: _PROJECT)


@pytest.fixture
def handler() -> RootRecursionGuardHandler:
    return RootRecursionGuardHandler()


def _call(tool: str, tool_input: dict[str, Any], cwd: str | None = _PROJECT) -> dict[str, Any]:
    payload: dict[str, Any] = {"tool_name": tool, "tool_input": tool_input}
    if cwd is not None:
        payload["cwd"] = cwd
    return payload


class TestGrepAtACatastrophicRoot:
    @pytest.mark.parametrize(
        "path",
        ["/", "/proc", "/sys", "/home", "/root", "~", "$HOME", "/home/someone", "//", "/home/"],
    )
    def test_denied(self, handler: RootRecursionGuardHandler, path: str) -> None:
        hook_input = _call("Grep", {"pattern": "needle", "path": path})
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert "BLOCKED" in (result.reason or "")

    def test_root_named_in_file_path_is_denied(self, handler: RootRecursionGuardHandler) -> None:
        hook_input = _call("Grep", {"pattern": "needle", "file_path": "/"})
        assert handler.matches(hook_input) is True

    def test_relative_path_climbing_to_the_root_is_denied(
        self, handler: RootRecursionGuardHandler
    ) -> None:
        hook_input = _call("Grep", {"pattern": "needle", "path": "../.."})
        assert handler.matches(hook_input) is True

    @pytest.mark.parametrize("path", ["/workspace/..", "/./", "//proc", "/tmp/../home", "///"])
    def test_an_absolute_path_is_normalised_before_judging(
        self, handler: RootRecursionGuardHandler, path: str
    ) -> None:
        assert handler.matches(_call("Grep", {"pattern": "needle", "path": path})) is True

    def test_every_output_mode_is_judged(self, handler: RootRecursionGuardHandler) -> None:
        for mode in ("content", "files_with_matches", "count"):
            hook_input = _call("Grep", {"pattern": "needle", "path": "/", "output_mode": mode})
            assert handler.matches(hook_input) is True


class TestGrepWithNoPath:
    def test_cwd_at_a_root_is_denied(self, handler: RootRecursionGuardHandler) -> None:
        assert handler.matches(_call("Grep", {"pattern": "needle"}, cwd="/")) is True

    def test_cwd_in_the_project_is_allowed(self, handler: RootRecursionGuardHandler) -> None:
        assert handler.matches(_call("Grep", {"pattern": "needle"})) is False

    def test_no_cwd_is_allowed(self, handler: RootRecursionGuardHandler) -> None:
        """No path and no cwd: there is no root to judge, so nothing is known to be wrong."""
        assert handler.matches(_call("Grep", {"pattern": "needle"}, cwd=None)) is False


class TestGrepScopedToTheProject:
    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "needle", "path": "src"},
            {"pattern": "needle", "path": "."},
            {"pattern": "needle", "path": f"{_PROJECT}/src", "glob": "**/*.py"},
            {"pattern": "/home", "path": "src"},
            {"pattern": "needle", "path": "/etc/hosts"},
            {"pattern": "needle", "path": "~/projects"},
            {"pattern": "needle", "glob": "**/*.py"},
        ],
    )
    def test_allowed(self, handler: RootRecursionGuardHandler, tool_input: dict[str, Any]) -> None:
        assert handler.matches(_call("Grep", tool_input)) is False


class TestGlobAtACatastrophicRoot:
    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "**/*.conf", "path": "/"},
            {"pattern": "**", "path": "/home"},
            {"pattern": "*.txt", "path": "/"},
            {"pattern": "**/id_*", "path": "~"},
            {"pattern": "**/*.py", "path": "$HOME"},
            {"pattern": "/**/*.conf"},
            {"pattern": "~/**/*.md"},
            {"pattern": "/proc/**/status"},
            {"pattern": "../../**/*.py"},
            # PR #500 review: a relative pattern filters the listing, it does not move the
            # root, so the walk still starts at `path`.
            {"pattern": "etc/*.conf", "path": "/"},
            {"pattern": "usr/**/*.conf", "path": "/"},
            {"pattern": "home/**", "path": "/"},
            {"pattern": "src/**", "path": "~"},
            # Normalised before judging.
            {"pattern": "/workspace/../**"},
            {"pattern": "//proc/**"},
            {"pattern": "**", "path": "/workspace/.."},
        ],
    )
    def test_denied(self, handler: RootRecursionGuardHandler, tool_input: dict[str, Any]) -> None:
        hook_input = _call("Glob", tool_input)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_no_path_with_cwd_at_a_root_is_denied(self, handler: RootRecursionGuardHandler) -> None:
        assert handler.matches(_call("Glob", {"pattern": "**/*.py"}, cwd="/")) is True


class TestGlobScopedToTheProject:
    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "**/*.py"},
            {"pattern": "**/*.py", "path": "src"},
            {"pattern": "src/**/test_*.py"},
            {"pattern": f"{_PROJECT}/**/*.md"},
            {"pattern": "**/*.md", "path": "~/projects"},
            {"pattern": "/etc/hosts"},
        ],
    )
    def test_allowed(self, handler: RootRecursionGuardHandler, tool_input: dict[str, Any]) -> None:
        assert handler.matches(_call("Glob", tool_input)) is False

    def test_no_cwd_and_relative_pattern_is_allowed(
        self, handler: RootRecursionGuardHandler
    ) -> None:
        assert handler.matches(_call("Glob", {"pattern": "**/*.py"}, cwd=None)) is False


class TestToolsOutsideScope:
    @pytest.mark.parametrize("tool", ["Read", "Write", "LS"])
    def test_other_tools_are_not_judged(
        self, handler: RootRecursionGuardHandler, tool: str
    ) -> None:
        assert handler.matches(_call(tool, {"path": "/", "file_path": "/"})) is False

    def test_malformed_tool_input_is_not_judged(self, handler: RootRecursionGuardHandler) -> None:
        assert handler.matches({"tool_name": "Grep", "tool_input": "/", "cwd": "/"}) is False


class TestUnstatablePathUnderProc:
    def test_grep_of_an_unstatable_proc_path_allows_with_an_advisory(
        self, handler: RootRecursionGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(guard_module, "path_is_file", lambda *_a, **_k: None)
        hook_input = _call("Grep", {"pattern": "needle", "path": "/proc/1/fd"})
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.ALLOW


class TestBashBehaviourUnchanged:
    @pytest.mark.parametrize(
        "command", ["grep -rl x /workspace/..", "rg x //proc", "find /./ -name x"]
    )
    def test_an_absolute_root_is_normalised(
        self, handler: RootRecursionGuardHandler, command: str
    ) -> None:
        assert handler.matches({"tool_name": "Bash", "tool_input": {"command": command}}) is True

    @pytest.mark.parametrize("command", ["grep -rl x /workspace/project/..", "rg x /tmp/../srv"])
    def test_a_normalised_project_root_stays_allowed(
        self, handler: RootRecursionGuardHandler, command: str
    ) -> None:
        assert handler.matches({"tool_name": "Bash", "tool_input": {"command": command}}) is False

    def test_double_slash_root_is_a_root(self, handler: RootRecursionGuardHandler) -> None:
        """``//`` names ``/``: an all-slash root is the filesystem root."""
        bash = {"tool_name": "Bash", "tool_input": {"command": "grep -rl x //"}}
        assert handler.matches(bash) is True

    def test_bash_escape_hatch_still_works(self, handler: RootRecursionGuardHandler) -> None:
        command = 'MUST_SCAN_ROOT_BECAUSE="audit"; grep -rl x /'
        assert handler.matches({"tool_name": "Bash", "tool_input": {"command": command}}) is False


class TestAcceptanceTestsCoverTheSearchTools:
    def test_a_grep_and_a_glob_probe_are_declared(self, handler: RootRecursionGuardHandler) -> None:
        tools = {
            test.tool_payload.tool_name
            for test in handler.get_acceptance_tests()
            if test.tool_payload is not None
        }
        assert {"Grep", "Glob"} <= tools
