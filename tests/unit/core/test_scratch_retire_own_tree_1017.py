"""scratch retire does not count its own process tree or its own record as a user (#1017).

A retire run in the background, as the long-running guard asks for a slow command,
was refused for its own entry: the wrapper shell running it and the tracked
background record of that very command name the entry, and both counted as users.
What waits on the retire (its ancestors) cannot be using the entry by NAMING it, and
a background command whose only mention of the entry is a `scratch retire` of it is
the retire itself. Every other hold stays: an ancestor working inside the entry or
holding a file in it open, any process that is not an ancestor, and a background
command that also does something else with the entry.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_retire import RetireResult, retire_entries
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from tests.support.scratch_tree import GitProject, build_git_project

_SESSION = "s-20200101T000000Z-aaaaaaaa"


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _fake_process(proc: Path, pid: int, *, ppid: int, cwd: Path, cmdline: str = "sh") -> None:
    entry = proc / str(pid)
    entry.mkdir(parents=True, exist_ok=True)
    (entry / "cwd").symlink_to(cwd)
    (entry / "stat").write_text(f"{pid} (sh) S {ppid} 1 1 0\n", encoding="utf-8")
    (entry / "cmdline").write_bytes(cmdline.replace(" ", "\0").encode() + b"\0")
    (entry / "environ").write_bytes(b"HOME=/root\0")


def _line(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


def _own_entry(gp: GitProject, name: str = "probe") -> Path:
    gp.tree.file(f"{_SESSION}/{name}/a.log", b"noise\n")
    return gp.tree.root / _SESSION / name


def _record(gp: GitProject, *commands: str) -> None:
    records = get_untracked_dir(gp.project)
    records.mkdir(parents=True, exist_ok=True)
    (records / "background-processes.jsonl").write_text(
        "".join(json.dumps({"command": command}) + "\n" for command in commands)
    )


def _retire_from(gp: GitProject, proc: Path, name: str = "probe") -> RetireResult:
    session = gp.tree.root / _SESSION
    return retire_entries(gp.project, session, [name], proc_root=proc, own_pid=900, cwd=session)


def _process_tree(proc: Path, tmp_path: Path, entry: Path) -> None:
    """Retire (900) under a timeout (800) under the wrapper shell (700); both name the entry."""
    _fake_process(
        proc, 900, ppid=800, cwd=tmp_path, cmdline=f"python3 -m cli scratch retire {entry}"
    )
    _fake_process(
        proc,
        800,
        ppid=700,
        cwd=tmp_path,
        cmdline=f"timeout 120 hooks-daemon scratch retire {entry}",
    )
    _fake_process(
        proc, 700, ppid=1, cwd=tmp_path, cmdline=f"bash -c hooks-daemon scratch retire {entry}"
    )


class TestOwnProcessTree:
    def test_ancestors_naming_the_entry_do_not_hold_it(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        entry = _own_entry(gp)
        proc = tmp_path / "fakeproc"
        _process_tree(proc, tmp_path, entry)
        result = _retire_from(gp, proc)
        assert not result.refused, _line(result, "probe")
        assert not entry.exists()

    def test_a_process_that_is_not_an_ancestor_naming_the_entry_still_holds_it(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        entry = _own_entry(gp)
        proc = tmp_path / "fakeproc"
        _process_tree(proc, tmp_path, entry)
        _fake_process(proc, 5000, ppid=1, cwd=tmp_path, cmdline=f"tail -f {entry}/a.log")
        result = _retire_from(gp, proc)
        assert result.refused
        assert entry.exists()
        assert "5000" in _line(result, "probe")

    def test_an_ancestor_working_inside_the_entry_still_holds_it(
        self, gp: GitProject, tmp_path: Path
    ) -> None:
        entry = _own_entry(gp)
        proc = tmp_path / "fakeproc"
        _fake_process(proc, 900, ppid=800, cwd=tmp_path, cmdline=f"cli scratch retire {entry}")
        _fake_process(proc, 800, ppid=1, cwd=entry, cmdline=f"bash -c scratch retire {entry}")
        result = _retire_from(gp, proc)
        assert result.refused
        assert entry.exists()


class TestOwnBackgroundRecord:
    @pytest.mark.parametrize(
        "template",
        [
            "/workspace/bin/hooks-daemon scratch retire {entry}",
            "cd /workspace && timeout 500 bin/hooks-daemon scratch retire {entry} > out.txt 2>&1",
            "bin/hooks-daemon scratch retire {entry} --dry-run && bin/hooks-daemon scratch retire {entry}",
            # The five shapes the v3.80.14 pattern missed (#1017, second half).
            '"$CLAUDE_PROJECT_DIR/.claude/hooks-daemon/bin/hooks-daemon" scratch retire {entry}',
            "'/work space/bin/hooks-daemon' scratch retire {entry}",
            'KEEP_RUNNING_BECAUSE="slow retire" bin/hooks-daemon scratch retire {entry}',
            "bin/hooks-daemon --project-root /workspace scratch retire {entry}",
            "( bin/hooks-daemon scratch retire {entry} )",
            "{{ bin/hooks-daemon scratch retire {entry}; }}",
        ],
    )
    def test_a_record_that_only_retires_the_entry_does_not_hold_it(
        self, gp: GitProject, tmp_path: Path, template: str
    ) -> None:
        entry = _own_entry(gp)
        proc = tmp_path / "fakeproc"
        _process_tree(proc, tmp_path, entry)
        _record(gp, template.format(entry=entry))
        result = _retire_from(gp, proc)
        assert not result.refused, _line(result, "probe")
        assert not entry.exists()

    @pytest.mark.parametrize(
        "template",
        [
            "tail -f {entry}/a.log; bin/hooks-daemon scratch retire {entry}",
            "pytest --basetemp={entry} && bin/hooks-daemon scratch retire {entry}",
            "bin/hooks-daemon scratch retire other | tee {entry}/log.txt",
            "echo scratch retire {entry}",
            "bin/hooks-daemon scratch retire {entry} > {entry}/out.txt 2>&1",
            "bin/hooks-daemon scratch retire {entry} 2>{entry}/err.txt",
            # The widened shapes still keep a real use beside the retire.
            "( cd {entry} && make ); bin/hooks-daemon scratch retire {entry}",
            "{{ tail -f {entry}/a.log; }}; bin/hooks-daemon scratch retire {entry}",
            'OUT="{entry}/x" bin/hooks-daemon scratch list',
            "bin/hooks-daemon --project-root {entry} scratch list",
            # A retire of ANOTHER entry never hides what its own words point into (.2's review).
            "bin/hooks-daemon --log-file {entry}/retire.log scratch retire other",
            'LOG="{entry}/x.log" bin/hooks-daemon scratch retire other',
            "LOG={entry}/x.log bin/hooks-daemon scratch retire other",
            "env --chdir={entry} bin/hooks-daemon scratch retire other",
            "bin/hooks-daemon scratch retire $(cat {entry}/list)",
            "bin/hooks-daemon scratch retire `cat {entry}/list`",
            "bin/hooks-daemon scratch retire other < <(cat {entry}/list)",
        ],
    )
    def test_a_record_that_also_uses_the_entry_still_holds_it(
        self, gp: GitProject, tmp_path: Path, template: str
    ) -> None:
        entry = _own_entry(gp)
        proc = tmp_path / "fakeproc"
        _process_tree(proc, tmp_path, entry)
        _record(gp, template.format(entry=entry))
        result = _retire_from(gp, proc)
        assert result.refused
        assert entry.exists()


def test_the_sweep_still_counts_a_retire_record_as_a_user(gp: GitProject) -> None:
    """Only `scratch retire` sets the exclusion: the sweep judges as before."""
    from claude_code_hooks_daemon.core.scratch_liveness import BackgroundRecords, entry_liveness

    entry = _own_entry(gp)
    command = f"bin/hooks-daemon scratch retire {entry}"
    from claude_code_hooks_daemon.core.scratch_liveness import LivenessInputs

    inputs = LivenessInputs(
        cwds={}, background=BackgroundRecords(commands=(command,)), min_age_minutes=0, now=0.0
    )
    reasons = entry_liveness(entry, relative=None, root_ctime_ns=0, birth=None, inputs=inputs)
    assert "a tracked background command names the entry" in reasons
