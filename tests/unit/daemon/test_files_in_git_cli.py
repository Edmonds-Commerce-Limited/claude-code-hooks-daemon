"""The ``files-in-git`` command: what it prints, its exit codes, and which files it opens."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.support.git_fixtures import run_git

from claude_code_hooks_daemon.daemon.cli import build_parser

_CONFIG = (
    "version: '2.0'\n"
    "handlers:\n"
    "  pre_tool_use:\n"
    "    secret_file_guard:\n"
    "      enabled: true\n"
    "      options:\n"
    "        protected_paths: {protected}\n"
    "    quarantine_artefact_read_guard:\n"
    "      enabled: true\n"
    "      options:\n"
    "        quarantine_artefact_globs: ['*-shut-DETAIL*']\n"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project whose remote holds ``kept.txt``, with a folder of loose files beside it."""
    source = tmp_path / "source"
    source.mkdir()
    run_git(source, "init", "-q", "-b", "main")
    run_git(source, "config", "user.name", "t")
    run_git(source, "config", "user.email", "t@example.invalid")
    (source / "kept.txt").write_text("kept\n", encoding="utf-8")
    run_git(source, "add", "kept.txt")
    run_git(source, "commit", "-q", "-m", "one")
    project = tmp_path / "project"
    run_git(tmp_path, "clone", "-q", str(source), str(project))
    _configure(project, "['*.shut']")
    (tmp_path / "loose").mkdir()
    return project


def _configure(project: Path, protected: str) -> None:
    config = project / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(exist_ok=True)
    config.write_text(_CONFIG.format(protected=protected), encoding="utf-8")


def _loose(project: Path, **files: str) -> Path:
    folder = project.parent / "loose"
    for name, content in files.items():
        (folder / name.replace("_", ".")).write_text(content, encoding="utf-8")
    return folder


def _run(project: Path, *arguments: str) -> int:
    args = build_parser().parse_args(["files-in-git", "--project-root", str(project), *arguments])
    code: int = args.func(args)
    return code


def test_every_file_on_the_remote_is_exit_0(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _loose(project, copy_txt="kept\n")
    assert _run(project, str(folder)) == 0
    out = capsys.readouterr().out
    assert "kept.txt" in out
    assert "1 file: 1 on a remote branch" in out


def test_a_file_git_does_not_hold_is_exit_1(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _loose(project, copy_txt="kept\n", own_txt="own words\n")
    assert _run(project, str(folder)) == 1
    out = capsys.readouterr().out
    assert "not in git" in out
    assert "own words" not in out


def test_protected_and_quarantined_files_are_named_not_judged(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _loose(project, a_shut="kept\n")
    (folder / "x-shut-DETAIL.md").write_text("kept\n", encoding="utf-8")
    assert _run(project, "--json", str(folder)) == 1
    files = json.loads(capsys.readouterr().out)["files"]
    assert [entry["held"] for entry in files] == ["unchecked", "unchecked"]


def test_a_config_that_cannot_be_read_opens_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _loose(project, copy_txt="kept\n")
    _configure(project, "5")
    assert _run(project, str(folder)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "protected" in captured.err


def test_a_missing_folder_is_exit_2(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, str(project / "missing")) == 2
    assert "missing" in capsys.readouterr().err


def test_an_empty_folder_says_so(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, str(_loose(project))) == 0
    assert "0 files" in capsys.readouterr().out


def test_a_line_break_in_a_name_stays_on_one_line(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _loose(project)
    (folder / "a\nb").write_text("kept\n", encoding="utf-8")
    assert _run(project, str(folder)) == 0
    assert len(capsys.readouterr().out.splitlines()) == 2
