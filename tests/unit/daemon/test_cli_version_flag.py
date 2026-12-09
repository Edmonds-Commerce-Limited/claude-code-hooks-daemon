"""Tests for the CLI --version flag."""

import pytest

from claude_code_hooks_daemon.daemon.cli import build_parser
from claude_code_hooks_daemon.version import __version__


class TestVersionFlag:
    """The parser exposes the installed daemon version via --version."""

    def test_version_flag_prints_version_and_exits_zero(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """--version prints the single-source version and exits 0."""
        with pytest.raises(SystemExit) as excinfo:
            build_parser().parse_args(["--version"])
        assert excinfo.value.code == 0
        assert capsys.readouterr().out.strip() == f"claude-hooks-daemon {__version__}"
