"""A session retires its own named scratch entries now (GitHub #858).

A real git project and the real sweep verdicts, as ``scratch-sweep-apply`` runs them. The
difference under test: only the caller's own session directory is acted on, the TTL and the
"skip the running session" rule are ignored, and every entry that is not proven to hold no
value is refused with its reason.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_retire import RetireResult, retire_entries
from claude_code_hooks_daemon.core.scratch_verdict import Verdict
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from tests.support.scratch_tree import GitProject, build_git_project, commit_file

_SESSION = "s-20200101T000000Z-aaaaaaaa"
_OTHER = "s-20200101T000000Z-bbbbbbbb"


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _retire(
    gp: GitProject,
    *entries: str,
    dry_run: bool = False,
    cwds: dict[int, Path] | None = None,
    session: str = _SESSION,
) -> RetireResult:
    return retire_entries(
        gp.project,
        gp.tree.root / session,
        list(entries),
        dry_run=dry_run,
        process_cwds=lambda: cwds or {1: Path("/elsewhere")},
    )


def _fake_process(proc: Path, pid: int, *, ppid: int, cwd: Path) -> None:
    """A ``/proc/<pid>`` with a working directory and a stat line naming its parent."""
    entry = proc / str(pid)
    entry.mkdir(parents=True, exist_ok=True)
    link = entry / "cwd"
    if link.is_symlink():
        link.unlink()
    link.symlink_to(cwd)
    (entry / "stat").write_text(f"{pid} (my shell) S {ppid} 1 1 0\n", encoding="utf-8")


def _line(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


def _own(gp: GitProject, rel: str, content: bytes = b"noise\n") -> Path:
    return gp.tree.file(f"{_SESSION}/{rel}", content)


class TestDeletes:
    def test_a_disposable_file_entry_is_deleted_while_young(self, gp: GitProject) -> None:
        path = _own(gp, "done.log")
        result = _retire(gp, "done.log")
        assert not result.refused
        assert not path.exists()
        assert "retired" in _line(result, "done.log")

    def test_a_disposable_directory_entry_is_deleted(self, gp: GitProject) -> None:
        _own(gp, "run/sub/a.log")
        result = _retire(gp, "run")
        assert not result.refused
        assert not (gp.tree.root / _SESSION / "run").exists()

    def test_several_entries_get_one_line_each_and_the_rest_stay(self, gp: GitProject) -> None:
        _own(gp, "a.log")
        _own(gp, "b.log")
        keep = _own(gp, "c.log")
        result = _retire(gp, "a.log", "b.log")
        assert [line.entry for line in result.lines] == ["a.log", "b.log"]
        assert keep.exists()

    def test_the_disposal_event_line_is_written(self, gp: GitProject) -> None:
        _own(gp, "done.log")
        _retire(gp, "done.log")
        events = gp.project / "untracked" / "scratch-disposal-events.jsonl"
        event = json.loads(events.read_text().splitlines()[-1])
        assert event["event"] == "scratch-delete"
        assert event["path"] == str(gp.tree.root / _SESSION / "done.log")
        assert event["reason"] == "retire"

    def test_a_path_inside_the_session_directory_names_the_entry(self, gp: GitProject) -> None:
        path = _own(gp, "done.log")
        result = _retire(gp, str(path))
        assert not result.refused
        assert not path.exists()


class TestRefusalNamesTheRealCause:
    def test_an_unsearchable_name_is_not_blamed_on_the_ttl(self, gp: GitProject) -> None:
        path = _own(gp, "a b.log")
        result = _retire(gp, "a b.log")
        text = _line(result, "a b.log")
        assert path.exists()
        assert "within its TTL" not in text
        assert "name" in text
        assert "searched" in text or "search" in text


class TestDeletionErrors:
    def test_a_failed_deletion_of_an_entry_named_with_a_colon_gets_its_own_line(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _own(gp, "run: v2.log")
        _own(gp, "done.log")

        def refuse(fd: int, name: str) -> None:
            raise OSError(f"cannot remove {name}")

        monkeypatch.setattr(
            "claude_code_hooks_daemon.core.scratch_deletion.delete_unarchived", refuse
        )
        # The sweep's own ladder holds an odd name such as this one for another reason; what is
        # under test is the verb's handling of a deletion error, so the verdict is fixed.
        monkeypatch.setattr(
            "claude_code_hooks_daemon.core.scratch_retire.pending_verdict",
            lambda row: Verdict.DISPOSABLE,
        )
        result = _retire(gp, "run: v2.log", "done.log")
        assert [line.entry for line in result.lines] == ["run: v2.log", "done.log"]
        assert all(not line.retired for line in result.lines)
        assert "not deleted: cannot remove run: v2.log" in _line(result, "run: v2.log")


class TestDryRun:
    def test_it_judges_and_reports_but_deletes_nothing(self, gp: GitProject) -> None:
        path = _own(gp, "done.log")
        result = _retire(gp, "done.log", dry_run=True)
        assert path.exists()
        assert not result.refused
        assert "would retire" in _line(result, "done.log")
        assert not (gp.project / "untracked" / "scratch-disposal-events.jsonl").exists()

    def test_it_still_reports_a_refusal(self, gp: GitProject) -> None:
        _own(gp, "work.py", b"def unfinished():\n    return 42\n")
        result = _retire(gp, "work.py", dry_run=True)
        assert result.refused


class TestRefusesWhereTheEntryIs:
    def test_an_entry_of_another_sessions_directory(self, gp: GitProject) -> None:
        other = gp.tree.file(f"{_OTHER}/theirs.log", b"noise\n")
        _own(gp, "mine.log")
        result = _retire(gp, str(other))
        assert result.refused
        assert other.exists()
        assert "not directly inside" in _line(result, str(other))

    def test_a_path_outside_scratch(self, gp: GitProject) -> None:
        outside = gp.tree.outside_dummy("x.log")
        result = _retire(gp, str(outside))
        assert result.refused
        assert outside.exists()

    def test_dot_dot_traversal(self, gp: GitProject) -> None:
        victim = gp.tree.file("top.log", b"noise\n")
        _own(gp, "mine.log")
        result = _retire(gp, "../top.log", f"{_SESSION}/../top.log")
        assert result.refused
        assert all(not line.retired for line in result.lines)
        assert victim.exists()

    def test_the_scratch_root_and_the_session_directory_itself(self, gp: GitProject) -> None:
        _own(gp, "mine.log")
        result = _retire(gp, str(gp.tree.root), str(gp.tree.root / _SESSION), ".")
        assert result.refused
        assert (gp.tree.root / _SESSION / "mine.log").exists()

    def test_a_symlink_entry_that_escapes_the_session_directory(self, gp: GitProject) -> None:
        target = gp.tree.outside_dummy("precious.txt")
        gp.tree.symlink(f"{_SESSION}/link", target)
        result = _retire(gp, "link")
        assert result.refused
        assert target.exists()
        assert (gp.tree.root / _SESSION / "link").is_symlink()

    def test_a_path_through_a_symlinked_directory_that_escapes(self, gp: GitProject) -> None:
        victim = gp.tree.outside_dummy("precious.txt")
        gp.tree.symlink(f"{_SESSION}/door", gp.tree.outside)
        result = _retire(gp, f"{gp.tree.root / _SESSION / 'door' / 'precious.txt'}")
        assert result.refused
        assert victim.exists()

    def test_the_session_manifest_is_not_an_entry(self, gp: GitProject) -> None:
        manifest = _own(gp, ".scratch-session.json", b"{}")
        _own(gp, "mine.log")
        result = _retire(gp, manifest.name)
        assert result.refused
        assert manifest.exists()

    def test_a_missing_entry(self, gp: GitProject) -> None:
        _own(gp, "mine.log")
        result = _retire(gp, "nothing.log")
        assert result.refused
        assert "no such entry" in _line(result, "nothing.log")


class TestRefusesWhatIsNotProvenDisposable:
    def test_a_keep_marker(self, gp: GitProject) -> None:
        _own(gp, "pinned/a.log")
        _own(gp, "pinned/.scratch-keep", b"keep\n")
        result = _retire(gp, "pinned")
        assert result.refused
        assert (gp.tree.root / _SESSION / "pinned" / "a.log").exists()
        assert "KEPT" in _line(result, "pinned")

    def test_a_repository_with_an_unpushed_commit(self, gp: GitProject) -> None:
        clone = gp.clone(f"{_SESSION}/repo")
        commit_file(clone, "new.txt", "unpushed\n")
        result = _retire(gp, "repo")
        assert result.refused
        assert clone.exists()

    def test_a_nested_repository_two_levels_down_with_an_unpushed_commit(
        self, gp: GitProject
    ) -> None:
        clone = gp.clone(f"{_SESSION}/holder/deeper/repo")
        commit_file(clone, "new.txt", "unpushed\n")
        result = _retire(gp, "holder")
        assert result.refused
        assert clone.exists()

    def test_a_dirty_repository(self, gp: GitProject) -> None:
        clone = gp.clone(f"{_SESSION}/repo")
        (clone / "wip.txt").write_text("not committed\n")
        result = _retire(gp, "repo")
        assert result.refused
        assert (clone / "wip.txt").exists()

    def test_an_entry_a_tracked_file_names(self, gp: GitProject) -> None:
        commit_file(gp.project, "docs/ref.md", f"evidence in untracked/scratch/{_SESSION}/ev.log\n")
        evidence = _own(gp, "ev.log", b"the run that proved it\n")
        result = _retire(gp, "ev.log")
        assert result.refused
        assert evidence.exists()
        assert "REFERENCED" in _line(result, "ev.log")

    def test_an_entry_in_use_by_a_process_working_directory(self, gp: GitProject) -> None:
        busy = _own(gp, "busy/a.log")
        result = _retire(gp, "busy", cwds={1: busy.parent})
        assert result.refused
        assert busy.exists()
        assert "in use" in _line(result, "busy")

    def test_another_process_working_in_the_session_directory_holds_its_entries(
        self, gp: GitProject
    ) -> None:
        # A process whose cwd is the session directory may be writing ``out/`` by relative path.
        out = _own(gp, "out/a.log")
        result = _retire(gp, "out", cwds={4242: gp.tree.root / _SESSION})
        assert result.refused
        assert out.exists()
        assert "in use" in _line(result, "out")

    def test_a_waiting_ancestor_in_the_session_directory_does_not_hold_but_a_sibling_does(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        # The shell that runs ``retire`` has cd'd into the session directory and is blocked
        # waiting on us; a background writer in the same directory is not our ancestor.
        session = gp.tree.root / _SESSION
        out = _own(gp, "out/a.log")
        proc = tmp_path / "fakeproc"
        _fake_process(proc, 900, ppid=800, cwd=tmp_path)
        _fake_process(proc, 800, ppid=700, cwd=session)
        _fake_process(proc, 700, ppid=1, cwd=session)
        _fake_process(proc, 2, ppid=0, cwd=tmp_path)
        result = retire_entries(
            gp.project, session, ["out"], proc_root=proc, own_pid=900, cwd=session
        )
        assert not result.refused
        assert not out.exists()

        again = _own(gp, "out/b.log")
        _fake_process(proc, 5000, ppid=1, cwd=session)
        result = retire_entries(
            gp.project, session, ["out"], proc_root=proc, own_pid=900, cwd=session
        )
        assert result.refused
        assert again.exists()
        assert "5000" in _line(result, "out")

    def test_a_waiting_ancestor_with_a_file_open_inside_the_entry_still_holds_it(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        # ``exec 3>out/run.log`` in the parent shell: the ancestor's open file is the entry's own hold.
        session = gp.tree.root / _SESSION
        out = _own(gp, "out/run.log")
        proc = tmp_path / "fakeproc"
        _fake_process(proc, 900, ppid=800, cwd=tmp_path)
        _fake_process(proc, 800, ppid=1, cwd=tmp_path)
        (proc / "800" / "fd").mkdir()
        (proc / "800" / "fd" / "3").symlink_to(out)
        result = retire_entries(
            gp.project, session, ["out"], proc_root=proc, own_pid=900, cwd=session
        )
        assert result.refused
        assert out.exists()
        assert "in use" in _line(result, "out")

    def test_a_waiting_ancestor_working_inside_the_entry_still_holds_it(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        session = gp.tree.root / _SESSION
        out = _own(gp, "out/run.log")
        proc = tmp_path / "fakeproc"
        _fake_process(proc, 900, ppid=800, cwd=tmp_path)
        _fake_process(proc, 800, ppid=1, cwd=out.parent)
        result = retire_entries(
            gp.project, session, ["out"], proc_root=proc, own_pid=900, cwd=session
        )
        assert result.refused
        assert out.exists()
        assert "in use" in _line(result, "out")

    def test_a_relative_path_is_read_from_the_injected_cwd(self, gp: GitProject) -> None:
        path = _own(gp, "done.log")
        assert Path.cwd() != gp.tree.root / _SESSION
        result = retire_entries(
            gp.project,
            gp.tree.root / _SESSION,
            ["./done.log"],
            process_cwds=lambda: {1: Path("/elsewhere")},
            cwd=gp.tree.root / _SESSION,
        )
        assert not result.refused
        assert not path.exists()

    def test_an_entry_in_use_by_a_recorded_background_command(self, gp: GitProject) -> None:
        busy = _own(gp, "busy/a.log")
        record = {"command": f"tail -f {busy.parent}/a.log", "pid": os.getpid()}
        records = get_untracked_dir(gp.project)
        records.mkdir(parents=True, exist_ok=True)
        (records / "background-processes.jsonl").write_text(json.dumps(record) + "\n")
        result = _retire(gp, "busy")
        assert result.refused
        assert busy.exists()

    def test_content_that_cannot_be_read_is_refused_not_skipped(self, gp: GitProject) -> None:
        _own(gp, "ent/a.log")
        _own(gp, "ent/locked/b.log")
        result = retire_entries(
            gp.project,
            gp.tree.root / _SESSION,
            ["ent"],
            scandir=gp.tree.refusing_scandir(f"{_SESSION}/ent/locked"),
            process_cwds=lambda: {1: Path("/elsewhere")},
        )
        assert result.refused
        assert (gp.tree.root / _SESSION / "ent" / "locked" / "b.log").exists()

    def test_a_young_entry_no_proof_covers_is_refused_until_it_is_quiet(
        self, gp: GitProject
    ) -> None:
        # Plain content is retirable once quiet for five minutes (#1050); a fresh one is not.
        path = _own(gp, "work.py", b"def unfinished():\n    return 42\n")
        result = _retire(gp, "work.py")
        assert result.refused
        assert path.exists()
        assert "--now" in _line(result, "work.py")

    def test_a_refusal_does_not_stop_the_other_entries(self, gp: GitProject) -> None:
        _own(gp, "work.py", b"def unfinished():\n    return 42\n")
        good = _own(gp, "done.log")
        result = _retire(gp, "work.py", "done.log")
        assert result.refused
        assert not good.exists()
        assert (gp.tree.root / _SESSION / "work.py").exists()


class TestJudgesFresh:
    def test_a_cached_incomplete_inventory_is_never_read(self, gp: GitProject) -> None:
        inventory = gp.project / "untracked" / "scratch-inventory.json"
        inventory.write_text(
            json.dumps({"complete": False, "entries": [{"name": _SESSION, "verdict": "STUCK"}]})
        )
        path = _own(gp, "done.log")
        result = _retire(gp, "done.log")
        assert not result.refused
        assert not path.exists()

    def test_an_incomplete_classification_refuses_every_entry(self, gp: GitProject) -> None:
        path = _own(gp, "done.log")
        result = retire_entries(
            gp.project,
            gp.tree.root / _SESSION,
            ["done.log"],
            process_cwds=lambda: {},
        )
        assert result.refused
        assert path.exists()

    def test_a_session_directory_outside_the_scratch_root_is_refused(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path / "outside" / _SESSION
        elsewhere.mkdir()
        (elsewhere / "a.log").write_text("noise\n")
        result = retire_entries(
            gp.project, elsewhere, ["a.log"], process_cwds=lambda: {1: Path("/elsewhere")}
        )
        assert result.refused
        assert (elsewhere / "a.log").exists()
