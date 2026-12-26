"""``config-pin-check`` and the other CLI lines on a config ahead of its pin (Plan 00645)."""

from __future__ import annotations

import argparse
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.daemon import cli

_AHEAD = 'daemon:\n  expected_version: "3.73.1"\nbranches:\n  home: main\n'
_GOOD = 'daemon:\n  expected_version: "3.74.0"\nbranches:\n  home: main\n'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".claude").mkdir()
    return tmp_path


def _write(project: Path, text: str) -> Path:
    path = project / ".claude" / "hooks-daemon.yaml"
    path.write_text(text)
    return path


def _run(*args: str) -> int:
    with patch("sys.argv", ["claude-hooks-daemon", "config-pin-check", *args]):
        return cli.main()


def test_a_config_ahead_is_named_and_exits_1(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(project, _AHEAD)
    before = path.read_bytes()
    assert _run(str(path)) == 1
    out = capsys.readouterr().out
    assert "branches.home" in out
    assert "3.73.1" in out
    assert path.read_bytes() == before


def test_the_projects_own_config_is_the_default(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """It is found although it is not valid for the running daemon either."""
    _write(project, _AHEAD + "not_a_block_of_any: 1\ndaemon2: [\n")
    with patch("sys.argv", ["x", "--project-root", str(project), "config-pin-check"]):
        assert cli.main() == 2
    _write(project, _AHEAD)
    with patch("sys.argv", ["x", "--project-root", str(project), "config-pin-check"]):
        assert cli.main() == 1
    assert "branches.home" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (_GOOD, "3.74.0"),
        ("daemon: {}\n", "expected_version"),
        ('daemon:\n  expected_version: "99.0.0"\n', "99.0.0"),
        ('daemon:\n  expected_version: "3.73.1"\nscratch: {}\n', "no effect"),
        (
            'daemon:\n  expected_version: "3.73.1"\nhandlers:\n  pre_tool_use:\n'
            "    not_there: {enabled: true}\n",
            "degraded",
        ),
    ],
)
def test_everything_else_is_said_and_exits_0(
    project: Path, capsys: pytest.CaptureFixture[str], text: str, said: str
) -> None:
    assert _run(str(_write(project, text))) == 0
    assert said in capsys.readouterr().out


def test_a_config_that_cannot_be_read_exits_2(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(str(project / "none.yaml")) == 2
    assert _run(str(_write(project, "a: ["))) == 2
    assert "ERROR" in capsys.readouterr().err


def test_a_start_refused_for_such_a_key_names_the_cause(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The pinned daemon does not know the key, and its refusal says what to do."""
    _write(
        project,
        'version: "2.0"\ndaemon:\n  expected_version: "3.84.1"\nbranches:\n  not_known_here: 1\n',
    )
    with (
        patch.object(cli.ProjectContext, "_initialized", True),
        pytest.raises(SystemExit),
    ):
        cli.get_project_path(project)
    said = "".join(capsys.readouterr())
    assert "Unknown field 'not_known_here'" in said
    assert "ahead of `daemon.expected_version: 3.84.1`" in said


def test_check_has_a_line_about_it(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(project, _AHEAD)
    with patch.object(cli, "get_project_path", return_value=project):
        assert cli.cmd_check(argparse.Namespace(project_root=None)) == 0
    out = capsys.readouterr().out
    assert "Config and the pinned release:" in out
    assert "branches.home" in out
