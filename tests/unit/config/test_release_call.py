"""Tests for the protected ``release_call`` config block (Plan 00643 Task 1.1).

The coordinator release route ships disabled. ``enabled: true`` is refused
unless the tag ruleset file and the Task 0.4 fail-open closure marker both
exist, and the block is read only from its own write-protected file, never
from ``.claude/hooks-daemon.yaml``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from claude_code_hooks_daemon.config.loader import ConfigLoader
from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.config.release_call import (
    DEFAULT_WINDOW_SECONDS,
    FAIL_OPEN_CLOSURE_MARKER_PATH,
    MAX_WINDOW_SECONDS,
    RELEASE_CALL_CONFIG_PATH,
    RELEASE_CALL_KEY,
    RELEASE_CALL_SOURCE_PATHS,
    RELEASE_TAG_RULESET_PATH,
    ReleaseCallConfig,
    load_release_call,
    missing_enable_preconditions,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _project(tmp_path: Path, main: dict[str, object] | None = None) -> Path:
    """A project root holding ``.claude/hooks-daemon.yaml``; returns the config path."""
    config_path = tmp_path / ".claude" / "hooks-daemon.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(yaml.safe_dump(main or {"version": "2.0"}))
    return config_path


def _write_block(root: Path, block: object) -> None:
    path = root / RELEASE_CALL_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(block))


def _touch(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")
    return path


def _enabled_block() -> dict[str, object]:
    return {"enabled": True, "teams": ["hooks"]}


class TestDefaults:
    """The block is off and changes nothing for a project that does not set it."""

    def test_model_defaults(self) -> None:
        config = ReleaseCallConfig()
        assert config.enabled is False
        assert config.teams == []
        assert config.window_seconds == DEFAULT_WINDOW_SECONDS == 14400

    def test_config_without_a_file_is_disabled(self) -> None:
        assert Config().release_call == ReleaseCallConfig()

    def test_default_config_dump_does_not_carry_the_block(self) -> None:
        assert RELEASE_CALL_KEY not in ConfigLoader.get_default_config()

    def test_loaded_project_without_the_file_is_disabled(self, tmp_path: Path) -> None:
        config = Config.load(_project(tmp_path))
        assert config.release_call == ReleaseCallConfig()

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
        config_path = _project(tmp_path)
        _write_block(tmp_path, _enabled_block())
        with pytest.raises(ValueError) as caught:
            Config.load(config_path)
        message = str(caught.value)
        assert "release_call.enabled" in message
        assert RELEASE_TAG_RULESET_PATH in message
        assert FAIL_OPEN_CLOSURE_MARKER_PATH in message

    def test_refused_without_the_marker(self, tmp_path: Path) -> None:
        config_path = _project(tmp_path)
        _write_block(tmp_path, _enabled_block())
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        with pytest.raises(ValueError) as caught:
            Config.load(config_path)
        assert FAIL_OPEN_CLOSURE_MARKER_PATH in str(caught.value)
        assert RELEASE_TAG_RULESET_PATH not in str(caught.value)

    def test_refused_without_the_ruleset(self, tmp_path: Path) -> None:
        config_path = _project(tmp_path)
        _write_block(tmp_path, _enabled_block())
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH)
        with pytest.raises(ValueError) as caught:
            Config.load(config_path)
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

    def test_refused_with_no_teams(self, tmp_path: Path) -> None:
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH)
        _write_block(tmp_path, {"enabled": True})
        with pytest.raises(ValueError, match="teams"):
            load_release_call(tmp_path)

    def test_refused_when_no_project_root_is_known(self, tmp_path: Path) -> None:
        """A config file outside ``.claude/`` names no project root: never enabled."""
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH)
        _write_block(tmp_path, _enabled_block())
        loose = tmp_path / "loose.yaml"
        loose.write_text(yaml.safe_dump({"version": "2.0"}))
        assert Config.load(loose).release_call.enabled is False

    def test_enabled_when_both_preconditions_exist(self, tmp_path: Path) -> None:
        config_path = _project(tmp_path)
        _touch(tmp_path, RELEASE_TAG_RULESET_PATH)
        _touch(tmp_path, FAIL_OPEN_CLOSURE_MARKER_PATH)
        _write_block(tmp_path, {**_enabled_block(), "window_seconds": 600})
        release_call = Config.load(config_path).release_call
        assert release_call.enabled is True
        assert release_call.teams == ["hooks"]
        assert release_call.window_seconds == 600


class TestBlockValidation:
    """A malformed block is refused, never read as some other setting."""

    def test_disabled_block_loads_without_preconditions(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabled": False, "teams": ["hooks"]})
        assert load_release_call(tmp_path) == ReleaseCallConfig(teams=["hooks"])

    def test_missing_file_is_the_default(self, tmp_path: Path) -> None:
        assert load_release_call(tmp_path) == ReleaseCallConfig()

    def test_no_root_is_the_default(self) -> None:
        assert load_release_call(None) == ReleaseCallConfig()

    @pytest.mark.parametrize("seconds", [0, -1, MAX_WINDOW_SECONDS + 1])
    def test_window_out_of_range_is_refused(self, tmp_path: Path, seconds: int) -> None:
        _write_block(tmp_path, {"window_seconds": seconds})
        with pytest.raises(ValueError, match="window_seconds"):
            load_release_call(tmp_path)

    @pytest.mark.parametrize("teams", [[""], ["  "], ["a", "a"], "hooks"])
    def test_bad_teams_are_refused(self, tmp_path: Path, teams: object) -> None:
        _write_block(tmp_path, {"teams": teams})
        with pytest.raises(ValueError, match="teams"):
            load_release_call(tmp_path)

    def test_unknown_key_is_refused(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabeld": True})
        with pytest.raises(ValueError, match="enabeld"):
            load_release_call(tmp_path)

    def test_enabled_must_be_a_real_bool(self, tmp_path: Path) -> None:
        _write_block(tmp_path, {"enabled": "yes"})
        with pytest.raises(ValueError, match="enabled"):
            load_release_call(tmp_path)

    def test_non_mapping_file_is_refused(self, tmp_path: Path) -> None:
        _write_block(tmp_path, ["enabled"])
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            load_release_call(tmp_path)

    def test_unparseable_file_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / RELEASE_CALL_CONFIG_PATH
        path.parent.mkdir(parents=True)
        path.write_text("enabled: [unclosed\n")
        with pytest.raises(ValueError, match=RELEASE_CALL_CONFIG_PATH):
            load_release_call(tmp_path)

    def test_empty_file_is_the_default(self, tmp_path: Path) -> None:
        path = tmp_path / RELEASE_CALL_CONFIG_PATH
        path.parent.mkdir(parents=True)
        path.write_text("")
        assert load_release_call(tmp_path) == ReleaseCallConfig()


class TestThisRepositoryProtectsTheGate:
    """Review 3 F7: the gate's files are write-protected in this repository."""

    def test_write_protected_paths_lists_every_gate_file(self) -> None:
        document = yaml.safe_load((_REPO_ROOT / ".claude" / "hooks-daemon.yaml").read_text())
        guard = document["handlers"]["pre_tool_use"]["write_protected_paths"]
        assert guard["enabled"] is True
        listed = set(guard["options"]["paths"])
        for path in (
            RELEASE_CALL_CONFIG_PATH,
            FAIL_OPEN_CLOSURE_MARKER_PATH,
            RELEASE_TAG_RULESET_PATH,
            *RELEASE_CALL_SOURCE_PATHS,
        ):
            assert path in listed, path

    def test_this_module_is_a_listed_source(self) -> None:
        assert "src/claude_code_hooks_daemon/config/release_call.py" in RELEASE_CALL_SOURCE_PATHS

    def test_this_repository_does_not_enable_the_route(self) -> None:
        assert load_release_call(_REPO_ROOT).enabled is False
