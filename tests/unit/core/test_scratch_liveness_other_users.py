"""Processes of other users do not make every scratch entry's liveness unknown (issue #617).

On a multi-user Linux host an ordinary user cannot read ``/proc/<pid>/cwd`` of
root's or another user's processes. Such a process is skipped and counted, not
reported unreadable; an unreadable process of OUR user stays a real doubt.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_liveness import (
    BackgroundRecords,
    LivenessInputs,
    checkout_owner_uids,
    entry_liveness,
    read_process_cwds,
)

_ME = 1000
_ROOT_UID = 0
_OTHER = 1001
_UNRELATED = 1002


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


class TestUnreadableProcessesAreNamed:
    """#617: the reason for an unknown must say which processes, by command name."""

    def test_an_unreadable_process_is_named_by_its_comm(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _unreadable(proc, 7, _ME)
        (entry / "comm").write_text("zypak-sandbox\n", encoding="utf-8")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (7,)
        assert reading.names == {7: "zypak-sandbox"}

    def test_an_unreadable_comm_is_a_question_mark(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 8, _ME)
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (8,)
        assert reading.names == {8: "?"}

    @pytest.mark.parametrize(
        ("comm", "shown"),
        [
            ("x\nLIVE ok\n", "x?LIVE ok"),
            ("a\tb\x1b[31m\n", "a?b?[31m"),
            ("\n", "?"),
        ],
    )
    def test_a_comm_is_made_printable(self, tmp_path: Path, comm: str, shown: str) -> None:
        """A process sets its own comm: it must not forge a line of the report."""
        proc = tmp_path / "proc"
        entry = _unreadable(proc, 9, _ME)
        (entry / "comm").write_text(comm, encoding="utf-8")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.names == {9: shown}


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


_NO_CAPS = "0000000000000000"


def _plain_own(
    proc: Path,
    pid: int,
    uid: int,
    cap_eff: str = _NO_CAPS,
    cap_prm: str = _NO_CAPS,
    cap_amb: str = _NO_CAPS,
    cap_inh: str = _NO_CAPS,
    name: str = "agent",
) -> None:
    entry = _unreadable(proc, pid, None)
    (entry / "status").write_text(
        f"Name:\t{name}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n"
        f"CapInh:\t{cap_inh}\nCapPrm:\t{cap_prm}\nCapEff:\t{cap_eff}\nCapAmb:\t{cap_amb}\n",
        encoding="utf-8",
    )


class TestOnlyAPlainOwnProcessIsSetApart:
    """GitHub #617/#732 and the #741 review: only an unprivileged process of ours is a note.

    A desktop agent of our own that makes itself non-dumpable cannot be read,
    and holding every entry for it left the sweep stuck for ever. A process
    that may hold more than our privileges (any uid not ours, as under sudo or
    a setuid program, or any effective capability, as for a setcap tool) may
    be working in an entry where nothing else shows it, so it stays unknown.
    """

    def test_all_uids_ours_and_no_capabilities_is_set_apart(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _plain_own(proc, 31, _ME)
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == ()
        assert reading.unreadable_own == (31,)

    def test_an_effective_capability_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _plain_own(proc, 32, _ME, cap_eff="0000000000000400")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (32,)
        assert reading.unreadable_own == ()

    @pytest.mark.parametrize("held", ["cap_prm", "cap_amb"])
    def test_a_capability_it_can_raise_stays_unknown(self, tmp_path: Path, held: str) -> None:
        """#741 re-review: a permitted or ambient capability can be made effective at will."""
        proc = tmp_path / "proc"
        _plain_own(proc, 36, _ME, **{held: "0000000000000080"})
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (36,)
        assert reading.unreadable_own == ()

    def test_the_desktop_user_manager_is_set_apart(self, tmp_path: Path) -> None:
        """Only CAP_WAKE_ALARM (bit 35) in the permitted and effective sets is harmless."""
        proc = tmp_path / "proc"
        _plain_own(
            proc, 40, _ME, name="systemd", cap_prm="0000000800000000", cap_eff="0000000800000000"
        )
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == ()
        assert reading.unreadable_own == (40,)

    def test_a_harmless_capability_beside_setuid_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _plain_own(proc, 41, _ME, cap_prm="0000000800000080", cap_eff="0000000800000080")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (41,)
        assert reading.unreadable_own == ()

    def test_a_harmless_ambient_capability_is_set_apart(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _plain_own(proc, 42, _ME, cap_amb="0000000800000000")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == ()
        assert reading.unreadable_own == (42,)

    def test_an_inheritable_capability_stays_unknown(self, tmp_path: Path) -> None:
        """An inheritable bit can reach a child through a binary's file-inheritable set."""
        proc = tmp_path / "proc"
        _plain_own(proc, 43, _ME, cap_inh="0000000000000080")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (43,)
        assert reading.unreadable_own == ()

    def test_the_session_pam_helper_is_set_apart(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _plain_own(proc, 44, _ME, name="(sd-pam)")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == ()
        assert reading.unreadable_own == (44,)

    def test_a_status_without_the_inheritable_line_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _unreadable(proc, 45, None)
        (entry / "status").write_text(
            f"Uid:\t{_ME}\t{_ME}\t{_ME}\t{_ME}\n"
            "CapPrm:\t0000000000000000\nCapEff:\t0000000000000000\nCapAmb:\t0000000000000000\n",
            encoding="utf-8",
        )
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (45,)
        assert reading.unreadable_own == ()

    def test_an_unparseable_capability_set_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _plain_own(proc, 37, _ME, cap_eff="not-hex")
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (37,)
        assert reading.unreadable_own == ()

    def test_a_setuid_process_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _unreadable(proc, 33, None)
        (entry / "status").write_text(
            f"Uid:\t{_ME}\t0\t0\t0\nCapEff:\t0000000000000000\n", encoding="utf-8"
        )
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (33,)
        assert reading.unreadable_own == ()

    def test_a_status_without_capabilities_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 34, _ME)
        reading = read_process_cwds(proc_root=proc, own_pid=999, euid=_ME)
        assert reading.unreadable == (34,)
        assert reading.unreadable_own == ()

    def test_a_checkout_owners_plain_process_stays_unknown(self, tmp_path: Path) -> None:
        """Only our own user's: another owner's plain process is still a real doubt."""
        proc = tmp_path / "proc"
        _plain_own(proc, 35, _OTHER)
        reading = read_process_cwds(
            proc_root=proc, own_pid=999, euid=_ME, checkout_owners=frozenset({_OTHER})
        )
        assert reading.unreadable == (35,)
        assert reading.unreadable_own == ()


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


class TestTheCheckoutOwnerIsNeverSkipped:
    """Another user who owns the checkout can be working in its scratch (a bind mount).

    The #617 skip was argued safe while removal was restorable. Removal is now
    permanent, so an unreadable process whose uid owns the project root or the
    scratch directory stays unknown and keeps every entry; root's daemons and
    unrelated users are still skipped, so a non-root host's sweep still runs.
    """

    def test_the_owners_unreadable_process_stays_unknown(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 21, _OTHER)
        reading = read_process_cwds(
            proc_root=proc, own_pid=999, euid=_ME, checkout_owners=frozenset({_OTHER})
        )
        assert reading.unreadable == (21,)
        assert reading.skipped_other_users == 0

    def test_root_daemons_and_an_unrelated_user_are_still_skipped(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 22, _ROOT_UID)
        _unreadable(proc, 23, _UNRELATED)
        reading = read_process_cwds(
            proc_root=proc, own_pid=999, euid=_ME, checkout_owners=frozenset({_OTHER})
        )
        assert reading.unreadable == ()
        assert reading.skipped_other_users == 2

    def test_a_non_root_host_with_only_system_processes_still_sweeps(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _unreadable(proc, 24, _ROOT_UID)
        reading = read_process_cwds(
            proc_root=proc, own_pid=999, euid=_ME, checkout_owners=frozenset({_ME})
        )
        assert reading.unreadable == ()
        assert reading.skipped_other_users == 1

    def test_the_owners_of_the_given_paths_are_read_and_a_missing_path_is_ignored(
        self, tmp_path: Path
    ) -> None:
        owners = checkout_owner_uids(tmp_path, tmp_path / "absent")
        assert owners == frozenset({tmp_path.stat().st_uid})


def test_the_sweep_reads_processes_with_the_checkout_owners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.core import scratch_liveness
    from claude_code_hooks_daemon.daemon.cli import _ScratchSources

    seen: dict[str, object] = {}

    def fake(**kwargs: object) -> scratch_liveness.ProcessCwdReading:
        seen.update(kwargs)
        return scratch_liveness.ProcessCwdReading({}, ())

    monkeypatch.setattr(scratch_liveness, "read_process_cwds", fake)
    (tmp_path / "untracked" / "scratch").mkdir(parents=True)
    sources = _ScratchSources(
        repo=tmp_path,
        config=Config(),
        budget_seconds=0.0,
        max_inodes=0,
        scandir=os.scandir,
        wall_clock=lambda: 0.0,
        budget_clock=lambda: 0.0,
        process_cwds=None,
        git_runner=None,
    )
    sources.cwds()
    assert seen["checkout_owners"] == frozenset({tmp_path.stat().st_uid})
