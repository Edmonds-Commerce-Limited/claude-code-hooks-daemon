"""``scratch retire`` removes the caller's own plain scratch content (GitHub #1050).

A plain file a session wrote matches no no-value proof, so the sweep holds it (UNCERTAIN) for
ever. Retire ALONE accepts such an entry, when every node is a regular file, a link or a
directory, and deletes only the inventory it judged, never following a link.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from claude_code_hooks_daemon.core import scratch_retire
from claude_code_hooks_daemon.core.scratch_apply import apply_expired_scratch
from claude_code_hooks_daemon.core.scratch_clock import EntryAge
from claude_code_hooks_daemon.core.scratch_references import References
from claude_code_hooks_daemon.core.scratch_retire import RetireResult, retire_entries
from claude_code_hooks_daemon.core.scratch_verdict import Verdict, judge
from claude_code_hooks_daemon.core.scratch_walk import EntryStats, Node, NodeKind
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.bounded_walk import finished
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git

_SESSION = "s-20200101T000000Z-aaaaaaaa"
_OTHER = "s-20200101T000000Z-bbbbbbbb"
_OLD = time.time() - 3600.0
_DUE = EntryAge(age_seconds=48 * 3600.0, due=True, lifetime_exceeded=None)
_FRESH = EntryAge(age_seconds=60.0, due=False, lifetime_exceeded=None)
_NOBODY = References(())


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _retire(
    gp: GitProject,
    *entries: str,
    dry_run: bool = False,
    allow_young: bool = False,
    cwds: Callable[[], dict[int, Path]] | None = None,
    session: str = _SESSION,
    clock: Callable[[], float] | None = None,
) -> RetireResult:
    # A file a test writes has a change time of now, which no test can set back, so the
    # default clock reads two hours ahead: the young-content guard is pinned in TestYoungContent.
    return retire_entries(
        gp.project,
        gp.tree.root / session,
        list(entries),
        dry_run=dry_run,
        allow_young=allow_young,
        process_cwds=cwds or (lambda: {1: Path("/elsewhere")}),
        wall_clock=clock or (lambda: time.time() + 7200.0),
    )


def _line(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


def _plain(gp: GitProject, rel: str, content: bytes = b"a note\n") -> Path:
    """A plain file of the session, with the whole entry made old (a finished entry)."""
    path = gp.tree.file(f"{_SESSION}/{rel}", content)
    gp.tree.set_tree_mtime(f"{_SESSION}/{rel.split('/')[0]}", _OLD)
    return path


def _events(gp: GitProject) -> list[dict[str, Any]]:
    path = gp.project / "untracked" / "scratch-disposal-events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


class TestAPlainEntryRetires:
    def test_a_782_byte_note_is_retired(self, gp: GitProject) -> None:
        note = _plain(gp, "note.md", b"n" * 782)
        result = _retire(gp, "note.md")
        assert not result.refused
        assert not note.exists()
        assert "no archive" in _line(result, "note.md")

    def test_a_directory_of_files_and_an_empty_directory_is_retired(self, gp: GitProject) -> None:
        _plain(gp, "work/a.txt")
        _plain(gp, "work/deep/b.txt")
        gp.tree.directory(f"{_SESSION}/work/empty")
        gp.tree.set_tree_mtime(f"{_SESSION}/work", _OLD)
        result = _retire(gp, "work")
        assert not result.refused
        assert not (gp.tree.root / _SESSION / "work").exists()

    def test_a_link_is_unlinked_and_its_target_survives(self, gp: GitProject) -> None:
        target = gp.tree.outside / "kept-dir"
        target.mkdir()
        precious = target / "precious.txt"
        precious.write_text("do not touch\n")
        _plain(gp, "mix/note.txt")
        gp.tree.symlink(f"{_SESSION}/mix/door", target)
        gp.tree.set_tree_mtime(f"{_SESSION}/mix", _OLD)
        result = _retire(gp, "mix")
        assert not result.refused
        assert not (gp.tree.root / _SESSION / "mix").exists()
        assert precious.read_text() == "do not touch\n"

    def test_a_dry_run_says_would_retire_and_deletes_nothing(self, gp: GitProject) -> None:
        note = _plain(gp, "note.md")
        result = _retire(gp, "note.md", dry_run=True)
        assert not result.refused
        assert "would retire" in _line(result, "note.md")
        assert note.exists()

    def test_the_event_line_carries_the_reason_and_the_inventory_digest(
        self, gp: GitProject
    ) -> None:
        _plain(gp, "work/a.txt", b"12345")
        _plain(gp, "work/b.txt", b"123")
        _retire(gp, "work")
        event = _events(gp)[-1]
        inventory = [("work", 0), ("work/a.txt", 5), ("work/b.txt", 3)]
        listing = "".join(f"{path}\0{size}\n" for path, size in inventory)
        assert event["reason"] == "retire-own-plain"
        assert event["event"] == "scratch-delete"
        assert event["entry"] == "work"
        assert event["nodes"] == 3
        assert event["size_bytes"] == 8
        assert event["inventory_sha256"] == hashlib.sha256(listing.encode()).hexdigest()
        assert "12345" not in json.dumps(event)

    def test_a_disposable_entry_keeps_the_retire_reason(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        _retire(gp, "done.log")
        assert _events(gp)[-1]["reason"] == "retire"


class TestWhatStaysRefused:
    def test_a_repository_with_an_object_store(self, gp: GitProject) -> None:
        repo = gp.standalone(f"{_SESSION}/repo")
        gp.tree.set_tree_mtime(f"{_SESSION}/repo", _OLD)
        result = _retire(gp, "repo")
        assert result.refused
        assert repo.exists()

    def test_a_linked_worktree_names_the_worktree_route(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        origin = tmp_path / "elsewhere-repo"
        origin.mkdir()
        git(origin, "init", "-q", "-b", "main")
        commit_file(origin, "a.txt", "a\n")
        entry = gp.tree.root / _SESSION / "wt"
        git(origin, "worktree", "add", "-q", "-b", "side", str(entry))
        _plain(gp, "wt/note.txt")
        result = _retire(gp, "wt")
        assert result.refused
        assert entry.exists()

    def test_a_bare_repository_shape(self, gp: GitProject) -> None:
        _plain(gp, "bare/HEAD", b"ref: refs/heads/main\n")
        _plain(gp, "bare/objects/ab/cdef", b"object")
        _plain(gp, "bare/refs/heads/main", b"0" * 40)
        result = _retire(gp, "bare")
        assert result.refused
        assert (gp.tree.root / _SESSION / "bare" / "HEAD").exists()

    def test_a_named_pipe(self, gp: GitProject) -> None:
        note = _plain(gp, "pipes/note.txt")
        gp.tree.fifo(f"{_SESSION}/pipes/fifo")
        gp.tree.set_tree_mtime(f"{_SESSION}/pipes", _OLD)
        result = _retire(gp, "pipes")
        assert result.refused
        assert note.exists()

    def test_a_node_on_another_device(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        note = _plain(gp, "split/sub/b.txt")
        real = os.lstat

        def lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
            info = real(path, *args, **kwargs)
            if str(path).endswith("sub/b.txt"):
                fields = {n: getattr(info, n) for n in dir(info) if n.startswith("st_")}
                return SimpleNamespace(**{**fields, "st_dev": info.st_dev + 1})
            return info

        monkeypatch.setattr(os, "lstat", lstat)
        result = _retire(gp, "split")
        monkeypatch.undo()
        assert result.refused
        assert note.exists()

    def test_a_keep_marker(self, gp: GitProject) -> None:
        note = _plain(gp, "pinned/note.txt")
        _plain(gp, "pinned/.scratch-keep", b"keep\n")
        result = _retire(gp, "pinned")
        assert result.refused
        assert note.exists()

    def test_a_tracked_file_that_names_the_entry(self, gp: GitProject) -> None:
        commit_file(gp.project, "docs/ref.md", f"see untracked/scratch/{_SESSION}/ev.txt\n")
        note = _plain(gp, "ev.txt")
        result = _retire(gp, "ev.txt")
        assert result.refused
        assert note.exists()
        assert "REFERENCED" in _line(result, "ev.txt")

    def test_a_background_command_naming_the_entry(self, gp: GitProject) -> None:
        note = _plain(gp, "busy/a.txt")
        record = {"command": f"tail -f {note.parent}/a.txt", "pid": os.getpid()}
        records = get_untracked_dir(gp.project)
        records.mkdir(parents=True, exist_ok=True)
        (records / "background-processes.jsonl").write_text(json.dumps(record) + "\n")
        result = _retire(gp, "busy")
        assert result.refused
        assert note.exists()

    def test_a_process_working_in_the_entry(self, gp: GitProject) -> None:
        note = _plain(gp, "busy/a.txt")
        result = _retire(gp, "busy", cwds=lambda: {1: note.parent})
        assert result.refused
        assert note.exists()
        assert "in use" in _line(result, "busy")


class TestRaces:
    def _after_judging(self, monkeypatch: pytest.MonkeyPatch, act: Callable[[], object]) -> None:
        real = scratch_retire._judge

        def judged(*args: Any, **kwargs: Any) -> Any:
            found = real(*args, **kwargs)
            act()
            return found

        monkeypatch.setattr(scratch_retire, "_judge", judged)

    def test_a_file_that_appears_after_judging_survives(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plain(gp, "mix/old.txt")
        late = gp.tree.root / _SESSION / "mix" / "late.txt"
        self._after_judging(monkeypatch, lambda: late.write_text("new work\n"))
        result = _retire(gp, "mix")
        assert result.refused
        assert late.read_text() == "new work\n"
        assert not (late.parent / "old.txt").exists()
        assert "retired partially" in _line(result, "mix")
        assert "changed since judged" in _line(result, "mix")

    def test_a_file_that_changes_after_judging_survives(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        changed = _plain(gp, "mix/a.txt", b"first\n")
        other = _plain(gp, "mix/b.txt", b"second\n")
        self._after_judging(monkeypatch, lambda: changed.write_text("rewritten, longer\n"))
        result = _retire(gp, "mix")
        assert result.refused
        assert changed.read_text() == "rewritten, longer\n"
        assert not other.exists()
        assert "retired partially: 1 path(s) changed since judged" in _line(result, "mix")

    def test_a_keep_marker_that_appears_after_judging_stops_the_removal(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        note = _plain(gp, "mix/a.txt")
        marker = gp.tree.root / _SESSION / "mix" / ".scratch-keep"
        self._after_judging(monkeypatch, lambda: marker.write_text("keep\n"))
        result = _retire(gp, "mix")
        assert result.refused
        assert note.exists()

    def test_a_process_that_arrives_after_judging_stops_the_removal(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        note = _plain(gp, "mix/a.txt")
        busy: dict[int, Path] = {}
        self._after_judging(monkeypatch, lambda: busy.update({4242: note.parent}))
        result = _retire(gp, "mix", cwds=lambda: busy or {1: Path("/elsewhere")})
        assert result.refused
        assert note.exists()

    def test_a_link_swapped_for_a_directory_is_not_followed(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        victim = gp.tree.outside / "victim"
        victim.mkdir()
        (victim / "precious.txt").write_text("keep\n")
        _plain(gp, "mix/sub/a.txt")
        sub = gp.tree.root / _SESSION / "mix" / "sub"

        def swap() -> None:
            (sub / "a.txt").unlink()
            sub.rmdir()
            sub.symlink_to(victim)

        self._after_judging(monkeypatch, swap)
        _retire(gp, "mix")
        assert (victim / "precious.txt").read_text() == "keep\n"


class TestYoungContent:
    def test_content_under_five_minutes_old_is_refused_without_now(self, gp: GitProject) -> None:
        note = gp.tree.file(f"{_SESSION}/note.md", b"still writing\n")
        result = _retire(gp, "note.md", clock=time.time)
        assert result.refused
        assert note.exists()
        assert "--now" in _line(result, "note.md")

    def test_the_now_flag_retires_young_content(self, gp: GitProject) -> None:
        note = gp.tree.file(f"{_SESSION}/note.md", b"done\n")
        result = _retire(gp, "note.md", allow_young=True, clock=time.time)
        assert not result.refused
        assert not note.exists()

    def test_extracted_content_with_an_old_mtime_is_still_young(self, gp: GitProject) -> None:
        # tar, cp -p, rsync -a and unzip write old mtimes; the change time still says now.
        note = _plain(gp, "unpacked/old.txt")
        os.utime(note, (time.time() - 86400.0, time.time() - 86400.0))
        result = _retire(gp, "unpacked", clock=time.time)
        assert result.refused
        assert note.exists()
        assert "--now" in _line(result, "unpacked")

    def test_the_guard_is_five_minutes(self, gp: GitProject) -> None:
        from claude_code_hooks_daemon.core.scratch_own_plain import OWN_PLAIN_MIN_AGE_SECONDS

        assert OWN_PLAIN_MIN_AGE_SECONDS == 300.0
        note = _plain(gp, "note.md")
        changed = max(note.stat().st_ctime, note.parent.stat().st_ctime)
        refused = _retire(gp, "note.md", clock=lambda: changed + 299.0)
        assert refused.refused
        assert note.exists()
        retired = _retire(gp, "note.md", clock=lambda: changed + 301.0)
        assert not retired.refused
        assert not note.exists()

    def test_a_full_retire_leaves_no_entry_directory(self, gp: GitProject) -> None:
        _plain(gp, "work/sub/a.txt")
        _plain(gp, "work/b.txt")
        entry = gp.tree.root / _SESSION / "work"
        assert not _retire(gp, "work").refused
        assert not entry.exists()
        assert (gp.tree.root / _SESSION).is_dir()


class TestScopeEdges:
    def test_the_session_directory_itself(self, gp: GitProject) -> None:
        note = _plain(gp, "note.md")
        result = _retire(gp, str(gp.tree.root / _SESSION), ".")
        assert result.refused
        assert note.exists()

    def test_a_nested_path_is_not_an_entry(self, gp: GitProject) -> None:
        nested = _plain(gp, "work/inner.txt")
        result = _retire(gp, "work/inner.txt")
        assert result.refused
        assert nested.exists()

    def test_a_dot_dot_name(self, gp: GitProject) -> None:
        victim = gp.tree.file("top-note.md", b"top\n")
        _plain(gp, "mine.md")
        result = _retire(gp, "../top-note.md")
        assert result.refused
        assert victim.exists()

    def test_an_entry_that_is_a_link_is_refused_and_its_target_kept(self, gp: GitProject) -> None:
        target = _plain(gp, "real/note.txt").parent
        gp.tree.symlink(f"{_SESSION}/alias", target)
        result = _retire(gp, "alias")
        assert result.refused
        assert (target / "note.txt").exists()
        assert (gp.tree.root / _SESSION / "alias").is_symlink()

    def test_a_plain_entry_of_a_sibling_session(self, gp: GitProject) -> None:
        theirs = gp.tree.file(f"{_OTHER}/theirs.md", b"theirs\n")
        gp.tree.set_tree_mtime(f"{_OTHER}/theirs.md", _OLD)
        _plain(gp, "mine.md")
        result = _retire(gp, str(theirs))
        assert result.refused
        assert theirs.exists()


class TestTheSweepStillHoldsIt:
    def test_the_verdict_stays_uncertain_and_the_sweep_keeps_the_entry(
        self, gp: GitProject
    ) -> None:
        now = time.time() + 3 * 86400.0
        gp.tree.file("draft/note.md", b"a note\n")
        gp.tree.set_tree_mtime("draft", now - 5 * 86400.0)
        result = apply_expired_scratch(
            gp.project, wall_clock=lambda: now, process_cwds=lambda: {1: Path("/elsewhere")}
        )
        assert (gp.tree.root / "draft" / "note.md").exists()
        assert "draft" not in result.removed
        assert "UNCERTAIN" in next(why for name, why in result.skipped if name == "draft")


def _walk(*nodes: Node, markers: tuple[str, ...] = ()) -> Any:
    stats = EntryStats(
        name="e",
        kind=NodeKind.DIRECTORY,
        root_ctime_ns=1,
        nodes=list(nodes),
        git_markers=markers,
    )
    return finished(stats)


def _judged(*nodes: Node, markers: tuple[str, ...] = (), age: EntryAge = _DUE) -> Any:
    return judge(_walk(*nodes, markers=markers), age=age, liveness=(), references=_NOBODY)


_D = NodeKind.DIRECTORY
_F = NodeKind.FILE


class TestTheJudgementSaysWhy:
    def test_plain_content_is_uncertain_and_carries_its_inventory(self) -> None:
        found = _judged(Node("e", _D, 0, dev=7), Node("e/n.txt", _F, 9, dev=7))
        assert found.verdict is Verdict.UNCERTAIN
        assert found.plain_why == ""
        assert [node.path for node in found.plain_nodes] == ["e", "e/n.txt"]

    def test_a_young_entry_carries_the_inventory_of_its_ttl_hold(self) -> None:
        found = _judged(Node("e", _D, 0), Node("e/n.txt", _F, 9), age=_FRESH)
        assert found.ttl_hold is Verdict.UNCERTAIN
        assert [node.path for node in found.plain_nodes] == ["e", "e/n.txt"]

    def test_a_bare_shape_is_a_repository(self) -> None:
        found = _judged(
            Node("e", _D, 0),
            Node("e/HEAD", _F, 20),
            Node("e/objects", _D, 0),
            Node("e/objects/ab", _F, 9),
            Node("e/refs", _D, 0),
            Node("e/refs/main", _F, 40),
        )
        assert found.plain_nodes == ()
        assert "repository" in found.plain_why

    def test_a_special_file_is_named(self) -> None:
        found = _judged(Node("e", _D, 0), Node("e/p", NodeKind.SPECIAL, 0), Node("e/n", _F, 3))
        assert found.plain_nodes == ()
        assert "special file" in found.plain_why

    def test_another_filesystem_is_named(self) -> None:
        found = _judged(Node("e", _D, 0, dev=1), Node("e/n", _F, 3, dev=2))
        assert found.plain_nodes == ()
        assert "filesystem" in found.plain_why

    def test_the_whole_uncovered_set_is_checked_not_the_five_kept_for_display(self) -> None:
        files = [Node(f"e/f{i}", _F, 3) for i in range(8)]
        found = _judged(Node("e", _D, 0), *files, Node("e/zz", NodeKind.SPECIAL, 0))
        assert found.plain_nodes == ()
        assert "special file" in found.plain_why

    def test_a_retire_refusal_of_a_repository_says_a_human_removes_it(self, gp: GitProject) -> None:
        gp.standalone(f"{_SESSION}/repo")
        gp.tree.set_tree_mtime(f"{_SESSION}/repo", _OLD)
        text = _line(_retire(gp, "repo"), "repo")
        assert "sweep will not take it" in text
        assert "human" in text
