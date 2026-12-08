"""The scratch handlers must not re-parse the project config on every Bash event.

Plan 00652 H1: ``scratch_roots`` and ``ScratchCapGuardHandler._caps`` called
``Config.load_or_default`` (about 70 ms of YAML parse and pydantic validation)
per event. They read through ``utils/config_cache`` instead.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config import models
from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_cap_guard import (
    ScratchCapGuardHandler,
)
from claude_code_hooks_daemon.utils import scratch_dir_creation
from claude_code_hooks_daemon.utils.config_cache import reset_config_cache

_CONFIG = "version: '2.0'\nscratch:\n  caps:\n    mode: advise\n"
_CONFIG_EDITED = "version: '2.0'\nscratch:\n  caps:\n    mode: 'off'\n"


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    reset_config_cache()
    yield
    reset_config_cache()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(_CONFIG)
    return tmp_path


@pytest.fixture
def loads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Every ``Config.load_or_default`` call made during the test."""
    seen: list[Path] = []
    real = models.Config.load_or_default

    def spy(path: str | Path | None = None) -> Config:
        seen.append(Path(str(path)))
        return real(path)

    monkeypatch.setattr(models.Config, "load_or_default", staticmethod(spy))
    return seen


class TestScratchRootsUsesConfigCache:
    def test_repeated_calls_load_the_config_once(self, project: Path, loads: list[Path]) -> None:
        first = scratch_dir_creation.scratch_roots(project)
        for _ in range(5):
            assert scratch_dir_creation.scratch_roots(project) == first
        assert len(loads) == 1

    def test_unreadable_config_still_gives_default_root(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text("scratch: [not, a, mapping]\n")
        assert scratch_dir_creation.scratch_roots(tmp_path) == (tmp_path / "untracked" / "scratch",)


class TestCapGuardUsesConfigCache:
    def test_repeated_caps_load_the_config_once(self, project: Path, loads: list[Path]) -> None:
        handler = ScratchCapGuardHandler()
        for _ in range(5):
            assert handler._caps(project).mode == "advise"
        assert len(loads) == 1

    def test_config_edit_takes_effect_on_next_call(self, project: Path) -> None:
        handler = ScratchCapGuardHandler()
        assert handler._caps(project).mode == "advise"
        path = project / ".claude" / "hooks-daemon.yaml"
        path.write_text(_CONFIG_EDITED)
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        assert handler._caps(project).mode == "off"

    def test_matches_on_bash_event_loads_the_config_at_most_once(
        self, project: Path, loads: list[Path]
    ) -> None:
        handler = ScratchCapGuardHandler()
        handler.project_root_override = project
        event = {"tool_name": "Bash", "tool_input": {"command": "git status --short"}}
        for _ in range(5):
            assert handler.matches(event) is False
        assert len(loads) == 1
