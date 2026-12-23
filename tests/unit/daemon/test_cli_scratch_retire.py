"""`hooks-daemon scratch retire` (GitHub #858): the verb around ``retire_entries``.

The verdicts and refusals are pinned in ``tests/unit/core/test_scratch_retire.py``; these
tests cover the wiring: the parser, the session found by ``CLAUDE_CODE_SESSION_ID``, the
printed line per entry and the exit code.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.support.scratch_tree import build_git_project

from claude_code_hooks_daemon.core.scratch_session import new_entry, resolve_session_dir
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_retire

_SID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_OTHER_SID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    project = build_git_project(tmp_path).project
    (project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return project


def _new(project: Path, name: str, sid: str = _SID) -> Path:
    # A recorded entry in the session directory, made the old way: scratch new now makes TTL
    # entries, and retire (to go with the old verdict machinery) still judges recorded ones.
    scratch = project / "untracked" / "scratch"
    session = resolve_session_dir(
        scratch, scratch, sid, now=datetime.now(UTC), checkout=str(project), branch=None
    )
    return new_entry(session, name, now=datetime.now(UTC), purpose=None, plan=None, ttl_hours=None)


def _retire(
    project: Path,
    *entries: str,
    dry_run: bool = False,
    sid: str | None = _SID,
    now: bool = False,
) -> int:
    args = argparse.Namespace(project_root=project, entries=list(entries), dry_run=dry_run, now=now)
    environ = {} if sid is None else {"CLAUDE_CODE_SESSION_ID": sid}
    return cmd_scratch_retire(
        args, environ=environ, cwd=project, process_cwds=lambda: {1: Path("/elsewhere")}
    )


class TestParser:
    def test_it_parses_entries_and_dry_run(self) -> None:
        args = build_parser().parse_args(["scratch", "retire", "a", "b", "--dry-run"])
        assert args.func is cmd_scratch_retire
        assert (args.entries, args.dry_run) == (["a", "b"], True)

    def test_dry_run_defaults_off_and_an_entry_or_a_worktree_is_required(self) -> None:
        # Entries are optional at parse time since ``--worktree`` (GitHub #596): the verb itself
        # refuses neither (see test_cli_scratch_retire_worktree).
        args = build_parser().parse_args(["scratch", "retire", "a"])
        assert args.dry_run is False
        assert args.worktree is None
        bare = build_parser().parse_args(["scratch", "retire", "--worktree", "/x"])
        assert bare.entries == []
        assert bare.worktree == "/x"


class TestNowFlag:
    def test_the_parser_reads_now(self) -> None:
        assert build_parser().parse_args(["scratch", "retire", "a", "--now"]).now is True
        assert build_parser().parse_args(["scratch", "retire", "a"]).now is False

    def test_now_retires_young_plain_content_and_its_line_says_it_is_final(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        entry = _new(project, "notes")
        (entry / "note.md").write_text("a note\n")
        capsys.readouterr()
        assert _retire(project, "notes") == 1
        assert entry.exists()
        assert _retire(project, "notes", now=True) == 0
        assert "no archive" in capsys.readouterr().out
        assert not entry.exists()

    def test_the_help_says_the_removal_is_final(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch", "retire", "--help"])
        text = " ".join(capsys.readouterr().out.split())
        assert "no archive" in text
        assert "--now" in text


class TestRetire:
    def test_it_deletes_a_finished_entry_prints_one_line_and_exits_zero(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        entry = _new(project, "probe")
        (entry / "run.log").write_text("noise\n")
        capsys.readouterr()
        assert _retire(project, "probe") == 0
        out = capsys.readouterr().out.strip().splitlines()
        assert len(out) == 1
        assert "probe" in out[0]
        assert "retired" in out[0]
        assert not entry.exists()

    def test_a_relative_path_is_read_from_the_cwd_the_command_was_given(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        entry = _new(project, "probe")
        (entry / "run.log").write_text("noise\n")
        capsys.readouterr()
        assert Path.cwd() != project
        relative = entry.relative_to(project)
        assert _retire(project, str(relative)) == 0
        assert not entry.exists()

    def test_a_refusal_is_named_and_the_exit_code_is_non_zero(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        good = _new(project, "good")
        (good / "run.log").write_text("noise\n")
        work = _new(project, "work")
        (work / "draft.py").write_text("def unfinished():\n    return 42\n")
        capsys.readouterr()
        assert _retire(project, "work", "good") == 1
        out = capsys.readouterr().out.strip().splitlines()
        assert len(out) == 2
        assert "work" in out[0]
        assert "--now" in out[0]
        assert "retired" in out[1]
        assert work.exists()
        assert not good.exists()

    def test_dry_run_deletes_nothing_and_exits_zero(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        entry = _new(project, "probe")
        (entry / "run.log").write_text("noise\n")
        capsys.readouterr()
        assert _retire(project, "probe", dry_run=True) == 0
        assert "would retire" in capsys.readouterr().out
        assert (entry / "run.log").exists()

    def test_another_sessions_entry_is_refused(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _new(project, "mine")
        theirs = _new(project, "theirs", sid=_OTHER_SID)
        (theirs / "run.log").write_text("noise\n")
        capsys.readouterr()
        assert _retire(project, str(theirs)) == 1
        assert (theirs / "run.log").exists()

    def test_a_session_with_no_directory_is_refused(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _retire(project, "probe") == 1
        assert "no session directory" in capsys.readouterr().err

    def test_a_missing_session_id_is_refused(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _retire(project, "probe", sid=None) == 1
        assert "refused" in capsys.readouterr().err
