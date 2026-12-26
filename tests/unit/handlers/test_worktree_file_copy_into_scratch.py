"""worktree_file_copy: a relative target in a scratch folder is judged by where it lies.

`cd <scratch clone> && cp <worktree>/src/a.py src/` writes into the clone, exactly as the
same copy does with its target written out in full.
"""

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use import worktree_file_copy
from claude_code_hooks_daemon.handlers.pre_tool_use.worktree_file_copy import (
    WorktreeFileCopyHandler,
)

_CLONE = "untracked/scratch/ttl-60m/1-x/repo"


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A main checkout with a worktree and a scratch copy of the repository."""
    # The checkout lies in the temp folder here, which the handler takes for no checkout.
    monkeypatch.setattr(worktree_file_copy, "_SCRATCH_ROOT", "/nowhere")
    monkeypatch.setattr(worktree_file_copy, "resolve_project_root", lambda: str(tmp_path))
    for folder in ("src", "docs", "untracked/worktrees/w1/src", f"{_CLONE}/src"):
        (tmp_path / folder).mkdir(parents=True)
    return tmp_path


def _denied(command: str, main: Path, cwd: str = "") -> bool:
    text = command.replace("MAIN", str(main)).replace("CLONE", _CLONE)
    event: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": text},
        "cwd": str(main / cwd),
    }
    return WorktreeFileCopyHandler().matches(event)


@pytest.mark.parametrize(
    "command",
    [
        "cd MAIN/CLONE && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "cd MAIN/CLONE; cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "cd CLONE && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "cd MAIN/CLONE && cp -r MAIN/untracked/worktrees/w1/src .",
        "cd MAIN/CLONE && rsync -a MAIN/untracked/worktrees/w1/src/ src/",
        "cd MAIN/CLONE && cp MAIN/untracked/worktrees/w1/src/a.py src/ && ls src | wc -l",
        "cd MAIN/CLONE && cd src && cp MAIN/untracked/worktrees/w1/src/a.py .",
        "cd MAIN/CLONE && git status && cp MAIN/untracked/worktrees/w1/src/a.py src/ && cd -",
        "cd MAIN/CLONE && find MAIN/untracked/worktrees/w1 \\( -name a.py \\) | xargs cp -t src/",
        "cd MAIN/CLONE && cp MAIN/untracked/worktrees/w1/src/a.py src/ && cmake -S . -B build",
        "cd MAIN/CLONE && cp MAIN/untracked/worktrees/w1/src/a.py src/ && timeout 60 ctest -V",
        "cd MAIN/CLONE && timeout -k 5 60 rsync -a MAIN/untracked/worktrees/w1/src/ src/",
        "cd MAIN/CLONE && find MAIN/untracked/worktrees/w1/src -exec cp {} src/ \\;",
        "cd MAIN/CLONE && find MAIN/untracked/worktrees/w1/src -name '*.py' | xargs cp -t src/",
    ],
)
def test_a_copy_into_a_scratch_clone_is_allowed(command: str, main: Path) -> None:
    assert not _denied(command, main)


@pytest.mark.parametrize("target", ["src/", ".", "./src/a.py"])
def test_a_session_standing_in_the_scratch_clone_is_judged_alike(target: str, main: Path) -> None:
    assert not _denied(f"cp -r MAIN/untracked/worktrees/w1/src {target}", main, cwd=_CLONE)


@pytest.mark.parametrize(
    "command",
    [
        "cd MAIN && cp untracked/worktrees/w1/src/a.py src/",
        "cd MAIN && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "cd MAIN/src && cp MAIN/untracked/worktrees/w1/src/a.py .",
        "cd MAIN/docs && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        # Out of the scratch folder again.
        "cd MAIN/untracked/scratch && cp MAIN/untracked/worktrees/w1/src/a.py ../../src/",
        "cd MAIN/untracked && cp MAIN/untracked/worktrees/w1/src/a.py ../src/",
        "cd MAIN/untracked/scratch && cp -r MAIN/untracked/worktrees/w1/src ../..",
        "cd MAIN/CLONE && cd MAIN && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "cd MAIN/CLONE && cd ../../../../.. && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "cd MAIN/CLONE && cd - && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "pushd MAIN/CLONE && ls && popd && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        # A move that is not certain to have happened, or that ends before the copy.
        "cd MAIN/untracked/absent; cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "(cd MAIN/CLONE && ls); cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "(ls && cd MAIN/CLONE); cp MAIN/untracked/worktrees/w1/src/a.py src/",
        "false && cd MAIN/CLONE; cp MAIN/untracked/worktrees/w1/src/a.py src/",
        'cd "$SOMEWHERE" && cp MAIN/untracked/worktrees/w1/src/a.py src/',
        "cd && cp MAIN/untracked/worktrees/w1/src/a.py src/",
        # The clone is the main checkout of its own worktrees.
        "cd MAIN/CLONE && cp untracked/worktrees/w2/src/a.py src/",
        "cd MAIN/CLONE && cp MAIN/CLONE/untracked/worktrees/w2/src/a.py src/",
        # The full target is the main checkout, wherever the shell stands.
        "cd MAIN/CLONE && cp MAIN/untracked/worktrees/w1/src/a.py MAIN/src/",
    ],
)
def test_a_copy_into_the_main_checkout_is_still_refused(command: str, main: Path) -> None:
    assert _denied(command, main)


@pytest.mark.parametrize(
    "command",
    [
        "(cd MAIN && COPY)",
        "(cd MAIN; COPY)",
        "(cd ../../../../.. && COPY)",
        "ls; (cd MAIN && COPY)",
        "env -C MAIN COPY",
        "/usr/bin/env --chdir=MAIN COPY",
        "sudo -D MAIN COPY",
        "cmake -E chdir MAIN make && COPY",
        "timeout 5 cmake -E chdir MAIN make; COPY",
        "timeout 5 env -C MAIN COPY",
        "timeout 5 go.sh && COPY",
        "builtin cd MAIN && COPY",
        "command cd MAIN && COPY",
        "eval 'cd MAIN' && COPY",
        "'cd' MAIN && COPY",
        "c\\d MAIN && COPY",
        "f() { cd MAIN; }; f; COPY",
        "function f { cd MAIN; }; f; COPY",
        "f; COPY",
        "for i in 1 2; do COPY; cd ../../../../..; done",
        "while true; do COPY; cd MAIN; done",
        "source go.sh && COPY",
        ". ./go.sh && COPY",
        "$GO && COPY",
        "bash -c 'cd MAIN && COPY'",
        "find MAIN -maxdepth 0 -execdir COPY \\;",
        "echo a | xargs env -C MAIN COPY",
        "{ cd MAIN; }; COPY",
        "if cd MAIN; then COPY; fi",
        "false || cd MAIN; COPY",
    ],
)
def test_a_move_this_guard_does_not_follow_ends_the_reading_from_scratch(
    command: str, main: Path
) -> None:
    text = command.replace("COPY", "cp MAIN/untracked/worktrees/w1/src/a.py src/")
    assert _denied(f"cd MAIN/CLONE && {text}", main)
    assert _denied(f"cd MAIN/CLONE; {text}", main)
    assert _denied(text, main, cwd=_CLONE)


@pytest.mark.parametrize(
    "command",
    [
        "cp src/a.py ../../../src/",
        "cp -r src ../../..",
        "cp MAIN/untracked/worktrees/w1/src/a.py ../../../src/a.py",
    ],
)
def test_a_target_that_climbs_out_of_the_worktree_is_refused(command: str, main: Path) -> None:
    assert _denied(command, main, cwd="untracked/worktrees/w1")
    assert _denied(f"cd MAIN/untracked/worktrees/w1 && {command}", main)
    assert _denied(f"cd untracked/worktrees/w1 && {command}", main)


@pytest.mark.parametrize(
    "command",
    [
        "cp src/a.py ../../scratch/",
        "cp src/a.py ../w1/src/b.py",
        "cd src && cp a.py ../src/b.py",
        "cd src && cp a.py ../../../../docs/",
    ],
)
def test_other_climbing_targets_in_a_worktree_are_allowed(command: str, main: Path) -> None:
    assert not _denied(command, main, cwd="untracked/worktrees/w1")


def test_a_checkout_that_itself_lies_in_a_folder_named_untracked_is_guarded(
    tmp_path: Path,
) -> None:
    main = tmp_path / "untracked" / "project"
    (main / "untracked/worktrees/w1/src").mkdir(parents=True)
    (main / "docs").mkdir()
    copy = "cp MAIN/untracked/worktrees/w1/src/a.py src/"
    assert _denied(f"cd MAIN && {copy}", main)
    assert _denied(f"cd MAIN/docs && {copy}", main)
