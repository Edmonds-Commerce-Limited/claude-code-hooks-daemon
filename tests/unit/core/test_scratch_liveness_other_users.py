"""Processes of other users do not make every scratch entry's liveness unknown (issue #617).

On a multi-user Linux host an ordinary user cannot read ``/proc/<pid>/cwd`` of
root's or another user's processes. Such a process is skipped and counted, not
reported unreadable; an unreadable process of OUR user stays a real doubt.
"""

from __future__ import annotations

from pathlib import Path

from claude_code_hooks_daemon.core.scratch_liveness import (
    BackgroundRecords,
    LivenessInputs,
    entry_liveness,
    read_process_cwds,
)

_ME = 1000
_ROOT_UID = 0
_OTHER = 1001


def _unreadable(proc: Path, pid: int, uid: int | None) -> Path:
    """A process whose cwd cannot be read; ``uid`` None writes no status file."""
    entry = proc / str(pid)
    (entry / "cwd").mkdir(parents=True)  # not a link: readlink fails
    if uid is not None:
        (entry / "status").write_text(
            f"Name:\tworker\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nGid:\t0\t0\t0\t0\n",
            encoding="utf-8",
        )
    return entry


class TestOtherUsersAreSkipped:
    def test_an_unreadable_process_of_another_user_is_skipped_and_counted(
        self, tmp_path: Path
    ) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 1, _ROOT_UID)
        _unreadable(proc, 2, _OTHER)
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == ()
        assert reading.skipped_other_users == 2

    def test_an_unreadable_process_of_our_own_user_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 5, _ME)
        _unreadable(proc, 6, _OTHER)
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (5,)
        assert reading.skipped_other_users == 1

    def test_a_process_running_with_any_of_our_uids_is_ours(self, tmp_path: Path) -> None:
        # setuid: real uid ours, effective uid root. It may be working in our entry.
        proc = tmp_path / "proc"
        entry = _unreadable(proc, 8, None)
        (entry / "status").write_text(f"Uid:\t{_ME}\t0\t0\t0\n", encoding="utf-8")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (8,)
        assert reading.skipped_other_users == 0

    def test_an_owner_that_cannot_be_read_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 9, None)
        entry = _unreadable(proc, 10, None)
        (entry / "status").write_text("Name:\tno uid line\n", encoding="utf-8")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (9, 10)
        assert reading.skipped_other_users == 0

    def test_as_root_nothing_is_skipped(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 3, _OTHER)
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ROOT_UID)
        assert reading.unreadable == (3,)
        assert reading.skipped_other_users == 0

    def test_a_readable_process_of_another_user_is_still_checked(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        work = tmp_path / "work"
        work.mkdir()
        entry = proc / "4"
        entry.mkdir(parents=True)
        (entry / "cwd").symlink_to(work)
        (entry / "status").write_text(f"Uid:\t{_OTHER}\t{_OTHER}\t{_OTHER}\t{_OTHER}\n")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert dict(reading.cwds) == {4: work.resolve()}
        assert reading.skipped_other_users == 0


class TestEntryLivenessScalesWithProcesses:
    """The per-entry checks answer exactly as the plain containment test did."""

    def _inputs(self, opened: dict[int, tuple[Path, ...]], cwds: dict[int, Path]) -> LivenessInputs:
        return LivenessInputs(
            cwds=cwds,
            background=BackgroundRecords(()),
            min_age_minutes=0,
            now=0.0,
            open_paths=opened,
        )

    def test_the_lowest_pid_holding_a_file_inside_is_named(self) -> None:
        entry = Path("/p/scratch/probe")
        inputs = self._inputs(
            {
                30: (Path("/p/scratch/probe/a"),),
                20: (Path("/usr/lib/x.so"), Path("/p/scratch/probe/deep/b")),
                10: (Path("/p/scratch/probe2/c"),),
            },
            {1: Path("/elsewhere")},
        )
        reasons = entry_liveness(entry, relative=None, root_ctime_ns=0, birth=None, inputs=inputs)
        assert reasons == ("process 20 holds a file inside the entry open",)

    def test_a_sibling_sharing_the_name_prefix_is_not_inside(self) -> None:
        inputs = self._inputs(
            {10: (Path("/p/scratch/probe2/c"), Path("/p/scratch/probe.bak"))},
            {11: Path("/p/scratch/probe-other")},
        )
        reasons = entry_liveness(
            Path("/p/scratch/probe"), relative=None, root_ctime_ns=0, birth=None, inputs=inputs
        )
        assert reasons == ()

    def test_the_entry_itself_as_working_directory_is_inside(self) -> None:
        inputs = self._inputs({}, {12: Path("/p/scratch/probe"), 4: Path("/p/scratch/probe/x")})
        reasons = entry_liveness(
            Path("/p/scratch/probe"), relative=None, root_ctime_ns=0, birth=None, inputs=inputs
        )
        assert reasons == ("process 4 has its working directory inside the entry",)
