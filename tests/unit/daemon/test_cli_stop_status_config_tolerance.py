"""``_validate_installation`` for ``stop``/``status`` (``require_valid_config=False``).

Those commands need only the project root, so a config that does not load is a
WARNING there. ``self_install_mode`` is then taken from the YAML only when the
YAML was actually read; when it was not, the mode is unknown and neither
mode-dependent refusal ("this is the hooks-daemon repository", "not installed")
is made. Every other command still ends the run on the same config.
"""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.daemon.cli import _validate_installation

UNPARSEABLE = "version: '1.0'\ndaemon:\n  log_level: [unterminated\n"
UNKNOWN_KEY_SELF_INSTALL = (
    "version: '1.0'\ndaemon:\n  self_install_mode: true\n"
    "branches:\n  wip:\n    zz_key_from_a_newer_release: 2\n"
)


@pytest.fixture(autouse=True)
def reset_project_context() -> Iterator[None]:
    ProjectContext.reset()
    yield
    ProjectContext.reset()


def _daemon_repository(root: Path, config: str) -> None:
    """The daemon's own repository in self-install mode: no .claude/hooks-daemon/."""
    (root / ".git").mkdir()
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text(config)


def _validate(root: Path, *, require_valid_config: bool) -> Path:
    with (
        patch.object(ProjectContext, "initialize"),
        patch("claude_code_hooks_daemon.daemon.cli.is_hooks_daemon_repo", return_value=True),
    ):
        return _validate_installation(root, require_valid_config=require_valid_config)


class TestUnparseableYamlInTheDaemonsOwnRepository:
    def test_stop_and_status_go_on_with_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _daemon_repository(tmp_path, UNPARSEABLE)

        assert _validate(tmp_path, require_valid_config=False) == tmp_path

        err = capsys.readouterr().err
        assert "WARNING: Invalid configuration" in err
        assert "This is the hooks-daemon repository" not in err

    def test_every_other_command_still_ends_the_run(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _daemon_repository(tmp_path, UNPARSEABLE)

        with pytest.raises(SystemExit) as excinfo:
            _validate(tmp_path, require_valid_config=True)

        assert excinfo.value.code == 1
        assert "ERROR: Invalid configuration" in capsys.readouterr().err


class TestReadableYamlThatDoesNotValidate:
    def test_its_self_install_mode_is_used(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _daemon_repository(tmp_path, UNKNOWN_KEY_SELF_INSTALL)

        assert _validate(tmp_path, require_valid_config=False) == tmp_path
        assert "zz_key_from_a_newer_release" in capsys.readouterr().err

    def test_a_client_layout_without_the_daemon_directory_is_still_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '1.0'\nbranches:\n  wip:\n    zz_key_from_a_newer_release: 2\n"
        )

        with patch.object(ProjectContext, "initialize"), pytest.raises(SystemExit) as excinfo:
            _validate_installation(tmp_path, require_valid_config=False)

        assert excinfo.value.code == 1
        assert "hooks-daemon not installed" in capsys.readouterr().err
