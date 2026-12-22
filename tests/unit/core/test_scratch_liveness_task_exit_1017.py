"""A background record stops holding only once its task is shown to have exited (#1017).

Claude Code writes a ``run_in_background`` task's output to
``<root>/<project slug>/<session id>/tasks/<task id>.output`` and ends it with
``[exited with code N]`` when the command ends. That layout is undocumented, so the
marker is read as a positive end signal only: a missing, unreadable, ambiguous or
unparsable file, or one whose last line is not the marker, keeps today's hold for
``background_record_max_age_hours``. Releasing a job that still runs would let its
scratch be removed under it; every doubt therefore holds.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_liveness import PROC_ROOT, read_background_records

_NOW = 2_000_000_000.0
_SESSION = "00000000-0000-0000-0000-000000000000"
_TASK = "b00000000"
_COMMAND = "bin/hooks-daemon scratch new x && make -C untracked/scratch/x"
_EXITED = "44 passed in 3.1s\n\n[exited with code 0]\n"


def _record(state: Path, **fields: object) -> None:
    record: dict[str, object] = {
        "command": _COMMAND,
        "session_id": _SESSION,
        "background_task_id": _TASK,
        "run_in_background": True,
        "recorded_at": _NOW - 60,
    }
    record.update(fields)
    state.write_text(json.dumps({k: v for k, v in record.items() if v is not None}) + "\n")


def _task_file(root: Path, *, slug: str = "-workspace", task: str = _TASK) -> Path:
    path = root / slug / _SESSION / "tasks" / f"{task}.output"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _read(
    state: Path,
    root: Path,
    *,
    proc_root: Path = PROC_ROOT,
    release_finished: bool = False,
) -> tuple[str, ...]:
    records = read_background_records(
        state,
        now=_NOW,
        max_age_hours=24,
        task_output_roots=(root,),
        proc_root=proc_root,
        release_finished=release_finished,
    )
    assert not records.error, records.error
    return (*records.commands, *records.finished)


def test_a_task_whose_output_ends_with_the_exit_marker_holds_nothing(tmp_path: Path) -> None:
    state = tmp_path / "bg.jsonl"
    _record(state)
    _task_file(tmp_path / "root").write_text(_EXITED)
    assert _read(state, tmp_path / "root") == ()


def test_a_nonzero_exit_is_an_end_too(tmp_path: Path) -> None:
    state = tmp_path / "bg.jsonl"
    _record(state)
    _task_file(tmp_path / "root").write_text("boom\n[exited with code 137]\n")
    assert _read(state, tmp_path / "root") == ()


def test_an_ended_task_releases_under_release_finished_too(tmp_path: Path) -> None:
    state = tmp_path / "bg.jsonl"
    _record(state)
    _task_file(tmp_path / "root").write_text(_EXITED)
    assert _read(state, tmp_path / "root", release_finished=True) == ()


class TestEveryDoubtHolds:
    """The data-loss direction: anything short of a clear marker keeps the hold."""

    def test_a_missing_output_file_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        (tmp_path / "root").mkdir()
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_a_missing_root_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        assert _read(state, tmp_path / "absent") == (_COMMAND,)

    def test_a_running_task_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_text("collecting ...\n")
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_an_empty_output_file_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_text("")
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_a_marker_that_is_not_the_last_line_holds(self, tmp_path: Path) -> None:
        """The command printed the text itself, then went on running."""
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_text("[exited with code 0]\nstill going\n")
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    @pytest.mark.parametrize(
        "last",
        [
            "[exited with code]",
            "[exited with code x]",
            "exited with code 0",
            "[exited with code 0] x",
        ],
    )
    def test_a_line_that_only_resembles_the_marker_holds(self, tmp_path: Path, last: str) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_text(f"out\n{last}\n")
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_an_unparsable_output_file_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_bytes(b"\xff\xfe\x00[exited with code 0\xff]\n")
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_an_unreadable_output_file_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").mkdir()  # reading a directory fails
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_two_matching_output_files_hold(self, tmp_path: Path) -> None:
        """The slug is not recorded, so two candidates leave the task unidentified."""
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_text(_EXITED)
        _task_file(tmp_path / "root", slug="-other").write_text(_EXITED)
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    @pytest.mark.parametrize("field", ["session_id", "background_task_id"])
    def test_a_record_without_the_ids_holds(self, tmp_path: Path, field: str) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state, **{field: None})
        _task_file(tmp_path / "root").write_text(_EXITED)
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    @pytest.mark.parametrize(
        ("field", "value"),
        [("session_id", "../x"), ("background_task_id", "*"), ("background_task_id", 7)],
    )
    def test_an_id_that_is_not_a_plain_name_holds(
        self, tmp_path: Path, field: str, value: object
    ) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state, **{field: value})
        _task_file(tmp_path / "root").write_text(_EXITED)
        _task_file(tmp_path / "root", task="*").write_text(_EXITED)
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    @pytest.mark.parametrize(
        "command",
        [
            "make -C untracked/scratch/x &",
            "worker untracked/scratch/x & echo started",
            "nohup python w.py untracked/scratch/x",
            "setsid run untracked/scratch/x",
            "( run untracked/scratch/x ) & disown",
            "tmux new -d run untracked/scratch/x",
            "screen -dm run untracked/scratch/x",
            "daemonize run untracked/scratch/x",
            "systemd-run --user make -C untracked/scratch/x",
            "echo 'make -C untracked/scratch/x' | at now",
            "batch < untracked/scratch/x/job",
            "coproc make -C untracked/scratch/x",
            "docker run -d -v untracked/scratch/x:/w img",
            "podman run --rm -v untracked/scratch/x:/w img",
            "podman start box && ls untracked/scratch/x",
            "docker compose up -d --project-directory untracked/scratch/x",
            "/usr/bin/podman-compose up untracked/scratch/x",
        ],
    )
    def test_a_command_that_detaches_a_child_holds(self, tmp_path: Path, command: str) -> None:
        """The marker shows only the top shell ended; a detached child may still use it (.2 F1)."""
        state = tmp_path / "bg.jsonl"
        _record(state, command=command)
        _task_file(tmp_path / "root").write_text(_EXITED)
        assert _read(state, tmp_path / "root") == (command,)

    @pytest.mark.parametrize(
        "command",
        [
            "a 2>&1 | tee untracked/scratch/x/log",
            "a && b &> f",
            "bin/hooks-daemon scratch list untracked/scratch/x",
            "python -m daemon_tools.check untracked/scratch/x",
        ],
    )
    def test_a_redirection_or_and_list_is_not_a_detach(self, tmp_path: Path, command: str) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state, command=command)
        _task_file(tmp_path / "root").write_text(_EXITED)
        assert _read(state, tmp_path / "root") == ()

    def test_a_world_writable_root_holds(self, tmp_path: Path) -> None:
        """Another user could have planted the marker (.2 F2)."""
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_text(_EXITED)
        (tmp_path / "root").chmod(0o777)
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_a_group_writable_tasks_directory_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        output = _task_file(tmp_path / "root")
        output.write_text(_EXITED)
        output.parent.chmod(0o775)
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_a_symlinked_slug_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "elsewhere").write_text(_EXITED)
        (tmp_path / "root").mkdir()
        (tmp_path / "root" / "-workspace").symlink_to(tmp_path / "elsewhere" / "-workspace")
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_a_symlinked_output_file_holds(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        planted = tmp_path / "planted.output"
        planted.write_text(_EXITED)
        _task_file(tmp_path / "root").symlink_to(planted)
        assert _read(state, tmp_path / "root") == (_COMMAND,)

    def test_a_tail_starting_mid_character_still_reads_the_marker(self, tmp_path: Path) -> None:
        """The cut lands inside a multibyte character; the partial first line is dropped."""
        state = tmp_path / "bg.jsonl"
        _record(state)
        # 10024 bytes: the 4096-byte tail starts at offset 5928, inside a two-byte "é".
        text = "x" + "é" * 5000 + "\n\n[exited with code 0]\n"
        assert len(text.encode()) == 10024
        _task_file(tmp_path / "root").write_text(text)
        assert _read(state, tmp_path / "root") == ()

    def test_a_live_pid_holds_whatever_the_output_says(self, tmp_path: Path) -> None:
        state = tmp_path / "bg.jsonl"
        proc = tmp_path / "proc"
        (proc / "77").mkdir(parents=True)
        fields = ["S", *["0"] * 18, "5", "0"]
        (proc / "77" / "stat").write_text(f"77 (sleep x) {' '.join(fields)}\n")
        _record(state, pid=77, pid_start=5)
        _task_file(tmp_path / "root").write_text(_EXITED)
        assert _read(state, tmp_path / "root", proc_root=proc) == (_COMMAND,)
