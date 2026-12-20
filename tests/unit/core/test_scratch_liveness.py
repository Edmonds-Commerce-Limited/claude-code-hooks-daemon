"""Scratch entry liveness (Plan 00627 Task 1.5, DESIGN.md section 4)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive_facts import entry_in_use
from claude_code_hooks_daemon.core.scratch_liveness import (
    ENVIRON_SEPARATOR,
    BackgroundRecords,
    LivenessInputs,
    ancestor_pids,
    checkout_root,
    command_names_path,
    entry_liveness,
    read_background_records,
    read_process_cwds,
    session_hold_reasons,
    text_names_session,
)

_NOW = 2_000_000_000.0
_NS = 1_000_000_000
_OLD_CTIME_NS = int((_NOW - 10 * 3600) * _NS)


def _inputs(
    *,
    cwds: dict[int, Path] | None = None,
    commands: tuple[str, ...] = (),
    error: str = "",
    min_age_minutes: int = 30,
    process_texts: dict[int, str] | None = None,
) -> LivenessInputs:
    return LivenessInputs(
        cwds=cwds or {},
        process_texts=process_texts or {},
        background=BackgroundRecords(commands=commands, error=error),
        min_age_minutes=min_age_minutes,
        now=_NOW,
    )


ENTRY = Path("/p/untracked/scratch/probe")


class TestReadProcessCwds:
    """F-BYPS low: a pid whose cwd cannot be read is reported, never silently skipped."""

    def test_reads_each_pid_cwd_and_names_the_unreadable_ones(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        work = tmp_path / "work"
        work.mkdir()
        (proc / "123").mkdir(parents=True)
        (proc / "123" / "cwd").symlink_to(work)
        (proc / "124").mkdir()  # exited between listing and reading: no cwd at all
        (proc / "125" / "cwd").mkdir(parents=True)  # not a link: readlink fails
        (proc / "self").mkdir()
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert dict(reading.cwds) == {123: work.resolve()}
        assert reading.unreadable == (125,)

    def test_a_non_dumpable_agent_is_not_an_unreadable_process(self, tmp_path: Path) -> None:
        # ssh-agent and gpg-agent mark themselves non-dumpable, so without
        # CAP_SYS_PTRACE their /proc/<pid>/cwd refuses even root. One such
        # agent in the container must not make every sweep and every worktree
        # evacuation "classification incomplete" for ever.
        proc = tmp_path / "proc"
        (proc / "51" / "cwd").mkdir(parents=True)  # not a link: readlink fails
        (proc / "51" / "comm").write_text("ssh-agent\n", encoding="utf-8")
        (proc / "52" / "cwd").mkdir(parents=True)
        (proc / "52" / "comm").write_text("some-worker\n", encoding="utf-8")
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.unreadable == (52,)

    def test_a_gpg_agent_is_not_an_unreadable_process_either(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        (proc / "61" / "cwd").mkdir(parents=True)
        (proc / "61" / "comm").write_text("gpg-agent\n", encoding="utf-8")
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.unreadable == ()

    def test_a_pid_with_no_readable_comm_stays_unreadable(self, tmp_path: Path) -> None:
        """Without a comm to name the process, the fail-closed rule still applies."""
        proc = tmp_path / "proc"
        (proc / "71" / "cwd").mkdir(parents=True)  # cwd unreadable, and no comm file at all
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.unreadable == (71,)

    def test_skips_its_own_pid(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        (proc / "7").mkdir(parents=True)
        (proc / "7" / "cwd").symlink_to(tmp_path)
        reading = read_process_cwds(proc_root=proc, own_pid=7)
        assert dict(reading.cwds) == {}
        assert reading.unreadable == ()

    def test_skip_pids_are_left_out_like_its_own_pid(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        for pid in (7, 8):
            (proc / str(pid)).mkdir(parents=True)
            (proc / str(pid) / "cwd").symlink_to(tmp_path)
        reading = read_process_cwds(proc_root=proc, own_pid=999, skip_pids=frozenset({7}))
        assert set(reading.cwds) == {8}

    def test_no_proc_root_reads_nothing(self, tmp_path: Path) -> None:
        reading = read_process_cwds(proc_root=tmp_path / "absent", own_pid=1)
        assert dict(reading.cwds) == {}
        assert reading.unreadable == ()


def _process(proc: Path, pid: int, cwd: Path) -> Path:
    entry = proc / str(pid)
    entry.mkdir(parents=True)
    (entry / "cwd").symlink_to(cwd)
    return entry


class TestReadOpenFiles:
    """DESIGN.md open-descriptor row: a file held open inside an entry is seen.

    A process whose working directory is elsewhere can hold a descriptor or a
    memory map on a file in the entry; a write through it after the pack would
    land in an unlinked inode and be lost.
    """

    def test_each_descriptor_link_to_a_path_is_read(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _process(proc, 40, tmp_path)
        (entry / "fd").mkdir()
        (entry / "fd" / "0").symlink_to("/dev/null")
        (entry / "fd" / "3").symlink_to("/p/untracked/scratch/e/log")
        (entry / "fd" / "4").symlink_to("socket:[123]")
        (entry / "fd" / "5").symlink_to("pipe:[9]")
        (entry / "fd" / "6").symlink_to("anon_inode:[eventpoll]")
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert set(reading.open_paths[40]) == {
            Path("/dev/null"),
            Path("/p/untracked/scratch/e/log"),
        }
        assert reading.unreadable == ()

    def test_a_deleted_file_still_names_where_it_was(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _process(proc, 41, tmp_path)
        (entry / "fd").mkdir()
        (entry / "fd" / "3").symlink_to("/p/untracked/scratch/e/log (deleted)")
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.open_paths[41] == (Path("/p/untracked/scratch/e/log"),)

    def test_each_mapped_file_is_read(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _process(proc, 42, tmp_path)
        (entry / "maps").write_text(
            "7f00-7f01 r-xp 00000000 08:01 12 /p/untracked/scratch/e/lib.so\n"
            "7f01-7f02 rw-p 00000000 00:00 0 \n"
            "7f02-7f03 rw-p 00000000 00:00 0 [heap]\n"
            "7f03-7f04 rw-s 00000000 08:01 13 /p/untracked/scratch/e/a b.db\n",
            encoding="utf-8",
        )
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert set(reading.open_paths[42]) == {
            Path("/p/untracked/scratch/e/lib.so"),
            Path("/p/untracked/scratch/e/a b.db"),
        }

    def test_an_unlistable_descriptor_table_makes_the_pid_unreadable(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _process(proc, 43, tmp_path)
        (entry / "fd").write_text("not a directory", encoding="utf-8")
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.unreadable == (43,)

    def test_an_unreadable_map_makes_the_pid_unreadable(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _process(proc, 44, tmp_path)
        (entry / "maps").mkdir()  # reading a directory fails
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.unreadable == (44,)

    def test_an_unreadable_descriptor_link_makes_the_pid_unreadable(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        entry = _process(proc, 45, tmp_path)
        (entry / "fd").mkdir()
        (entry / "fd" / "3").mkdir()  # not a link: readlink fails with EINVAL
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.unreadable == (45,)

    def test_an_exited_process_holds_nothing_open(self, tmp_path: Path) -> None:
        """No ``fd`` or ``maps`` at all: the process is gone, so it holds no file."""
        proc = tmp_path / "proc"
        _process(proc, 46, tmp_path)
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.open_paths.get(46, ()) == ()
        assert reading.unreadable == ()

    def test_this_process_own_open_file_is_seen_on_the_real_proc(self, tmp_path: Path) -> None:
        held = tmp_path / "held.log"
        with held.open("w", encoding="utf-8"):
            reading = read_process_cwds(own_pid=-1)
        import os

        assert held in reading.open_paths.get(os.getpid(), ())


class TestReadBackgroundRecords:
    def test_a_missing_file_is_no_records(self, tmp_path: Path) -> None:
        records = read_background_records(tmp_path / "absent.jsonl")
        assert records == BackgroundRecords(commands=(), error="")

    def test_commands_are_read_and_blank_lines_skipped(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        lines = [json.dumps({"command": "sleep 1 &", "session_id": "s"}), "", "  "]
        state.write_text("\n".join(lines) + "\n")
        assert read_background_records(state) == BackgroundRecords(("sleep 1 &",), "")

    def test_a_record_without_a_command_contributes_nothing(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        state.write_text(json.dumps({"session_id": "s"}) + "\n")
        assert read_background_records(state) == BackgroundRecords((), "")

    def test_a_malformed_line_is_an_error_never_skipped(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        state.write_text('{"command": "a"}\nnot json\n')
        records = read_background_records(state)
        assert records.error
        assert "line 2" in records.error

    def test_a_line_that_is_not_an_object_is_an_error(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        state.write_text('["a"]\n')
        assert read_background_records(state).error

    def test_a_non_string_command_is_an_error(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        state.write_text('{"command": 3}\n')
        assert read_background_records(state).error

    def test_an_unreadable_file_is_an_error(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        state.mkdir()
        records = read_background_records(state)
        assert records.error
        assert "IsADirectoryError" in records.error

    def test_undecodable_bytes_are_an_error(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        state.write_bytes(b"\xff\xfe\n")
        assert read_background_records(state).error


_START_TICKS = 4242


def _proc_with(tmp_path: Path, pid: int, start_ticks: int = _START_TICKS) -> Path:
    """A fake ``/proc`` holding one process whose ``stat`` carries ``start_ticks``."""
    proc = tmp_path / "proc"
    (proc / str(pid)).mkdir(parents=True)
    fields = ["S", *["0"] * 18, str(start_ticks), "0"]
    (proc / str(pid) / "stat").write_text(f"{pid} (sleep x) {' '.join(fields)}\n")
    return proc


def _write_records(state: Path, *records: dict[str, object], mtime: float | None = None) -> None:
    state.write_text("".join(json.dumps(record) + "\n" for record in records))
    if mtime is not None:
        os.utime(state, (mtime, mtime))


class TestBackgroundRecordsExpire:
    """Plan 00646: a record holds an entry only while its process can still be running."""

    def test_an_exited_pid_falls_back_to_the_pidless_window(self, tmp_path: Path) -> None:
        """The pid may be a wrapper whose child still runs: hold as if no pid was known."""
        state = tmp_path / "bg.jsonl"
        _write_records(state, {"command": "sleep 9 &", "pid": 77, "recorded_at": _NOW - 3600})
        proc = tmp_path / "proc"
        proc.mkdir()
        records = read_background_records(state, now=_NOW, max_age_hours=24, proc_root=proc)
        assert records.commands == ("sleep 9 &",)

    def test_an_exited_pid_past_the_pidless_window_holds_nothing(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _write_records(state, {"command": "sleep 9 &", "pid": 77, "recorded_at": _NOW - 25 * 3600})
        proc = tmp_path / "proc"
        proc.mkdir()
        records = read_background_records(state, now=_NOW, max_age_hours=24, proc_root=proc)
        assert records == BackgroundRecords((), "")

    def test_a_record_whose_pid_is_alive_holds_whatever_its_age(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        old = _NOW - 30 * 86400
        record = {"command": "sleep 9 &", "pid": 77, "pid_start": _START_TICKS, "recorded_at": old}
        _write_records(state, record)
        proc = _proc_with(tmp_path, 77)
        records = read_background_records(state, now=_NOW, proc_root=proc)
        assert records.commands == ("sleep 9 &",)

    def test_a_reused_pid_falls_back_to_the_pidless_window(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        fresh = {"command": "fresh &", "pid": 77, "pid_start": 1, "recorded_at": _NOW - 60}
        old = {"command": "old &", "pid": 77, "pid_start": 1, "recorded_at": _NOW - 25 * 3600}
        _write_records(state, old, fresh)
        proc = _proc_with(tmp_path, 77, start_ticks=_START_TICKS)
        records = read_background_records(state, now=_NOW, max_age_hours=24, proc_root=proc)
        assert records.commands == ("fresh &",)

    def test_an_unreadable_process_counts_as_alive(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        record = {"command": "sleep 9 &", "pid": 77, "pid_start": 1, "recorded_at": 0}
        _write_records(state, record)
        proc = tmp_path / "proc"
        (proc / "77" / "stat").mkdir(parents=True)  # reading it fails, but not as "gone"
        records = read_background_records(state, now=_NOW, proc_root=proc)
        assert records.commands == ("sleep 9 &",)

    def test_a_pidless_record_older_than_the_limit_holds_nothing(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _write_records(state, {"command": "sleep 9 &", "recorded_at": _NOW - 25 * 3600})
        records = read_background_records(state, now=_NOW, max_age_hours=24)
        assert records.commands == ()

    def test_a_pidless_record_within_the_limit_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _write_records(state, {"command": "sleep 9 &", "recorded_at": _NOW - 23 * 3600})
        records = read_background_records(state, now=_NOW, max_age_hours=24)
        assert records.commands == ("sleep 9 &",)

    def test_a_legacy_record_is_dated_by_the_next_dated_record(self, tmp_path: Path) -> None:
        """A line with no time is no younger than the first dated line written after it."""
        state = tmp_path / "bg.jsonl"
        _write_records(
            state,
            {"command": "old &"},
            {"command": "new &", "recorded_at": _NOW - 48 * 3600},
            {"command": "fresh &", "recorded_at": _NOW},
            mtime=_NOW,
        )
        records = read_background_records(state, now=_NOW, max_age_hours=24)
        assert records.commands == ("fresh &",)

    def test_a_legacy_record_with_none_after_it_is_dated_by_the_file(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _write_records(state, {"command": "old &"}, mtime=_NOW - 48 * 3600)
        assert read_background_records(state, now=_NOW, max_age_hours=24).commands == ()
        os.utime(state, (_NOW - 60, _NOW - 60))
        assert read_background_records(state, now=_NOW, max_age_hours=24).commands == ("old &",)

    @pytest.mark.parametrize(
        "record",
        [
            {"command": "a", "recorded_at": "yesterday"},
            {"command": "a", "pid": "77"},
            {"command": "a", "pid": 77, "pid_start": "x"},
        ],
    )
    def test_a_malformed_time_or_pid_is_an_error(
        self, tmp_path: Path, record: dict[str, object]
    ) -> None:
        state = tmp_path / "bg.jsonl"
        _write_records(state, record)
        assert read_background_records(state, now=_NOW).error


class TestCommandNamesPath:
    """Plan 00646: a needle is matched as whole path components, never as a substring."""

    @pytest.mark.parametrize(
        "command",
        [
            "cat untracked/scratch/rv-p625",
            "cat untracked/scratch/rv-p625/x.txt",
            "cd 'untracked/scratch/rv-p625' && ls",
            "ls ./untracked/scratch/rv-p625;",
            'X="untracked/scratch/rv-p625"',
            "PYTHONPATH=untracked/scratch/rv-p625:src pytest",
            "docker run -v $PWD/untracked/scratch/rv-p625:/data img",
            "echo ${D:-untracked/scratch/rv-p625}",
            "ls [untracked/scratch/rv-p625]",
            "cp untracked/scratch/rv-p625\\\n  /dest",
            "tool --dirs=untracked/scratch/rv-p625,other",
            "f(untracked/scratch/rv-p625)",
            "a=untracked/scratch/rv-p625=b",
            "cat xuntracked/scratch/rv-p625",
        ],
    )
    def test_the_entry_or_a_path_inside_it_is_named(self, command: str) -> None:
        """When unsure whether a command names the entry, it does: a false hold costs disk."""
        assert command_names_path(command, "untracked/scratch/rv-p625")

    @pytest.mark.parametrize(
        "command",
        [
            "cat untracked/scratch/rv-p625b/x",
            "cat untracked/scratch/rv-p625.bak",
            "cat untracked/scratch/rv-p625_old",
        ],
    )
    def test_a_sibling_sharing_the_prefix_is_not_named(self, command: str) -> None:
        assert not command_names_path(command, "untracked/scratch/rv-p625")

    @pytest.mark.parametrize(
        "command",
        ["ls untracked/scratch/s-X", "ls untracked/scratch/s-X/", "rm untracked/scratch/s-X/*"],
    )
    def test_the_directory_itself_is_named(self, command: str) -> None:
        assert command_names_path(command, "untracked/scratch/s-X", itself=True)

    def test_a_child_path_does_not_name_the_directory_itself(self) -> None:
        command = "pytest > untracked/scratch/s-X/out.txt 2>&1"
        assert not command_names_path(command, "untracked/scratch/s-X", itself=True)
        assert command_names_path(command, "untracked/scratch/s-X")


REL = "untracked/scratch/s-X"
OTHER_CHECKOUT = "/workspace/untracked/scratch/s-X/job.py"
MINE = "/workspace/untracked/worktrees/wt/untracked/scratch/s-X"


class TestRelativeNeedleStaysInItsCheckout:
    """A relative needle matches a relative token only, never a path into another checkout."""

    ROOT = "/workspace/untracked/worktrees/wt"

    @pytest.mark.parametrize(
        "command",
        [
            f"python {OTHER_CHECKOUT}",
            "cat /srv/other/foo/untracked/scratch/s-X/a",
            "PYTHONPATH=/workspace/untracked/scratch/s-X:src pytest",
            "cat '/workspace/untracked/scratch/s-X/a'",
        ],
    )
    def test_a_literal_path_into_another_checkout_does_not_name_it(self, command: str) -> None:
        assert not command_names_path(command, REL, root=self.ROOT)

    @pytest.mark.parametrize(
        "command",
        [
            "cat untracked/scratch/s-X/a",
            "cd untracked/scratch/s-X && ls",
            "python ./untracked/scratch/s-X/job.py",
            "cat ../untracked/scratch/s-X/a",
            "cat foo/untracked/scratch/s-X/a",
            "-v $PWD/untracked/scratch/s-X:/d",
            "--dir=untracked/scratch/s-X",
            "cat ${PWD}/untracked/scratch/s-X",
            "cat ${ROOT}/untracked/scratch/s-X/a",
            "cat $(pwd)/untracked/scratch/s-X",
            'cat "$PWD"/untracked/scratch/s-X',
            "cat `pwd`/untracked/scratch/s-X",
            "cat ~/untracked/scratch/s-X",
            f"cat {ROOT}/untracked/scratch/s-X/a",
            # A glob or an escape can expand to this checkout, so it proves nothing.
            "cat /elsewhere/*/untracked/scratch/s-X/a",
            "cat /elsewher?/untracked/scratch/s-X/a",
            "cat /else\\ where/untracked/scratch/s-X/a",
        ],
    )
    def test_anything_not_proven_elsewhere_names_it(self, command: str) -> None:
        assert command_names_path(command, REL, root=self.ROOT)

    def test_a_symlink_alias_of_this_checkout_names_it(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        alias = tmp_path / "alias"
        alias.symlink_to(real)
        command = f"cat {alias}/untracked/scratch/s-X/a"
        assert command_names_path(command, REL, root=str(real))

    def test_without_a_known_checkout_root_nothing_is_proven_elsewhere(self) -> None:
        assert command_names_path(f"python {OTHER_CHECKOUT}", REL)

    def test_the_root_comes_from_the_entry_and_its_relative_path(self) -> None:
        assert checkout_root(MINE, REL) == self.ROOT
        assert checkout_root("/elsewhere/s-X", REL) is None

    def test_the_absolute_needle_is_unchanged(self) -> None:
        assert command_names_path(f"cat {MINE}/a", MINE)

    def test_entry_liveness_ignores_another_checkouts_absolute_path(self) -> None:
        inputs = _inputs(commands=(f"python {OTHER_CHECKOUT}",), process_texts={4: OTHER_CHECKOUT})
        reasons = entry_liveness(
            Path(MINE),
            relative=REL,
            root_ctime_ns=int((_NOW - 99999) * _NS),
            birth=None,
            inputs=inputs,
        )
        assert reasons == ()

    def test_entry_liveness_still_pins_on_a_relative_token(self) -> None:
        inputs = _inputs(commands=("cd ./untracked/scratch/s-X",), process_texts={4: "x"})
        reasons = entry_liveness(
            Path(MINE),
            relative=REL,
            root_ctime_ns=int((_NOW - 99999) * _NS),
            birth=None,
            inputs=inputs,
        )
        assert reasons == ("a tracked background command names the entry",)

    def test_session_hold_ignores_another_checkouts_absolute_path(self) -> None:
        reasons = session_hold_reasons(
            resolved=Path(MINE),
            relative=REL,
            cwds={},
            commands=("make -C /workspace/untracked/scratch/s-X",),
            process_texts={4: "ls /workspace/untracked/scratch/s-X/"},
        )
        assert reasons == ()

    def test_session_hold_still_pins_on_a_relative_token(self) -> None:
        reasons = session_hold_reasons(
            resolved=Path(MINE),
            relative=REL,
            cwds={},
            commands=("make -C untracked/scratch/s-X",),
            process_texts={},
        )
        assert reasons == ("a tracked background command names the session directory",)


T_REL = "untracked/scratch/t.txt"
T_ROOT = "/workspace/untracked/worktrees/wt"
T_OTHER = "/workspace/untracked/worktrees/OTHER"
T_RECORD = (
    f"cd {T_OTHER} && mkdir -p untracked/scratch && PYTHONPATH=src python -m pytest -q x.py "
    f"> {T_REL} 2>&1; tail -n 12 {T_REL}"
)


class TestLeadingCdResolvesRelativeNeedle:
    """A first-statement ``cd <literal absolute path>`` fixes where a bare relative token points."""

    def test_the_real_record_does_not_pin_another_checkouts_entry(self) -> None:
        assert not command_names_path(T_RECORD, T_REL, root=T_ROOT)

    def test_a_semicolon_after_the_cd_pins(self) -> None:
        """A failed cd followed by ``;`` runs the rest in the original directory."""
        assert command_names_path(f"cd {T_OTHER}; cat {T_REL}", T_REL, root=T_ROOT)

    def test_a_lone_ampersand_pins(self) -> None:
        """``cd /other && sleep 9 & rm ...``: the cd ran in a background subshell."""
        command = f"cd {T_OTHER} && sleep 9 & rm -rf {T_REL}"
        assert command_names_path(command, T_REL, root=T_ROOT)

    @pytest.mark.parametrize("redirect", ["&& true", "> o 2>&1", "&> o"])
    def test_a_non_lone_ampersand_does_not_pin(self, redirect: str) -> None:
        command = f"cd {T_OTHER} && cat {T_REL} {redirect}"
        assert not command_names_path(command, T_REL, root=T_ROOT)

    @pytest.mark.parametrize(
        "tool",
        [
            f'tmux new -c {T_ROOT} "rm -rf {T_REL}"',
            f"docker compose --project-directory {T_ROOT} run x {T_REL}",
            f"systemd-run --working-directory={T_ROOT} rm {T_REL}",
            f"just -d {T_ROOT} rm {T_REL}",
            f"tool -v {T_ROOT}:/d {T_REL}",
            f"tool --dir={T_ROOT}/sub {T_REL}",
            f"tool {T_ROOT}/*/x {T_REL}",
        ],
    )
    def test_a_tool_that_can_move_its_own_directory_pins(self, tool: str) -> None:
        assert command_names_path(f"cd {T_OTHER} && {tool}", T_REL, root=T_ROOT)

    def test_an_absolute_path_inside_a_symlink_alias_of_root_pins(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        alias = tmp_path / "alias"
        alias.symlink_to(real)
        command = f"cd {T_OTHER} && tool --where {alias}/sub {T_REL}"
        assert command_names_path(command, T_REL, root=str(real))

    @pytest.mark.parametrize("dynamic", ["$HOME", "${R}", "$(pwd)", "`pwd`", "~/x"])
    def test_a_runtime_built_path_in_the_rest_pins(self, dynamic: str) -> None:
        command = f"cd {T_OTHER} && tool {dynamic}/w {T_REL}"
        assert command_names_path(command, T_REL, root=T_ROOT)

    def test_an_absolute_path_elsewhere_in_the_rest_does_not_pin(self) -> None:
        command = f"cd {T_OTHER} && tool /usr/bin/x $? {T_REL}"
        assert not command_names_path(command, T_REL, root=T_ROOT)

    def test_a_cd_target_with_a_dotdot_component_pins(self) -> None:
        assert command_names_path(f"cd {T_OTHER}/../wt && cat {T_REL}", T_REL, root=T_ROOT)
        assert command_names_path(f"cd {T_OTHER}/.. && cat {T_REL}", T_REL, root=T_ROOT)

    @pytest.mark.parametrize(
        "tool",
        [
            f'tmux new -d -c ../../.. "rm -rf {T_REL}"',
            f"just -d ../../.. clean {T_REL}",
            f"tool --dir=../.. {T_REL}",
            f"tool '..' {T_REL}",
            f"just -d.. clean {T_REL}",
            f"tool --dirs=a,.. {T_REL}",
            f"cat a..b {T_REL}",
        ],
    )
    def test_any_dotdot_in_the_rest_pins(self, tool: str) -> None:
        # Any `..` holds, even inside a name: a flag glued to `..` climbs, and a
        # stray dotted name only delays cleanup.
        command = f"cd {T_OTHER} && {tool}"
        assert command_names_path(command, T_REL, root=T_ROOT)

    def test_a_symlinked_untracked_in_the_other_checkout_pins(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        (root / "untracked" / "scratch").mkdir(parents=True)
        other = tmp_path / "other"
        other.mkdir()
        (other / "untracked").symlink_to(root / "untracked")
        assert command_names_path(f"cd {other} && cat {T_REL}", T_REL, root=str(root))

    def test_a_symlinked_scratch_in_the_other_checkout_pins(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        (root / "untracked" / "scratch").mkdir(parents=True)
        other = tmp_path / "other"
        (other / "untracked").mkdir(parents=True)
        (other / "untracked" / "scratch").symlink_to(root / "untracked" / "scratch")
        assert command_names_path(f"cd {other} && cat {T_REL}", T_REL, root=str(root))

    def test_a_separate_real_checkout_still_releases(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        (root / "untracked" / "scratch").mkdir(parents=True)
        other = tmp_path / "other"
        (other / "untracked" / "scratch").mkdir(parents=True)
        assert not command_names_path(f"cd {other} && cat {T_REL}", T_REL, root=str(root))

    def test_a_dot_slash_token_resolves_the_same(self) -> None:
        assert not command_names_path(f"cd {T_OTHER} && cat ./{T_REL}", T_REL, root=T_ROOT)

    def test_a_cd_into_this_checkout_pins(self) -> None:
        assert command_names_path(f"cd {T_ROOT} && cat {T_REL}", T_REL, root=T_ROOT)

    def test_a_cd_through_a_symlink_to_this_checkout_pins(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        alias = tmp_path / "alias"
        alias.symlink_to(real)
        assert command_names_path(f"cd {alias} && cat {T_REL}", T_REL, root=str(real))

    def test_an_unknown_root_pins(self) -> None:
        assert command_names_path(T_RECORD, T_REL)

    def test_no_leading_cd_pins(self) -> None:
        assert command_names_path(f"mkdir x && cat {T_REL}", T_REL, root=T_ROOT)

    @pytest.mark.parametrize(
        "target",
        ['"$X"', "~/x", "$(pwd)", "$X", "`pwd`", "'/a b'", "/a/*", "/a\\ b", "untracked/x"],
    )
    def test_a_dynamic_or_relative_cd_target_pins(self, target: str) -> None:
        assert command_names_path(f"cd {target} && cat {T_REL}", T_REL, root=T_ROOT)

    @pytest.mark.parametrize(
        "later",
        [
            f"cd {T_ROOT}",
            f"pushd {T_ROOT}",
            "popd",
            "CHDIR x",
            f"git -C {T_ROOT} add {T_REL}",
            f"make --directory={T_ROOT} -f {T_REL}",
            f"pytest --rootdir {T_ROOT} {T_REL}",
            f"npm --prefix {T_ROOT} run x {T_REL}",
            f"git --work-tree={T_ROOT} add {T_REL}",
            f"git --git-dir={T_ROOT}/.git add {T_REL}",
            f"tool --cwd {T_ROOT} {T_REL}",
            f"env -C {T_ROOT} cat {T_REL}",
            f"python -c \"import os; os.chdir('{T_ROOT}')\"",
        ],
    )
    def test_a_later_base_change_pins(self, later: str) -> None:
        command = f"cd {T_OTHER} && {later} && cat {T_REL}"
        assert command_names_path(command, T_REL, root=T_ROOT)

    def test_a_later_cd_after_the_needle_still_pins(self) -> None:
        command = f"cd {T_OTHER} && cat {T_REL}; cd {T_ROOT}"
        assert command_names_path(command, T_REL, root=T_ROOT)

    def test_a_climbing_token_pins(self) -> None:
        assert command_names_path(f"cd {T_OTHER} && cat ../{T_REL}", T_REL, root=T_ROOT)

    def test_one_climbing_occurrence_pins_even_beside_a_resolved_one(self) -> None:
        command = f"cd {T_OTHER} && cat {T_REL} ../{T_REL}"
        assert command_names_path(command, T_REL, root=T_ROOT)

    def test_the_absolute_prefix_rule_still_decides_its_own_occurrence(self) -> None:
        command = f"cd {T_OTHER} && cat {T_ROOT}/{T_REL}"
        assert command_names_path(command, T_REL, root=T_ROOT)

    def test_an_absolute_needle_ignores_the_leading_cd(self) -> None:
        assert command_names_path(f"cd {T_OTHER} && cat {T_ROOT}/{T_REL}", f"{T_ROOT}/{T_REL}")


class TestLiveProcessesHoldWhatTheyName:
    """Plan 00646: a running process naming an entry, or holding a file in it, holds it."""

    def test_a_process_whose_cmdline_or_environment_names_the_entry_is_live(self) -> None:
        inputs = LivenessInputs(
            cwds={1: Path("/elsewhere")},
            background=BackgroundRecords(()),
            min_age_minutes=30,
            now=_NOW,
            process_texts={9: f"python worker.py --out {ENTRY}/x.log"},
        )
        reasons = entry_liveness(
            ENTRY, relative=None, root_ctime_ns=_OLD_CTIME_NS, birth=None, inputs=inputs
        )
        assert reasons == ("process 9 names the entry in its command line or environment",)

    def test_a_process_holding_a_file_inside_the_entry_is_live(self) -> None:
        inputs = LivenessInputs(
            cwds={1: Path("/elsewhere")},
            background=BackgroundRecords(()),
            min_age_minutes=30,
            now=_NOW,
            open_paths={9: (ENTRY / "deep" / "x.log",)},
        )
        reasons = entry_liveness(
            ENTRY, relative=None, root_ctime_ns=_OLD_CTIME_NS, birth=None, inputs=inputs
        )
        assert reasons == ("process 9 holds a file inside the entry open",)

    def test_cmdline_and_environment_are_read(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        work = tmp_path / "work"
        work.mkdir()
        (proc / "123").mkdir(parents=True)
        (proc / "123" / "cwd").symlink_to(work)
        (proc / "123" / "cmdline").write_bytes(b"make\0-C\0untracked/scratch/x\0")
        (proc / "123" / "environ").write_bytes(b"OUT=untracked/scratch/y\0HOME=/root\0")
        (proc / "123" / "fd").mkdir()
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        text = reading.texts[123]
        assert ENVIRON_SEPARATOR in text
        assert "-C untracked/scratch/x" in text
        assert "OUT=untracked/scratch/y" in text

    @pytest.mark.parametrize("word", ["CDPATH=..", "OLDPWD=.."])
    def test_a_harmless_environment_does_not_hold_another_checkouts_entry(
        self, tmp_path: Path, word: str
    ) -> None:
        # Read from a fake /proc, so the real separator between the two parts is used.
        proc = tmp_path / "proc"
        other = tmp_path / "other"
        other.mkdir()
        (proc / "123").mkdir(parents=True)
        (proc / "123" / "cwd").symlink_to(other)
        (proc / "123" / "cmdline").write_bytes(b"cat\0untracked/scratch/qa2.txt\0")
        environ = f"PWD={other}\0{word}\0HOME=/root\0".encode()
        (proc / "123" / "environ").write_bytes(environ)
        (proc / "123" / "fd").mkdir()
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        held = entry_in_use(
            "qa2.txt",
            root=tmp_path / "work" / "untracked" / "scratch",
            relative_root="untracked/scratch",
            reading=reading,
            background=BackgroundRecords(()),
        )
        assert held is False

    def test_an_unreadable_environment_is_an_unreadable_process(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        work = tmp_path / "work"
        work.mkdir()
        (proc / "123").mkdir(parents=True)
        (proc / "123" / "cwd").symlink_to(work)
        (proc / "123" / "environ").mkdir()  # reading fails, but not as "exited"
        reading = read_process_cwds(proc_root=proc, own_pid=999)
        assert reading.unreadable == (123,)


class TestProcessCwds:
    def test_a_cwd_at_the_entry_is_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(cwds={42: ENTRY}),
        )
        assert reasons == ("process 42 has its working directory inside the entry",)

    def test_a_cwd_below_the_entry_is_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(cwds={7: ENTRY / "a" / "b"}),
        )
        assert len(reasons) == 1

    def test_a_sibling_sharing_a_prefix_is_not_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(cwds={7: Path("/p/untracked/scratch/probe-2")}),
        )
        assert reasons == ()

    def test_a_cwd_above_the_entry_is_not_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(cwds={7: ENTRY.parent}),
        )
        assert reasons == ()


class TestBackgroundCommands:
    def test_a_command_naming_the_absolute_path_is_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(commands=(f"python {ENTRY}/run.py &",)),
        )
        assert reasons == ("a tracked background command names the entry",)

    def test_a_command_naming_the_relative_path_is_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative="untracked/scratch/probe",
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(commands=("cd untracked/scratch/probe && make &",)),
        )
        assert reasons == ("a tracked background command names the entry",)

    def test_an_unrelated_command_is_not_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative="untracked/scratch/probe",
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(commands=("sleep 600 &",)),
        )
        assert reasons == ()

    def test_unreadable_records_make_every_entry_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=_inputs(error="bg.jsonl line 2 is not JSON"),
        )
        assert reasons == (
            "background-process records could not be read (bg.jsonl line 2 is not JSON)",
        )


class TestMinimumAge:
    def test_a_young_root_ctime_is_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=int((_NOW - 60) * _NS),
            birth=None,
            inputs=_inputs(min_age_minutes=30),
        )
        assert reasons == ("younger than the minimum age of 30 minutes",)

    def test_a_young_birth_is_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=_NOW - 60,
            inputs=_inputs(min_age_minutes=30),
        )
        assert reasons == ("younger than the minimum age of 30 minutes",)

    def test_an_old_entry_is_not_live(self) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=_NOW - 7200,
            inputs=_inputs(min_age_minutes=30),
        )
        assert reasons == ()

    @pytest.mark.parametrize("minutes", [0])
    def test_a_zero_minimum_age_never_makes_an_entry_live(self, minutes: int) -> None:
        reasons = entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=int(_NOW * _NS),
            birth=None,
            inputs=_inputs(min_age_minutes=minutes),
        )
        assert reasons == ()


def test_every_reason_is_reported() -> None:
    reasons = entry_liveness(
        ENTRY,
        relative=None,
        root_ctime_ns=int((_NOW - 60) * _NS),
        birth=None,
        inputs=_inputs(cwds={1: ENTRY}, commands=(str(ENTRY),)),
    )
    assert len(reasons) == 3


class TestDotDotIsNarrowedToTheSessionPath:
    """Plan 00646 Task 2.5: only a ``..`` that may resolve through the session pins its siblings."""

    NEEDLE = "/p/untracked/scratch/s-X"
    CHILD = "/p/untracked/scratch/s-X/work"

    @pytest.mark.parametrize(
        "text",
        [
            f"python {CHILD}/job.py --lib /usr/lib/../share/x",
            f"python {CHILD}/job.py PATH=/opt/tool/bin/..:/usr/bin",
            f"python {CHILD}/job.py --note 'a..b' --ver 1..2",
        ],
    )
    def test_an_unrelated_dotdot_does_not_hold_the_siblings(self, text: str) -> None:
        assert not text_names_session(text, [self.NEEDLE])

    @pytest.mark.parametrize(
        "text",
        [
            f"cat {NEEDLE}/../x {CHILD}/a",
            f"ls {CHILD}/.. {CHILD}/a",
            f"cd {CHILD} && cat ../cache/x",
            f"cd {CHILD} && ls x/..",
            f"cat {CHILD}/../cache/x",
        ],
    )
    def test_a_dotdot_that_resolves_through_the_session_holds_them(self, text: str) -> None:
        assert text_names_session(text, [self.NEEDLE])

    def test_text_naming_the_session_itself_holds_whatever_it_climbs(self) -> None:
        assert text_names_session(f"make -C {self.NEEDLE}", [self.NEEDLE])


class TestSessionHoldIsOneJudgement:
    def test_a_cwd_inside_a_child_holds_no_sibling(self) -> None:
        reasons = session_hold_reasons(
            resolved=Path("/p/s"),
            relative=None,
            cwds={7: Path("/p/s/work")},
            commands=(),
            process_texts={},
        )
        assert reasons == ()

    def test_a_cwd_at_the_session_holds(self) -> None:
        reasons = session_hold_reasons(
            resolved=Path("/p/s"),
            relative=None,
            cwds={7: Path("/p/s")},
            commands=(),
            process_texts={},
        )
        assert len(reasons) == 1


class TestFinishedRecordsAreSetApart:
    """N838: with ``release_finished`` an exited-pid record is returned apart, never dropped."""

    def _read(
        self, tmp_path: Path, record: dict[str, object], proc: Path | None = None
    ) -> BackgroundRecords:
        state = tmp_path / "bg.jsonl"
        _write_records(state, record)
        root = proc or tmp_path / "proc"
        root.mkdir(exist_ok=True)
        return read_background_records(
            state, now=_NOW, max_age_hours=24, proc_root=root, release_finished=True
        )

    def test_an_exited_pid_goes_to_finished(self, tmp_path: Path) -> None:
        records = self._read(tmp_path, {"command": "x &", "pid": 77, "recorded_at": _NOW - 60})
        assert records.commands == ()
        assert records.finished == ("x &",)

    def test_a_reused_pid_goes_to_finished(self, tmp_path: Path) -> None:
        proc = _proc_with(tmp_path, 77, start_ticks=_START_TICKS)
        record = {"command": "x &", "pid": 77, "pid_start": 1, "recorded_at": _NOW - 60}
        assert self._read(tmp_path, record, proc).finished == ("x &",)

    def test_a_running_pid_stays_in_commands(self, tmp_path: Path) -> None:
        proc = _proc_with(tmp_path, 77)
        record = {"command": "x &", "pid": 77, "pid_start": _START_TICKS, "recorded_at": _NOW - 60}
        records = self._read(tmp_path, record, proc)
        assert records.commands == ("x &",)
        assert records.finished == ()

    def test_an_unreadable_process_stays_in_commands(self, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        (proc / "77" / "stat").mkdir(parents=True)
        record = {"command": "x &", "pid": 77, "recorded_at": _NOW - 60}
        assert self._read(tmp_path, record, proc).commands == ("x &",)

    def test_a_record_with_no_pid_goes_to_finished(self, tmp_path: Path) -> None:
        """N846: nothing in the record shows it alive; the /proc scans and the quiet window decide."""
        records = self._read(tmp_path, {"command": "x &", "recorded_at": _NOW - 60})
        assert records.commands == ()
        assert records.finished == ("x &",)

    def test_a_shell_backgrounded_record_with_no_pid_goes_to_finished(self, tmp_path: Path) -> None:
        record = {"command": "nohup x &", "run_in_background": False, "recorded_at": _NOW - 60}
        records = self._read(tmp_path, record)
        assert records.commands == ()
        assert records.finished == ("nohup x &",)

    def test_a_pidless_record_past_the_age_limit_is_dropped(self, tmp_path: Path) -> None:
        records = self._read(tmp_path, {"command": "x &", "recorded_at": _NOW - 25 * 3600})
        assert records == BackgroundRecords((), "")

    def test_the_default_read_is_unchanged(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _write_records(state, {"command": "x &", "pid": 77, "recorded_at": _NOW - 60})
        (tmp_path / "proc").mkdir()
        records = read_background_records(state, now=_NOW, proc_root=tmp_path / "proc")
        assert records == BackgroundRecords(("x &",), "")

    def test_the_default_read_holds_a_pidless_record(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _write_records(state, {"command": "x &", "recorded_at": _NOW - 60})
        records = read_background_records(state, now=_NOW, proc_root=tmp_path / "proc")
        assert records == BackgroundRecords(("x &",), "")


class TestPidlessRecordIsReleasedOnceQuiet:
    """N846: a record with no pid holds an entry only while it is not quiet, or a process names it."""

    _QUIET = 3600.0

    def _liveness(
        self,
        tmp_path: Path,
        *,
        idle: float,
        record: dict[str, object] | None = None,
        process_texts: dict[int, str] | None = None,
    ) -> tuple[str, ...]:
        state = tmp_path / "bg.jsonl"
        _write_records(
            state, record or {"command": f"pytest > {ENTRY}/t7.txt", "recorded_at": _NOW - 60}
        )
        (tmp_path / "proc").mkdir(exist_ok=True)
        background = read_background_records(
            state, now=_NOW, max_age_hours=24, proc_root=tmp_path / "proc", release_finished=True
        )
        inputs = LivenessInputs(
            cwds={},
            background=background,
            min_age_minutes=0,
            now=_NOW,
            process_texts=process_texts or {},
            finished_quiet_seconds=self._QUIET,
        )
        return entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=inputs,
            idle_seconds=idle,
        )

    def test_an_entry_quiet_past_the_window_is_not_live(self, tmp_path: Path) -> None:
        assert self._liveness(tmp_path, idle=2 * self._QUIET) == ()

    def test_an_entry_changed_inside_the_window_is_live(self, tmp_path: Path) -> None:
        reasons = self._liveness(tmp_path, idle=self._QUIET / 2)
        assert any("quiet window" in reason for reason in reasons)

    def test_a_live_process_naming_the_entry_holds_it(self, tmp_path: Path) -> None:
        reasons = self._liveness(
            tmp_path, idle=2 * self._QUIET, process_texts={9: f"pytest > {ENTRY}/t7.txt"}
        )
        assert any("process 9" in reason for reason in reasons)

    def test_a_shell_backgrounded_record_is_released(self, tmp_path: Path) -> None:
        record = {
            "command": f"nohup make > {ENTRY}/eh.txt &",
            "run_in_background": False,
            "recorded_at": _NOW - 60,
        }
        assert self._liveness(tmp_path, idle=2 * self._QUIET, record=record) == ()


class TestFinishedCommandHoldsUntilQuiet:
    def _liveness(self, idle: float | None, quiet: float | None) -> tuple[str, ...]:
        inputs = LivenessInputs(
            cwds={},
            background=BackgroundRecords((), finished=(f"tail {ENTRY}/a",)),
            min_age_minutes=0,
            now=_NOW,
            finished_quiet_seconds=quiet,
        )
        return entry_liveness(
            ENTRY,
            relative=None,
            root_ctime_ns=_OLD_CTIME_NS,
            birth=None,
            inputs=inputs,
            idle_seconds=idle,
        )

    def test_it_holds_inside_the_window(self) -> None:
        assert self._liveness(idle=10.0, quiet=60.0)

    def test_it_is_released_once_quiet(self) -> None:
        assert self._liveness(idle=60.0, quiet=60.0) == ()

    def test_it_holds_when_the_window_or_idle_time_is_unknown(self) -> None:
        assert self._liveness(idle=1e9, quiet=None)
        assert self._liveness(idle=None, quiet=60.0)


class TestAncestorPids:
    """The chain of parents a process is blocked behind, read from ``stat``."""

    @staticmethod
    def _stat(proc: Path, pid: int, text: str) -> None:
        (proc / str(pid)).mkdir(parents=True, exist_ok=True)
        (proc / str(pid) / "stat").write_text(text, encoding="utf-8")

    def test_it_walks_parents_to_the_top_and_excludes_the_start(self, tmp_path: Path) -> None:
        self._stat(tmp_path, 30, "30 (a b) S 20 1")
        self._stat(tmp_path, 20, "20 (sh) S 10 1")
        self._stat(tmp_path, 10, "10 (init) S 0 1")
        assert ancestor_pids(30, proc_root=tmp_path) == frozenset({20, 10})

    def test_a_command_name_with_parentheses_does_not_confuse_the_parent_field(
        self, tmp_path: Path
    ) -> None:
        self._stat(tmp_path, 30, "30 (x) S 9) S 20 1")
        self._stat(tmp_path, 20, "20 (sh) S 0 1")
        assert ancestor_pids(30, proc_root=tmp_path) == frozenset({20})

    def test_an_unreadable_link_ends_the_chain_and_a_cycle_terminates(self, tmp_path: Path) -> None:
        self._stat(tmp_path, 30, "30 (a) S 20 1")
        self._stat(tmp_path, 20, "20 (b) S 30 1")
        assert ancestor_pids(30, proc_root=tmp_path) == frozenset({20})
        assert ancestor_pids(99, proc_root=tmp_path) == frozenset()
