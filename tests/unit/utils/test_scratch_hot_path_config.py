"""The scratch handlers must not re-parse the project config on every Bash event.

Plan 00652 H1: ``scratch_roots`` called ``Config.load_or_default`` (about 70 ms of YAML parse and
pydantic validation) per event. It reads through ``utils/config_cache`` instead.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config import models
from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.utils import scratch_dir_creation
from claude_code_hooks_daemon.utils.config_cache import reset_config_cache

_CONFIG = "version: '2.0'\nscratch:\n  sweep:\n    unowned_entry: advise\n"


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
