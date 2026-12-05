"""A process's relative path resolves against its own working directory (N855).

The coordinator's ``gh pr checks --watch > untracked/scratch/<session>/ci/x.txt``
runs in the MAIN checkout. A worktree holding a scratch directory of the same
session id must not be held by it: the relative path never reaches the worktree.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive_facts import container_in_use, entry_in_use
from claude_code_hooks_daemon.core.scratch_liveness import (
    ENVIRON_SEPARATOR,
    BackgroundRecords,
    ProcessCwdReading,
    command_names_path,
)

SESSION = "s-20261125T122917Z-897a829a"
MAIN = Path("/main")
WORKTREE = Path("/main/untracked/worktrees/wt")
ROOT = WORKTREE / "untracked" / "scratch"
RELATIVE = f"untracked/scratch/{SESSION}"
NO_BACKGROUND = BackgroundRecords(())
WATCH = f"bash -c gh pr checks 410 --watch > untracked/scratch/{SESSION}/ci/watch.txt 2>&1"


SAME = "same as the cwd"


def reading(text: str, cwd: Path, pwd: str | None = SAME) -> ProcessCwdReading:
    """A process whose environment holds ``PWD`` (the cwd by default; None: no ``PWD`` at all)."""
    environ = "" if pwd is None else f"PWD={cwd if pwd == SAME else pwd} HOME=/root"
    return ProcessCwdReading({7: cwd}, (), {}, {7: f"{text}\n{environ}"})


def container(text: str, cwd: Path) -> bool:
    return container_in_use(
        SESSION,
        root=ROOT,
        relative_root="untracked/scratch",
        reading=reading(text, cwd),
        background=NO_BACKGROUND,
    )


def entry(text: str, cwd: Path, pwd: str | None = SAME) -> bool:
    return entry_in_use(
        SESSION,
        root=ROOT,
        relative_root="untracked/scratch",
        reading=reading(text, cwd, pwd),
        background=NO_BACKGROUND,
    )


class TestOnlyAProvenBaseReleases:
    def test_a_daemonised_server_that_left_the_worktree_is_held(self) -> None:
        # Started in the worktree (PWD), then chdir("/"): the cwd read now is not the base.
        assert entry(WATCH, Path("/"), pwd=str(WORKTREE)) is True

    def test_a_pwd_that_matches_the_cwd_releases(self) -> None:
        assert entry(WATCH, MAIN, pwd=str(MAIN)) is False

    def test_a_pwd_naming_the_cwd_through_a_symlink_releases(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        assert entry(WATCH, real, pwd=str(link)) is False

    def test_a_missing_pwd_is_held(self) -> None:
        assert entry(WATCH, MAIN, pwd=None) is True

    def test_a_relative_pwd_is_held(self) -> None:
        assert entry(WATCH, MAIN, pwd="main") is True

    def test_an_unreadable_environ_is_held(self) -> None:
        unreadable = ProcessCwdReading({7: MAIN}, (7,), {}, {})
        held = entry_in_use(
            SESSION,
            root=ROOT,
            relative_root="untracked/scratch",
            reading=unreadable,
            background=NO_BACKGROUND,
        )
        assert held is True

    def test_two_different_pwd_words_are_held(self) -> None:
        text = f"{WATCH}\nPWD={MAIN} PWD={WORKTREE}"
        assert command_names_path(text, RELATIVE, root=str(WORKTREE), cwd=MAIN) is True


class TestRelativePathResolvesAgainstProcessCwd:
    def test_a_process_in_the_main_checkout_does_not_hold_the_worktree_session(self) -> None:
        assert entry(WATCH, MAIN) is False
        assert container(f"ls {RELATIVE}", MAIN) is False

    def test_a_process_in_the_worktree_holds_it(self) -> None:
        assert entry(WATCH, WORKTREE) is True
        assert container(f"ls {RELATIVE}", WORKTREE) is True

    def test_a_wrapper_cd_to_its_own_directory_changes_nothing(self) -> None:
        wrapped = f"/bin/bash -c eval 'cd {MAIN} && {WATCH}' && pwd -P"
        assert entry(wrapped, MAIN) is False

    def test_a_cd_to_another_directory_holds(self) -> None:
        moved = f"bash -c cd {WORKTREE} && cat {RELATIVE}/x"
        assert entry(moved, MAIN) is True

    def test_the_path_named_before_the_cd_holds(self) -> None:
        early = f"bash -c cat {RELATIVE}/x; cd {MAIN}"
        assert entry(early, MAIN) is True

    def test_a_dotdot_holds(self) -> None:
        assert entry(f"bash -c cat ../{RELATIVE}/x", MAIN) is True

    def test_a_quoted_relative_path_holds(self) -> None:
        assert entry(f"bash -c cat '{RELATIVE}/x'", MAIN) is True

    def test_a_background_record_has_no_cwd_and_still_holds(self) -> None:
        held = entry_in_use(
            SESSION,
            root=ROOT,
            relative_root="untracked/scratch",
            reading=ProcessCwdReading({7: MAIN}, ()),
            background=BackgroundRecords((WATCH,)),
        )
        assert held is True

    @pytest.mark.parametrize("cwd", [None, MAIN])
    def test_command_names_path_without_a_cwd_keeps_the_old_answer(self, cwd: Path | None) -> None:
        named = command_names_path(f"{WATCH}\nPWD={cwd}", RELATIVE, root=str(WORKTREE), cwd=cwd)
        assert named is (cwd is None)

    def test_an_absolute_path_of_the_worktree_holds_whatever_the_cwd(self) -> None:
        text = f"bash -c cat {ROOT}/{SESSION}/x"
        assert entry(text, MAIN) is True


OTHER_WORKTREE = Path("/main/untracked/worktrees/other")
FILE_RELATIVE = "untracked/scratch/qa2.txt"
# An environment that merely mentions words which would move a command's base directory.
NOISY_ENVIRON = "HOME=/root LESS=.. MODE=cd OPTS=--directory CDPATH=.:.."


def process_entry(
    command: str, cwd: Path | None, environ: str, entry_root: Path = WORKTREE
) -> bool:
    """Whether a process with ``command`` and ``environ`` (split as read from /proc) holds a file."""
    text = f"{command}{ENVIRON_SEPARATOR}{environ}"
    cwds = {} if cwd is None else {7: cwd}
    return entry_in_use(
        "qa2.txt",
        root=entry_root / "untracked" / "scratch",
        relative_root="untracked/scratch",
        reading=ProcessCwdReading(cwds, (), {}, {7: text}),
        background=NO_BACKGROUND,
    )


class TestEnvironmentWordsDoNotUnsettleTheBase:
    """N869: a relative path in another checkout's process is not this checkout's entry."""

    def command(self) -> str:
        return f"bash -c gh pr checks 1 > {FILE_RELATIVE} 2>&1"

    def test_another_worktrees_process_does_not_hold_the_entry(self) -> None:
        environ = f"PWD={OTHER_WORKTREE} {NOISY_ENVIRON}"
        assert process_entry(self.command(), OTHER_WORKTREE, environ) is False

    def test_a_process_in_the_same_checkout_still_holds(self) -> None:
        environ = f"PWD={WORKTREE} {NOISY_ENVIRON}"
        assert process_entry(self.command(), WORKTREE, environ) is True

    def test_an_unknown_cwd_still_holds(self) -> None:
        environ = f"PWD={OTHER_WORKTREE} {NOISY_ENVIRON}"
        assert process_entry(self.command(), None, environ) is True

    def test_a_cd_in_the_command_line_still_holds(self) -> None:
        moved = f"bash -c cd {WORKTREE} && cat {FILE_RELATIVE}"
        environ = f"PWD={OTHER_WORKTREE}"
        assert process_entry(moved, OTHER_WORKTREE, environ) is True

    def test_a_dotdot_in_the_command_line_still_holds(self) -> None:
        climbing = f"bash -c cat ../{FILE_RELATIVE}"
        environ = f"PWD={OTHER_WORKTREE}"
        assert process_entry(climbing, OTHER_WORKTREE, environ) is True

    def test_a_pwd_that_differs_from_the_cwd_still_holds(self) -> None:
        environ = f"PWD={WORKTREE} {NOISY_ENVIRON}"
        assert process_entry(self.command(), OTHER_WORKTREE, environ) is True


CHDIR = "c" + "d"
UP = "." + "."


class TestAPathNamedOnlyInTheEnvironmentIsJudgedWhole:
    """The command line is a reference (``eval "$CMD"``): the environment holds the real command."""

    COMMAND = 'bash -c eval "$CMD"'

    def test_an_absolute_cd_in_the_environment_holds(self) -> None:
        environ = f"PWD={OTHER_WORKTREE} CMD=sleep 600; {CHDIR} {WORKTREE} && cat {FILE_RELATIVE}"
        assert process_entry(self.COMMAND, OTHER_WORKTREE, environ) is True

    def test_a_relative_cd_in_the_environment_holds(self) -> None:
        environ = f"PWD={OTHER_WORKTREE} CMD=sleep 600; {CHDIR} {UP}/wt && cat {FILE_RELATIVE}"
        assert process_entry(self.COMMAND, OTHER_WORKTREE, environ) is True

    def test_a_path_in_the_command_line_with_a_harmless_environment_is_released(self) -> None:
        environ = f"PWD={OTHER_WORKTREE} {NOISY_ENVIRON}"
        assert process_entry(f"bash -c cat {FILE_RELATIVE}", OTHER_WORKTREE, environ) is False
