"""One resolver finds ``hooks-daemon.yaml`` or ``hooks-daemon.yml`` under a project root.

v3.77.0 Step 10 review finding S3: new call sites looked only for ``.yaml`` and
silently ran on defaults in a project that uses ``.yml``.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import Config

_BRANCHES = "version: '2.0'\nbranches:\n  default: trunk\n"


def _write(root: Path, name: str, text: str = _BRANCHES) -> Path:
    claude = root / ".claude"
    claude.mkdir(exist_ok=True)
    path = claude / name
    path.write_text(text)
    return path


class TestProjectConfigPath:
    def test_prefers_yaml(self, tmp_path: Path) -> None:
        yaml_path = _write(tmp_path, "hooks-daemon.yaml")
        _write(tmp_path, "hooks-daemon.yml")
        assert Config.project_config_path(tmp_path) == yaml_path

    def test_falls_back_to_yml(self, tmp_path: Path) -> None:
        yml_path = _write(tmp_path, "hooks-daemon.yml")
        assert Config.project_config_path(tmp_path) == yml_path

    def test_missing_names_the_yaml_path(self, tmp_path: Path) -> None:
        assert Config.project_config_path(tmp_path) == tmp_path / ".claude" / "hooks-daemon.yaml"


class TestLoadProject:
    """``Config.load_project``: a project's own config, defaults when none, a failure raised."""

    def test_reads_the_yaml(self, tmp_path: Path) -> None:
        _write(tmp_path, "hooks-daemon.yaml")
        assert Config.load_project(tmp_path).branches.default == "trunk"

    def test_reads_the_yml(self, tmp_path: Path) -> None:
        _write(tmp_path, "hooks-daemon.yml")
        assert Config.load_project(tmp_path).branches.default == "trunk"

    def test_defaults_when_there_is_no_config(self, tmp_path: Path) -> None:
        assert Config.load_project(tmp_path).branches.default == Config().branches.default

    def test_a_config_that_exists_but_is_invalid_raises(self, tmp_path: Path) -> None:
        _write(tmp_path, "hooks-daemon.yaml", "daemon: [unclosed")
        with pytest.raises(ValueError):
            Config.load_project(tmp_path)


class TestCallSitesHonourYml:
    def test_branches_config(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.daemon.cli import _branches_config

        _write(tmp_path, "hooks-daemon.yml")
        assert _branches_config(tmp_path).default == "trunk"

    def test_census_project_with_yml_self_install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import project_census

        (tmp_path / ".git").mkdir()
        _write(tmp_path, "hooks-daemon.yml")
        monkeypatch.setattr(project_census, "is_self_install_mode", lambda _path: True)
        monkeypatch.setattr(project_census, "is_linked_worktree", lambda _path: False)
        assert project_census.is_census_project(tmp_path) is True

    def test_scratch_roots_read_yml_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.config import models
        from claude_code_hooks_daemon.utils import scratch_dir_creation

        _write(tmp_path, "hooks-daemon.yml")
        seen: list[Path] = []
        real = models.Config.load_or_default

        def spy(path: str | Path | None = None) -> Config:
            if path is not None:
                seen.append(Path(path))
            return real(path)

        monkeypatch.setattr(models.Config, "load_or_default", staticmethod(spy))
        scratch_dir_creation.scratch_roots(tmp_path)
        assert seen == [tmp_path / ".claude" / "hooks-daemon.yml"]

    def test_usage_environment_reads_yml_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.project_context import ProjectContext
        from claude_code_hooks_daemon.utils import usage_environment

        _write(tmp_path, "hooks-daemon.yml")
        seen: list[Path] = []

        def spy(path: str | Path) -> Config:
            seen.append(Path(path))
            return Config()

        monkeypatch.setattr(ProjectContext, "project_root", classmethod(lambda _cls: tmp_path))
        monkeypatch.setattr(usage_environment, "load_config_cached", spy)
        usage_environment.load_project_config()
        assert seen == [tmp_path / ".claude" / "hooks-daemon.yml"]


class TestHandlerCallSitesHonourYml:
    def test_scratch_sweep_caps(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from claude_code_hooks_daemon.config import models
        from claude_code_hooks_daemon.handlers.session_start import scratch_sweep

        _write(tmp_path, "hooks-daemon.yml")
        seen: list[Path] = []
        real = models.Config.load_or_default

        def spy(path: str | Path | None = None) -> Config:
            seen.append(Path(str(path)))
            return real(path)

        monkeypatch.setattr(models.Config, "load_or_default", staticmethod(spy))
        scratch_sweep._caps_config(tmp_path)
        assert seen == [tmp_path / ".claude" / "hooks-daemon.yml"]

    def test_owner_wait_stop_guard_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.handlers.stop import owner_wait_stop_guard

        _write(tmp_path, "hooks-daemon.yml")
        seen: list[Path] = []

        def spy(path: str | Path) -> Config:
            seen.append(Path(path))
            return Config()

        monkeypatch.setattr(owner_wait_stop_guard, "load_config_cached", spy)
        monkeypatch.setattr(owner_wait_stop_guard.ProjectContext, "project_root", lambda: tmp_path)
        owner_wait_stop_guard.OwnerWaitStopGuardHandler()._default_config_loader()
        assert seen == [tmp_path / ".claude" / "hooks-daemon.yml"]


class TestNoHardCodedNameInReadOnlyLoads:
    """A ``Config.load_or_default`` in cli.py finds the project's config through the resolver."""

    def test_cli_loads_do_not_spell_the_file_name(self) -> None:
        import re

        import claude_code_hooks_daemon.daemon.cli as cli_module

        source = Path(cli_module.__file__).read_text(encoding="utf-8")
        spelled = re.findall(r"Config\.load_or_default\([^)\n]*hooks-daemon\.yaml", source)
        assert spelled == []

    def test_loader_find_config_uses_the_shared_names(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.config.loader import ConfigLoader

        yml_path = _write(tmp_path, "hooks-daemon.yml")
        assert ConfigLoader.find_config(str(tmp_path)) == yml_path

    def test_loader_source_does_not_respell_the_names(self) -> None:
        import claude_code_hooks_daemon.config.loader as loader_module

        source = Path(loader_module.__file__).read_text(encoding="utf-8")
        assert '"hooks-daemon.yml"' not in source
