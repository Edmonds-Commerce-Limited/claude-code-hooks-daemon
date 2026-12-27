"""Scratch entry liveness (Plan 00627 Task 1.5, DESIGN.md section 4)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_liveness import (
    command_names_path,
    read_process_cwds,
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

    def test_no_proc_root_reads_nothing(self, tmp_path: Path) -> None:
        reading = read_process_cwds(proc_root=tmp_path / "absent", own_pid=1)
        assert dict(reading.cwds) == {}
        assert reading.unreadable == ()


def _parents(proc: Path, parents: dict[int, int]) -> None:
    for pid, parent in parents.items():
        (proc / str(pid)).mkdir(parents=True, exist_ok=True)
        (proc / str(pid) / "status").write_text(f"Name:\tx\nPPid:\t{parent}\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("parents", "callers"),
    [
        ({9: 7, 7: 3, 3: 0, 5: 3}, {7, 3}),
        ({9: 7, 7: 9}, {7}),
        ({9: 7}, {7}),
        ({5: 3}, set()),
    ],
    ids=["up to the first process", "a circle ends", "a parent that is gone", "none known"],
)
def test_the_processes_the_reader_was_started_from_are_named(
    tmp_path: Path, parents: dict[int, int], callers: set[int]
) -> None:
    _parents(tmp_path, parents)

    assert read_process_cwds(proc_root=tmp_path, own_pid=9).callers == callers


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

        assert held in reading.open_paths.get(os.getpid(), ())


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
