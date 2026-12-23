"""``scratch retire --worktree <path> <entry>...`` removes only the entries the caller names (#1091).

Plain content in a worktree's scratch is kept unless it is named. Naming is the caller's value
call: it overrides "covered by no proof" and nothing else, so a tracked reference, a live,
protected or stuck entry, a keep marker, a repository, an entry that is itself a link, a
session directory and content that looks like credentials still refuse. Links inside a named
entry are removed as links, never followed.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import scratch_retire
from claude_code_hooks_daemon.core.scratch_own_plain import remove_inventory
from claude_code_hooks_daemon.core.scratch_worktree_dispose import (
    DisposeResult,
    dispose_worktree_scratch,
)
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_retire
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git
from tests.unit.core.test_scratch_worktree_dispose import (
    _SESSION_ID,
    _line,
    _plain_remove,
    _scratch,
    _session,
)
from tests.unit.core.test_scratch_worktree_dispose_rereview import _project_patterns

_OTHER_SESSION = "s-20261201T000000Z-bbbbbbbb"
_ELSEWHERE = {1: Path("/elsewhere")}


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-done"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    return path


def _named(
    gp: GitProject,
    worktree: Path,
    *names: str,
    dry_run: bool = False,
    allow_young: bool = False,
    cwds: dict[int, Path] | None = None,
    own_session: str | None = None,
    clock: Callable[[], float] | None = None,
) -> DisposeResult:
    # A file a test writes was changed just now; the default clock reads two hours ahead so the
    # five-minute rule is pinned only where a test sets the real clock.
    return dispose_worktree_scratch(
        gp.project,
        worktree,
        dry_run=dry_run,
        process_cwds=lambda: cwds or _ELSEWHERE,
        wall_clock=clock or (lambda: time.time() + 7200.0),
        named=names,
        allow_young=allow_young,
        own_session=own_session,
    )


def _file(worktree: Path, name: str, content: str = "a note\n") -> Path:
    path = _scratch(worktree) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def _other_session(worktree: Path) -> Path:
    path = _scratch(worktree) / _OTHER_SESSION
    path.mkdir(parents=True, exist_ok=True)
    return path


def _events(gp: GitProject) -> list[dict[str, Any]]:
    path = gp.project / "untracked" / "scratch-disposal-events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def _text(result: DisposeResult) -> str:
    return "\n".join(f"{line.entry}: {line.text}" for line in result.lines)


class TestNamedPlainEntriesGo:
    def test_two_named_old_plain_files_are_removed_and_the_worktree_then_goes(
        self, gp: GitProject, worktree: Path
    ) -> None:
        one = _file(worktree, "one.py")
        two = _file(worktree, "two.py")
        result = _named(gp, worktree, "one.py", "two.py")
        assert not result.refused
        assert not one.exists()
        assert not two.exists()
        assert _plain_remove(gp, worktree) == 0

    def test_a_file_that_is_not_named_is_kept_as_uncertain(
        self, gp: GitProject, worktree: Path
    ) -> None:
        named = _file(worktree, "named.py")
        other = _file(worktree, "other.py")
        result = _named(gp, worktree, "named.py")
        assert not named.exists()
        assert other.exists()
        assert "uncertain" in _line(result, "other.py").lower()

    def test_a_named_entry_inside_the_callers_own_session_is_removed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        note = session / "note.md"
        note.write_text("x\n")
        keep = session / "unnamed.md"
        keep.write_text("y\n")
        name = f"{session.name}/note.md"
        result = _named(gp, worktree, name, own_session=_SESSION_ID)
        # The session directory itself is still reported as kept (it is the caller's own).
        assert any(line.entry == name and line.disposed for line in result.lines)
        assert not note.exists()
        assert keep.exists()
        assert session.exists()

    def test_a_named_entry_in_a_session_that_is_provably_not_running_is_removed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        other = _other_session(worktree)
        (other / "note.md").write_text("x\n")
        result = _named(gp, worktree, f"{_OTHER_SESSION}/note.md")
        assert not result.refused
        assert not (other / "note.md").exists()


class TestYoungContent:
    def test_content_changed_a_minute_ago_is_kept_with_the_reason(
        self, gp: GitProject, worktree: Path
    ) -> None:
        note = _file(worktree, "note.md")
        result = _named(gp, worktree, "note.md", clock=time.time)
        assert result.refused
        assert note.exists()
        assert "minutes" in _line(result, "note.md")

    def test_now_waives_the_age(self, gp: GitProject, worktree: Path) -> None:
        note = _file(worktree, "note.md")
        result = _named(gp, worktree, "note.md", clock=time.time, allow_young=True)
        assert not result.refused
        assert not note.exists()


class TestNamingNeverOverrides:
    def test_a_nested_repository_is_kept(self, gp: GitProject, worktree: Path) -> None:
        run = _scratch(worktree) / "run"
        (run / "repo").mkdir(parents=True)
        git(run / "repo", "init", "-q", "-b", "main")
        commit_file(run / "repo", "notes.txt", "mine only\n")
        (run / "note.md").write_text("x\n")
        result = _named(gp, worktree, "run")
        assert result.refused
        assert (run / "note.md").exists()

    def test_a_link_inside_the_entry_is_unlinked_and_never_followed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        # As on the session route (#1050), a link is plain content: it goes, its target stays.
        outside = gp.tree.outside_dummy("precious.txt", b"mine")
        run = _scratch(worktree) / "run"
        run.mkdir(parents=True)
        (run / "note.md").write_text("x\n")
        (run / "door").symlink_to(outside)
        _named(gp, worktree, "run")
        assert outside.read_bytes() == b"mine"
        assert not run.exists()

    def test_a_keep_marker_keeps_the_entry(self, gp: GitProject, worktree: Path) -> None:
        run = _scratch(worktree) / "run"
        run.mkdir(parents=True)
        (run / "note.md").write_text("x\n")
        (run / ".scratch-keep").write_text("keep")
        result = _named(gp, worktree, "run")
        assert result.refused
        assert (run / "note.md").exists()

    def test_a_process_working_in_the_entry_keeps_it(
        self, gp: GitProject, worktree: Path
    ) -> None:
        run = _scratch(worktree) / "run"
        run.mkdir(parents=True)
        (run / "note.md").write_text("x\n")
        result = _named(gp, worktree, "run", cwds={1: run})
        assert result.refused
        assert (run / "note.md").exists()

    def test_a_tracked_reference_keeps_the_entry(self, gp: GitProject, worktree: Path) -> None:
        note = _file(worktree, "probe.md")
        commit_file(worktree, "docs/ref.md", "see untracked/scratch/probe.md\n")
        result = _named(gp, worktree, "probe.md")
        assert result.refused
        assert note.exists()


class TestDryRun:
    def test_a_dry_run_removes_nothing_and_says_would_retire_with_count_and_newest_change(
        self, gp: GitProject, worktree: Path
    ) -> None:
        note = _file(worktree, "note.md")
        result = _named(gp, worktree, "note.md", dry_run=True)
        assert not result.refused
        assert note.exists()
        text = _line(result, "note.md")
        assert "would retire" in text
        assert "named plain content, 1 path(s)" in text
        assert "newest change" in text


class TestNotFound:
    def test_a_named_entry_that_does_not_exist_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        _file(worktree, "real.md")
        result = _named(gp, worktree, "ghost.md")
        assert result.refused
        assert "not found" in _line(result, "ghost.md")


class TestR1NameValidation:
    @pytest.mark.parametrize(
        "name",
        ["../escape.md", "a/../b", "/etc/passwd", "a//b", "a/b/c", "", "./x", "./"],
    )
    def test_a_name_that_is_not_one_label_or_session_and_entry_is_refused(
        self, gp: GitProject, worktree: Path, name: str
    ) -> None:
        keep = _file(worktree, "keep.md")
        result = _named(gp, worktree, name)
        assert result.refused
        assert any(
            line.text.startswith("refused") and not line.disposed for line in result.lines
        )
        assert keep.exists()

    def test_a_name_that_is_a_link_is_never_followed_or_removed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        outside = gp.tree.outside_dummy("precious.txt", b"mine")
        link = _scratch(worktree) / "door"
        link.parent.mkdir(parents=True)
        link.symlink_to(outside)
        result = _named(gp, worktree, "door")
        assert result.refused
        assert outside.read_bytes() == b"mine"
        assert link.is_symlink()

    def test_a_session_directory_that_is_a_link_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        outside = gp.tree.outside_dummy("precious.txt", b"mine")
        link = _scratch(worktree) / _OTHER_SESSION
        link.parent.mkdir(parents=True)
        link.symlink_to(outside.parent)
        result = _named(gp, worktree, f"{_OTHER_SESSION}/precious.txt")
        assert result.refused
        assert outside.read_bytes() == b"mine"

    def test_a_target_that_resolves_outside_the_scratch_root_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        outside = gp.tree.outside_dummy("precious.txt", b"mine")
        session = _other_session(worktree)
        (session / "inner").symlink_to(outside.parent)
        result = _named(gp, worktree, f"{_OTHER_SESSION}/inner")
        assert result.refused
        assert outside.read_bytes() == b"mine"


class TestR2PinnedAndMasked:
    def test_an_entry_holding_a_path_the_projects_patterns_protect_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        _project_patterns(gp, "*.zzprivate")
        run = _scratch(worktree) / "run"
        run.mkdir(parents=True)
        (run / "data.zzprivate").write_text("value\n")
        (run / "note.md").write_text("x\n")
        result = _named(gp, worktree, "run")
        assert result.refused
        assert (run / "data.zzprivate").exists()
        assert (run / "note.md").exists()

    def test_an_entry_with_credentials_looking_parts_is_not_eligible_on_the_plain_route(
        self, gp: GitProject, worktree: Path
    ) -> None:
        run = _scratch(worktree) / "run"
        (run / ".aws").mkdir(parents=True)
        (run / ".aws" / "token.txt").write_text("TOPSEKRIT-value-7f3a")
        (run / "note.md").write_text("x\n")
        result = _named(gp, worktree, "run")
        assert result.refused
        assert (run / ".aws" / "token.txt").exists()
        assert (run / "note.md").exists()
        assert "TOPSEKRIT" not in _text(result)


class TestR3SessionDirectoriesThatAreHeld:
    def test_an_entry_in_another_live_session_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        other = _other_session(worktree)
        (other / "note.md").write_text("x\n")
        result = _named(gp, worktree, f"{_OTHER_SESSION}/note.md", cwds={1: other})
        assert result.refused
        assert (other / "note.md").exists()

    def test_an_entry_in_a_keep_marked_session_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        other = _other_session(worktree)
        (other / "note.md").write_text("x\n")
        (other / ".scratch-keep").write_text("keep")
        result = _named(gp, worktree, f"{_OTHER_SESSION}/note.md")
        assert result.refused
        assert (other / "note.md").exists()

    def test_an_entry_in_a_session_that_goes_live_at_the_last_moment_is_kept(
        self, gp: GitProject, worktree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other = _other_session(worktree)
        note = other / "note.md"
        note.write_text("x\n")
        real = scratch_retire._last_moment_in_use

        def marked_then_read(*args: Any, **kwargs: Any) -> Any:
            (other / ".scratch-keep").write_text("keep")
            return real(*args, **kwargs)

        monkeypatch.setattr(scratch_retire, "_last_moment_in_use", marked_then_read)
        result = _named(gp, worktree, f"{_OTHER_SESSION}/note.md")
        assert result.refused
        assert note.exists()

    def test_the_callers_own_keep_marked_session_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        (session / "note.md").write_text("x\n")
        (session / ".scratch-keep").write_text("keep")
        result = _named(gp, worktree, f"{session.name}/note.md", own_session=_SESSION_ID)
        assert result.refused
        assert (session / "note.md").exists()


class TestR4TheWorktreeStillComesFirst:
    def test_the_main_checkout_is_refused_with_names(self, gp: GitProject) -> None:
        mine = gp.project / "untracked" / "scratch" / "note.md"
        mine.parent.mkdir(parents=True, exist_ok=True)
        mine.write_text("x\n")
        result = _named(gp, gp.project, "note.md")
        assert result.refused
        assert "main checkout" in _text(result)
        assert mine.exists()

    def test_an_unregistered_directory_is_refused_with_names(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        stray = tmp_path / "stray"
        note = stray / "untracked" / "scratch" / "note.md"
        note.parent.mkdir(parents=True)
        note.write_text("x\n")
        result = _named(gp, stray, "note.md")
        assert result.refused
        assert "not a registered" in _text(result)
        assert note.exists()


class TestR5OnlyTheJudgedNodesGo:
    def test_a_file_added_between_judging_and_deleting_survives_and_the_line_says_so(
        self, gp: GitProject, worktree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        run = _scratch(worktree) / "run"
        run.mkdir(parents=True)
        (run / "old.md").write_text("x\n")
        def add_then_remove(base: Path, nodes: Sequence[Any]) -> Any:
            (base / "run" / "late.md").write_text("added late\n")
            return remove_inventory(base, nodes)

        monkeypatch.setattr(scratch_retire, "remove_inventory", add_then_remove)
        result = _named(gp, worktree, "run")
        assert (run / "late.md").read_text() == "added late\n"
        assert not (run / "old.md").exists()
        assert "changed since judged" in _line(result, "run")


class TestR6TheEventLine:
    def test_it_names_the_worktree_the_label_the_count_and_the_caller(
        self, gp: GitProject, worktree: Path
    ) -> None:
        _file(worktree, "note.md")
        _named(gp, worktree, "note.md")
        event = _events(gp)[-1]
        assert event["worktree"] == str(worktree)
        assert event["label"] == "note.md"
        assert event["nodes"] == 1
        assert "named by caller" in json.dumps(event)

    def test_the_result_line_says_named_by_caller(self, gp: GitProject, worktree: Path) -> None:
        _file(worktree, "note.md")
        result = _named(gp, worktree, "note.md")
        assert "named by caller" in _line(result, "note.md")


class TestSessionDirectoriesAndRecords:
    def test_a_bare_name_that_is_the_callers_own_session_directory_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        result = _named(gp, worktree, session.name, own_session=_SESSION_ID)
        assert "a session directory, see #1073" in _line(result, session.name)
        assert session.exists()

    def test_a_bare_name_that_is_another_sessions_directory_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        other = _other_session(worktree)
        (other / "note.md").write_text("x\n")
        result = _named(gp, worktree, _OTHER_SESSION)
        assert "refused: a session directory, see #1073" in _line(result, _OTHER_SESSION)
        assert (other / "note.md").exists()

    @pytest.mark.parametrize("record", [".scratch-session.json", ".scratch-keep"])
    def test_a_session_record_can_never_be_named_at_either_level(
        self, gp: GitProject, worktree: Path, record: str
    ) -> None:
        session = _session(worktree)
        (_scratch(worktree) / record).write_text("x")
        top = _named(gp, worktree, record, own_session=_SESSION_ID)
        assert "refused: session record" in _line(top, record)
        assert (_scratch(worktree) / record).exists()
        inner = f"{session.name}/{record}"
        (session / record).write_text("x")
        nested = _named(gp, worktree, inner, own_session=_SESSION_ID)
        assert "refused: session record" in _line(nested, inner)
        assert (session / record).exists()


    def test_a_named_dir_holding_a_session_record_under_another_name_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        # The bare-name session refusal goes by name pattern; a directory that holds a real
        # session record under a name the pattern does not match must still never go whole.
        manifest = (_session(worktree) / ".scratch-session.json").read_text()
        odd = _scratch(worktree) / "notes-dir"
        odd.mkdir()
        (odd / ".scratch-session.json").write_text(manifest)
        (odd / "old.md").write_text("x\n")
        result = _named(gp, worktree, "notes-dir", allow_young=True)
        assert (odd / ".scratch-session.json").exists()
        assert (odd / "old.md").exists()
        assert not any(line.disposed and "notes-dir" in line.entry for line in result.lines)


class TestTheVerbAndItsHelp:
    def test_the_help_says_plain_content_is_kept_unless_named(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch", "retire", "--help"])
        text = " ".join(capsys.readouterr().out.split())
        assert "kept unless you name it" in text
        assert 'overrides "covered by no proof" and nothing else' in text

    def test_the_help_says_only_an_entry_that_is_itself_a_link_refuses(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch", "retire", "--help"])
        text = " ".join(capsys.readouterr().out.split())
        assert "an entry that is itself a link" in text
        assert "links inside a named entry are removed as links, never followed" in text
        assert "a repository, a link and content" not in text

    def test_the_cli_takes_names_with_worktree_and_passes_now_through(
        self, gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        note = _file(worktree, "note.md")
        args = argparse.Namespace(
            project_root=gp.project,
            entries=["note.md"],
            worktree=str(worktree),
            dry_run=False,
            now=True,
        )
        code = cmd_scratch_retire(args, environ={}, process_cwds=lambda: _ELSEWHERE)
        assert code == 0
        assert not note.exists()
        assert "note.md" in capsys.readouterr().out

    def test_the_cli_without_now_keeps_young_content(
        self, gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        note = _file(worktree, "note.md")
        args = argparse.Namespace(
            project_root=gp.project,
            entries=["note.md"],
            worktree=str(worktree),
            dry_run=False,
            now=False,
        )
        assert cmd_scratch_retire(args, environ={}, process_cwds=lambda: _ELSEWHERE) == 1
        assert note.exists()
        shown = capsys.readouterr()
        assert "minutes" in shown.out + shown.err
