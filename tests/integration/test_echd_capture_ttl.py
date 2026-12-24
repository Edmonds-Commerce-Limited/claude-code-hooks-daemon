"""``echd-capture`` writes into scratch's ``ttl-60m`` folder, which the sweep owns (Plan 00665).

Its default was ``$CLAUDE_PROJECT_DIR/untracked/captures``, which no sweep owns, so the captures
only grew. A capture is read once, minutes after it is made: it goes in the main checkout's
``untracked/scratch/ttl-60m/`` as a stamped name, ``<unix>-command-output-...txt``, and is swept
an hour later like any other entry. ``ECHD_CAPTURE_DIR`` still overrides.
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.scratch_ttl import sweep_scratch

REPO_ROOT = Path(__file__).resolve().parents[2]
ECHD_CAPTURE = (
    REPO_ROOT / "src" / "claude_code_hooks_daemon" / "install" / "templates" / "echd-capture"
)
_STAMPED = re.compile(r"^\d{10}-command-output-.*\.txt$")


def _capture_in(project: Path, extra_env: dict[str, str] | None = None) -> tuple[Path, str]:
    script = f"set -o pipefail\n{{ printf 'L%s\\n' 1 2 3 ; }} | '{ECHD_CAPTURE}' 2\n"
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(project), **(extra_env or {})},
    )
    assert result.returncode == 0, result.stderr
    for token in result.stdout.replace("\n", " ").split():
        cleaned = token.strip("()")
        if cleaned.startswith("/") and "command-output" in cleaned:
            return Path(cleaned), result.stdout
    raise AssertionError(f"No capture path found in output:\n{result.stdout}")


def test_the_default_is_a_stamped_name_in_ttl_60m(tmp_path: Path) -> None:
    capture, _out = _capture_in(tmp_path)

    assert capture.parent == tmp_path / "untracked" / "scratch" / "ttl-60m"
    assert _STAMPED.match(capture.name), capture.name
    assert capture.read_text(encoding="utf-8") == "L1\nL2\nL3\n"


def test_nothing_is_written_to_the_old_unswept_folder(tmp_path: Path) -> None:
    _capture_in(tmp_path)

    assert not (tmp_path / "untracked" / "captures").exists()


def test_a_linked_worktree_captures_into_the_main_checkout(tmp_path: Path) -> None:
    """One scratch per repository: the main checkout's sweep is the one that runs."""
    main = tmp_path / "main"
    linked = tmp_path / "linked"
    (main / ".git" / "worktrees" / "linked").mkdir(parents=True)
    linked.mkdir()
    (linked / ".git").write_text(f"gitdir: {main}/.git/worktrees/linked\n", encoding="utf-8")

    capture, _out = _capture_in(linked)

    assert capture.parent == main / "untracked" / "scratch" / "ttl-60m"
    assert not (linked / "untracked").exists()


def test_a_capture_still_being_written_after_an_hour_outlives_a_sweep(tmp_path: Path) -> None:
    """The stamp of an open capture is when the command STARTED: a long gate must not lose it."""
    scratch = tmp_path / "untracked" / "scratch"
    with subprocess.Popen(
        [str(ECHD_CAPTURE), "2"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(tmp_path)},
    ) as helper:
        assert helper.stdin is not None and helper.stdout is not None
        helper.stdin.write("early\n")
        helper.stdin.flush()
        deadline = time.monotonic() + 20
        while not list(scratch.glob("ttl-*/*command-output-*")):
            assert time.monotonic() < deadline, "no capture file appeared"
            time.sleep(0.02)

        report = sweep_scratch(scratch, now=time.time() + 70 * 60)

        assert report.removed == ()
        helper.stdin.write("late\n")
        helper.stdin.close()
        shown = helper.stdout.read()
        assert helper.wait(timeout=Timeout.QA_TEST_TIMEOUT) == 0

    (capture,) = scratch.glob("ttl-60m/*")
    assert _STAMPED.match(capture.name), capture.name
    assert capture.read_text(encoding="utf-8") == "early\nlate\n"
    assert str(capture) in shown
    assert list(scratch.glob("ttl-24h/*")) == []


def test_a_main_checkout_that_cannot_take_the_capture_leaves_it_in_this_one(
    tmp_path: Path,
) -> None:
    main = tmp_path / "main"
    linked = tmp_path / "linked"
    (main / ".git" / "worktrees" / "linked").mkdir(parents=True)
    (main / "untracked").write_text("a file, not a folder\n", encoding="utf-8")
    linked.mkdir()
    (linked / ".git").write_text(f"gitdir: {main}/.git/worktrees/linked\n", encoding="utf-8")

    capture, _out = _capture_in(linked)

    assert capture.parent == linked / "untracked" / "scratch" / "ttl-60m"


def test_another_repository_at_the_main_path_is_not_written_to(tmp_path: Path) -> None:
    """On the other side of a shared checkout the same path can be a different project."""
    other = tmp_path / "main"
    linked = tmp_path / "linked"
    (other / ".git").mkdir(parents=True)
    linked.mkdir()
    (linked / ".git").write_text(f"gitdir: {other}/.git/worktrees/linked\n", encoding="utf-8")

    capture, _out = _capture_in(linked)

    assert capture.parent == linked / "untracked" / "scratch" / "ttl-60m"
    assert not (other / "untracked").exists()


def test_without_a_clock_the_name_carries_no_stamp(tmp_path: Path) -> None:
    """A stamp of 0 is already expired; an unstamped entry is aged by its last write."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "date").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (tools / "date").chmod(0o755)
    project = tmp_path / "project"
    project.mkdir()

    capture, _out = _capture_in(project, {"PATH": f"{tools}:/usr/bin:/bin"})

    assert capture.parent == project / "untracked" / "scratch" / "ttl-60m"
    assert capture.name.startswith("command-output-")


def test_a_worktree_whose_main_checkout_is_not_here_captures_locally(tmp_path: Path) -> None:
    """The other side of a shared checkout records a path that does not exist on this one."""
    (tmp_path / ".git").write_text("gitdir: /absent/.git/worktrees/x\n", encoding="utf-8")

    capture, _out = _capture_in(tmp_path)

    assert capture.parent == tmp_path / "untracked" / "scratch" / "ttl-60m"


def test_the_explicit_override_still_wins(tmp_path: Path) -> None:
    chosen = tmp_path / "chosen"

    capture, _out = _capture_in(tmp_path, {"ECHD_CAPTURE_DIR": str(chosen)})

    assert capture.parent == chosen
