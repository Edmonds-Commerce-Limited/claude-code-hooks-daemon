"""Tests for the protected ``release_call`` config block (Plan 00643 Task 1.1).

The coordinator release route ships disabled. ``enabled: true`` is refused
unless the tag ruleset file and the Task 0.4 fail-open closure marker both
exist AND ``write_protected_paths`` is in force over every gate path; the
block is read only from its own write-protected file, never from
``.claude/hooks-daemon.yaml``. A block that cannot be read keeps the route
off and is reported by every validation surface, never a daemon crash.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml

from claude_code_hooks_daemon.config.loader import ConfigLoader
from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.config.release_call import (
    DEFAULT_WINDOW_SECONDS,
    FAIL_OPEN_CLOSURE_MARKER_PATH,
    GATE_FILE_PATHS,
    MAX_WINDOW_SECONDS,
    RELEASE_CALL_CONFIG_PATH,
    RELEASE_CALL_KEY,
    RELEASE_TAG_RULESET_PATH,
    ReleaseCallConfig,
    gate_protected_paths,
    load_release_call,
    missing_enable_preconditions,
    read_release_call,
)
from claude_code_hooks_daemon.config.validator import ConfigValidator
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options
from claude_code_hooks_daemon.install.config_cli import run_config_validate

_REPO_ROOT = Path(__file__).resolve().parents[3]
_OWN_SOURCE = "src/claude_code_hooks_daemon/config/release_call.py"
_CLIENT_OWN_SOURCE = f".claude/hooks-daemon/{_OWN_SOURCE}"
_MODULE = "claude_code_hooks_daemon.config.release_call"


def _protection(
    root: Path, *, enabled: bool = True, paths: list[str] | None = None
) -> dict[str, Any]:
    """A main config whose write_protected_paths covers every gate path of ``root``."""
    listed = list(gate_protected_paths(root)) if paths is None else paths
    return {
        "version": "2.0",
        "handlers": {
            "pre_tool_use": {
                "write_protected_paths": {"enabled": enabled, "options": {"paths": listed}}
            }
        },
    }


def _project(tmp_path: Path, main: dict[str, Any] | None = None) -> Path:
    """A project root holding ``.claude/hooks-daemon.yaml``; returns the config path."""
    config_path = tmp_path / ".claude" / "hooks-daemon.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(yaml.safe_dump(main or {"version": "2.0"}))
    return config_path


def _write_block(root: Path, block: object) -> None:
    path = root / RELEASE_CALL_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(block))


def _touch(root: Path, relative: str, content: str = "{}\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def _enabled_block() -> dict[str, object]:
    return {"enabled": True, "teams": ["hooks"]}


def _ready(root: Path) -> None:
    """Both preconditions present and an enabled block written."""
    _touch(root, RELEASE_TAG_RULESET_PATH)
    _touch(root, FAIL_OPEN_CLOSURE_MARKER_PATH)
    _write_block(root, _enabled_block())


class TestDefaults:
    """The block is off and changes nothing for a project that does not set it."""

    def test_model_defaults(self) -> None:
        config = ReleaseCallConfig()
        assert config.enabled is False
        assert config.teams == []
        assert config.window_seconds == DEFAULT_WINDOW_SECONDS == 14400

    def test_config_without_a_file_is_disabled(self) -> None:
        assert Config().release_call == ReleaseCallConfig()
        assert Config().release_call_error is None

    def test_default_config_dump_does_not_carry_the_block(self) -> None:
        assert RELEASE_CALL_KEY not in ConfigLoader.get_default_config()

    def test_loaded_project_without_the_file_is_disabled(self, tmp_path: Path) -> None:
        config = Config.load(_project(tmp_path))
        assert config.release_call == ReleaseCallConfig()
        assert config.release_call_error is None

    def test_model_validate_never_reads_the_file(self, tmp_path: Path) -> None:
        """A config built without a path has no project root: it stays disabled."""
        _write_block(tmp_path, _enabled_block())
        config = Config.model_validate({"version": "2.0"})
        assert config.release_call.enabled is False


class TestMainConfigRefusesTheBlock:
    """The block may not be set in the unprotected main config."""

    def test_release_call_key_in_main_config_is_refused(self, tmp_path: Path) -> None:
        config_path = _project(tmp_path, {"version": "2.0", RELEASE_CALL_KEY: {"enabled": False}})
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            Config.load(config_path)

    def test_release_call_key_via_model_validate_is_refused(self) -> None:
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            Config.model_validate({RELEASE_CALL_KEY: {"enabled": True}})


class TestEnableRefusals:
    """``enabled: true`` is refused, fail closed, without both preconditions."""

    def test_refused_when_both_are_missing(self, tmp_path: Path) -> None:
        _write_block(tmp_path, _enabled_block())
        with pytest.raises(ValueError) as caught:
            load_release_call(tmp_path, _protection(tmp_path))
        message = str(caught.value)
        assert "release_call.enabled" in message
        assert RELEASE_TAG_RULESET_PATH in message
        assert FAIL_OPEN_CLOSURE_MARKER_PATH in message

    def test_refused_without_the_marker(self, tmp_path: Path) -> None:
        _write_block(tmp_path, _enabled_block())
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        with pytest.raises(ValueError) as caught:
            load_release_call(tmp_path, _protection(tmp_path))
        assert FAIL_OPEN_CLOSURE_MARKER_PATH in str(caught.value)
        assert RELEASE_TAG_RULESET_PATH not in str(caught.value)

    def test_refused_without_the_ruleset(self, tmp_path: Path) -> None:
        _write_block(tmp_path, _enabled_block())
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH)
        with pytest.raises(ValueError) as caught:
            load_release_call(tmp_path, _protection(tmp_path))
        assert RELEASE_TAG_RULESET_PATH in str(caught.value)
        assert FAIL_OPEN_CLOSURE_MARKER_PATH not in str(caught.value)

    def test_refused_when_a_precondition_is_a_directory(self, tmp_path: Path) -> None:
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        (tmp_path / FAIL_OPEN_CLOSURE_MARKER_PATH).mkdir(parents=True)
        assert missing_enable_preconditions(tmp_path) == [FAIL_OPEN_CLOSURE_MARKER_PATH]

    def test_refused_when_a_precondition_is_a_symlink(self, tmp_path: Path) -> None:
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        target = _touch(tmp_path, "elsewhere/marker")
        link = tmp_path / FAIL_OPEN_CLOSURE_MARKER_PATH
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        assert missing_enable_preconditions(tmp_path) == [FAIL_OPEN_CLOSURE_MARKER_PATH]

    def test_refused_when_a_parent_directory_is_a_symlink(self, tmp_path: Path) -> None:
        """A symlink anywhere on the path counts, not only at the last component."""
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        elsewhere = tmp_path / "elsewhere"
        _touch(elsewhere, Path(FAIL_OPEN_CLOSURE_MARKER_PATH).name)
        (tmp_path / ".claude").mkdir(exist_ok=True)
        (tmp_path / Path(FAIL_OPEN_CLOSURE_MARKER_PATH).parent).symlink_to(elsewhere)
        assert (tmp_path / FAIL_OPEN_CLOSURE_MARKER_PATH).is_file()
        assert missing_enable_preconditions(tmp_path) == [FAIL_OPEN_CLOSURE_MARKER_PATH]

    def test_an_empty_ruleset_file_does_not_count(self, tmp_path: Path) -> None:
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH, content="")
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH)
        assert missing_enable_preconditions(tmp_path) == [RELEASE_TAG_RULESET_PATH]

    def test_an_empty_marker_counts(self, tmp_path: Path) -> None:
        """The marker records a fact by existing; it needs no content."""
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH, content="")
        assert missing_enable_preconditions(tmp_path) == []

    def test_refused_with_no_teams(self, tmp_path: Path) -> None:
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH)
        _write_block(tmp_path, {"enabled": True})
        with pytest.raises(ValueError, match="teams"):
            load_release_call(tmp_path, _protection(tmp_path))

    def test_refused_when_no_project_root_is_known(self, tmp_path: Path) -> None:
        """A config file outside ``.claude/`` names no project root: never enabled."""
        _ready(tmp_path)
        loose = tmp_path / "loose.yaml"
        loose.write_text(yaml.safe_dump(_protection(tmp_path)))
        assert Config.load(loose).release_call.enabled is False

    def test_enabled_when_every_condition_holds(self, tmp_path: Path) -> None:
        config_path = _project(tmp_path, _protection(tmp_path))
        _ready(tmp_path)
        _write_block(tmp_path, {**_enabled_block(), "window_seconds": 600})
        config = Config.load(config_path)
        assert config.release_call_error is None
        release_call = config.release_call
        assert release_call.enabled is True
        assert release_call.teams == ["hooks"]
        assert release_call.window_seconds == 600


class TestEnableNeedsTheProtectionInForce:
    """Removing protection from any gate path switches the route off (fail closed)."""

    def test_refused_without_any_write_protected_paths_block(self, tmp_path: Path) -> None:
        _ready(tmp_path)
        with pytest.raises(ValueError, match="write_protected_paths"):
            load_release_call(tmp_path, {"version": "2.0"})

    def test_refused_when_the_guard_is_disabled(self, tmp_path: Path) -> None:
        _ready(tmp_path)
        with pytest.raises(ValueError, match="write_protected_paths"):
            load_release_call(tmp_path, _protection(tmp_path, enabled=False))

    @pytest.mark.parametrize(
        "dropped",
        [RELEASE_CALL_CONFIG_PATH, FAIL_OPEN_CLOSURE_MARKER_PATH, RELEASE_TAG_RULESET_PATH],
    )
    def test_refused_when_a_gate_path_is_not_listed(self, tmp_path: Path, dropped: str) -> None:
        _ready(tmp_path)
        listed = [path for path in gate_protected_paths(tmp_path) if path != dropped]
        with pytest.raises(ValueError) as caught:
            load_release_call(tmp_path, _protection(tmp_path, paths=listed))
        assert dropped in str(caught.value)

    def test_refused_when_the_paths_option_is_malformed(self, tmp_path: Path) -> None:
        """The handler withholds a malformed list entirely, so it protects nothing."""
        _ready(tmp_path)
        listed = [*gate_protected_paths(tmp_path), ""]
        with pytest.raises(ValueError, match="write_protected_paths"):
            load_release_call(tmp_path, _protection(tmp_path, paths=listed))

    def test_refused_when_a_tag_filter_switches_the_guard_off(self, tmp_path: Path) -> None:
        _ready(tmp_path)
        main = _protection(tmp_path)
        main["handlers"]["pre_tool_use"]["disable_tags"] = ["safety"]
        with pytest.raises(ValueError, match="write_protected_paths"):
            load_release_call(tmp_path, main)

    @pytest.mark.parametrize("scope", ["MAIN", "SUB", "main", "sub"])
    def test_refused_when_the_guard_is_scoped_to_one_thread(
        self, tmp_path: Path, scope: str
    ) -> None:
        """A guard scoped to MAIN or SUB leaves the other thread free to write a gate file."""
        _ready(tmp_path)
        main = _protection(tmp_path)
        main["handlers"]["pre_tool_use"]["write_protected_paths"]["scope"] = scope
        with pytest.raises(ValueError, match="write_protected_paths"):
            load_release_call(tmp_path, main)

    def test_refused_when_the_guard_scope_is_unknown(self, tmp_path: Path) -> None:
        _ready(tmp_path)
        main = _protection(tmp_path)
        main["handlers"]["pre_tool_use"]["write_protected_paths"]["scope"] = "EVERYWHERE"
        with pytest.raises(ValueError, match="write_protected_paths"):
            load_release_call(tmp_path, main)

    @pytest.mark.parametrize("scope", ["ALL", "all", None])
    def test_enabled_when_the_guard_scope_is_all(self, tmp_path: Path, scope: str | None) -> None:
        _ready(tmp_path)
        main = _protection(tmp_path)
        main["handlers"]["pre_tool_use"]["write_protected_paths"]["scope"] = scope
        assert load_release_call(tmp_path, main).enabled is True

    def test_a_disabled_block_needs_no_protection(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabled": False})
        assert load_release_call(tmp_path, {"version": "2.0"}) == ReleaseCallConfig()

    def test_the_own_source_is_required_when_it_sits_in_the_project(self) -> None:
        assert _OWN_SOURCE in gate_protected_paths(_REPO_ROOT)

    def test_the_own_source_is_not_required_outside_the_project(self, tmp_path: Path) -> None:
        assert gate_protected_paths(tmp_path) == (
            RELEASE_CALL_CONFIG_PATH,
            FAIL_OPEN_CLOSURE_MARKER_PATH,
            RELEASE_TAG_RULESET_PATH,
        )

    def test_a_client_installed_copy_is_required(self, tmp_path: Path) -> None:
        """install.sh puts the daemon in ``<project>/.claude/hooks-daemon``, inside the project.

        Nothing protects that tree by default, so an agent could edit the
        installed check; the copy must be listed before the route turns on.
        """
        installed = tmp_path / _CLIENT_OWN_SOURCE
        with patch(f"{_MODULE}._THIS_MODULE", installed):
            assert gate_protected_paths(tmp_path)[-1] == _CLIENT_OWN_SOURCE
            _ready(tmp_path)
            listed = [*GATE_FILE_PATHS]
            with pytest.raises(ValueError) as caught:
                load_release_call(tmp_path, _protection(tmp_path, paths=listed))
            assert _CLIENT_OWN_SOURCE in str(caught.value)
            assert load_release_call(tmp_path, _protection(tmp_path)).enabled is True

    def test_the_guard_denies_editing_a_client_installed_copy(self, tmp_path: Path) -> None:
        handler = WriteProtectedPathsHandler(project_root=tmp_path)
        apply_handler_options(handler, {"paths": [_CLIENT_OWN_SOURCE]})
        hook_input = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(tmp_path / _CLIENT_OWN_SOURCE),
                "old_string": "a",
                "new_string": "b",
            },
        }
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY


class TestBlockValidation:
    """A malformed block is refused, never read as some other setting."""

    def test_disabled_block_loads_without_preconditions(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabled": False, "teams": ["hooks"]})
        assert load_release_call(tmp_path, {}) == ReleaseCallConfig(teams=["hooks"])

    def test_missing_file_is_the_default(self, tmp_path: Path) -> None:
        assert load_release_call(tmp_path, {}) == ReleaseCallConfig()

    def test_no_root_is_the_default(self) -> None:
        assert load_release_call(None, {}) == ReleaseCallConfig()

    @pytest.mark.parametrize("seconds", [0, -1, MAX_WINDOW_SECONDS + 1])
    def test_window_out_of_range_is_refused(self, tmp_path: Path, seconds: int) -> None:
        _write_block(tmp_path, {"window_seconds": seconds})
        with pytest.raises(ValueError, match="window_seconds"):
            load_release_call(tmp_path, {})

    @pytest.mark.parametrize("teams", [[""], ["  "], ["a", "a"], "hooks"])
    def test_bad_teams_are_refused(self, tmp_path: Path, teams: object) -> None:
        _write_block(tmp_path, {"teams": teams})
        with pytest.raises(ValueError, match="teams"):
            load_release_call(tmp_path, {})

    def test_unknown_key_is_refused(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabeld": True})
        with pytest.raises(ValueError, match="enabeld"):
            load_release_call(tmp_path, {})

    def test_enabled_must_be_a_real_bool(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabled": "yes"})
        with pytest.raises(ValueError, match="enabled"):
            load_release_call(tmp_path, {})

    def test_non_mapping_file_is_refused(self, tmp_path: Path) -> None:
        _write_block(tmp_path, ["enabled"])
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            load_release_call(tmp_path, {})

    def test_unparseable_file_is_refused(self, tmp_path: Path) -> None:
        _touch(tmp_path, RELEASE_CALL_CONFIG_PATH, content="enabled: [unclosed\n")
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            load_release_call(tmp_path, {})

    def test_empty_file_is_the_default(self, tmp_path: Path) -> None:
        _touch(tmp_path, RELEASE_CALL_CONFIG_PATH, content="")
        assert load_release_call(tmp_path, {}) == ReleaseCallConfig()

    def test_a_directory_at_the_block_path_is_refused(self, tmp_path: Path) -> None:
        (tmp_path / RELEASE_CALL_CONFIG_PATH).mkdir(parents=True)
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            load_release_call(tmp_path, {})

    def test_non_utf8_content_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / RELEASE_CALL_CONFIG_PATH
        path.parent.mkdir(parents=True)
        path.write_bytes(b"enabled: \xff\xfe\n")
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            load_release_call(tmp_path, {})

    def test_an_unreadable_file_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_block(tmp_path, {"enabled": False})

        def deny(self: Path, *args: object, **kwargs: object) -> bytes:
            raise PermissionError(13, "Permission denied", str(self))

        monkeypatch.setattr(Path, "read_bytes", deny)
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            load_release_call(tmp_path, {})


class TestABadBlockKeepsTheRouteOffAndIsReported:
    """A block that cannot be read never crashes a load; every validator names it."""

    def test_config_load_records_the_problem_and_stays_disabled(self, tmp_path: Path) -> None:
        config_path = _project(tmp_path)
        _write_block(tmp_path, _enabled_block())
        config = Config.load(config_path)
        assert config.release_call.enabled is False
        assert config.release_call_error is not None
        assert RELEASE_CALL_CONFIG_PATH in config.release_call_error

    def test_read_release_call_returns_the_problem(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabeld": True})
        block, problem = read_release_call(tmp_path, {})
        assert block == ReleaseCallConfig()
        assert problem is not None and "enabeld" in problem

    def test_startup_validator_reports_the_block(self, tmp_path: Path) -> None:
        _write_block(tmp_path, _enabled_block())
        errors = ConfigValidator.validate(
            {"version": "2.0"}, validate_handler_names=False, project_root=tmp_path
        )
        assert any(RELEASE_CALL_CONFIG_PATH in error for error in errors)

    def test_startup_validator_is_silent_without_the_file(self, tmp_path: Path) -> None:
        errors = ConfigValidator.validate(
            {"version": "2.0"}, validate_handler_names=False, project_root=tmp_path
        )
        assert not any(RELEASE_CALL_CONFIG_PATH in error for error in errors)

    def test_config_validate_command_reports_the_block(self, tmp_path: Path) -> None:
        config_path = _project(tmp_path)
        _write_block(tmp_path, {"window_seconds": 0})
        result = run_config_validate(config_path=config_path)
        assert result["valid"] is False
        assert any(RELEASE_CALL_CONFIG_PATH in error for error in result["errors"])

    def test_config_validate_command_passes_without_the_file(self, tmp_path: Path) -> None:
        assert run_config_validate(config_path=_project(tmp_path))["valid"] is True

    def test_daemon_start_enters_degraded_mode(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.daemon.cli import _build_initialised_controller

        _project(
            tmp_path,
            {
                "version": "2.0",
                "daemon": {"idle_timeout_seconds": 600, "log_level": "INFO"},
                "handlers": {},
            },
        )
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "remote", "add", "origin", "git@github.com:example/example.git"],
            cwd=tmp_path,
            check=True,
        )
        _write_block(tmp_path, _enabled_block())
        controller = _build_initialised_controller(Config.find_and_load(tmp_path), tmp_path)
        assert controller.is_degraded is True
        assert any(RELEASE_CALL_CONFIG_PATH in error for error in controller.config_errors)


@pytest.fixture
def reset_project_context() -> Iterator[None]:
    ProjectContext.reset()
    yield
    ProjectContext.reset()


@pytest.mark.usefixtures("reset_project_context")
class TestCliInstallationCheck:
    """Every CLI command warns about a bad block; none is ended by it."""

    def _validate(self, root: Path) -> Path:
        from claude_code_hooks_daemon.daemon.cli import _validate_installation

        (root / ".git").mkdir()
        _project(root, {"version": "2.0", "daemon": {"self_install_mode": True}})
        with (
            patch.object(ProjectContext, "initialize"),
            patch("claude_code_hooks_daemon.daemon.cli.is_hooks_daemon_repo", return_value=True),
        ):
            return _validate_installation(root, require_valid_config=True)

    def test_a_bad_block_is_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _write_block(tmp_path, _enabled_block())
        assert self._validate(tmp_path) == tmp_path
        err = capsys.readouterr().err
        assert "WARNING" in err
        assert RELEASE_CALL_CONFIG_PATH in err

    def test_no_block_is_silent(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert self._validate(tmp_path) == tmp_path
        assert RELEASE_CALL_CONFIG_PATH not in capsys.readouterr().err


class TestThisRepositoryProtectsTheGate:
    """Review 3 F7: the gate's files are write-protected in this repository."""

    @staticmethod
    def _repo_guard() -> dict[str, Any]:
        document = yaml.safe_load((_REPO_ROOT / ".claude" / "hooks-daemon.yaml").read_text())
        guard: dict[str, Any] = document["handlers"]["pre_tool_use"]["write_protected_paths"]
        return guard

    def test_write_protected_paths_lists_every_gate_file(self) -> None:
        guard = self._repo_guard()
        assert guard["enabled"] is True
        listed = set(guard["options"]["paths"])
        for path in gate_protected_paths(_REPO_ROOT):
            assert path in listed, path

    def test_no_path_that_does_not_exist_yet_is_listed_for_the_gate(self) -> None:
        """Later tasks add their own sources in the PR that creates them."""
        listed = self._repo_guard()["options"]["paths"]
        assert not any("release_state_gate" in path for path in listed)
        assert not any("release_outward_gate" in path for path in listed)
        assert "src/claude_code_hooks_daemon/utils/release_call.py" not in listed

    @pytest.mark.parametrize("relative", list(gate_protected_paths(_REPO_ROOT)))
    def test_the_guard_denies_writing_each_gate_path(self, tmp_path: Path, relative: str) -> None:
        handler = WriteProtectedPathsHandler(project_root=tmp_path)
        apply_handler_options(handler, {"paths": self._repo_guard()["options"]["paths"]})
        target = tmp_path / relative
        for hook_input in (
            {"tool_name": "Write", "tool_input": {"file_path": str(target), "content": "x"}},
            {
                "tool_name": "Edit",
                "tool_input": {"file_path": str(target), "old_string": "a", "new_string": "b"},
            },
            {
                "tool_name": "Bash",
                "tool_input": {"command": f"printf x > {target}"},
                "cwd": str(tmp_path),
            },
        ):
            assert handler.matches(hook_input) is True, hook_input
            assert handler.handle(hook_input).decision == Decision.DENY

    def test_this_repository_does_not_enable_the_route(self) -> None:
        main = yaml.safe_load((_REPO_ROOT / ".claude" / "hooks-daemon.yaml").read_text())
        assert load_release_call(_REPO_ROOT, main).enabled is False
