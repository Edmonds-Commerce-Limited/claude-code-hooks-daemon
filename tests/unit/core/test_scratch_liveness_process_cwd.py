"""A process's relative path resolves against its own working directory (N855).

The coordinator's ``gh pr checks --watch > untracked/scratch/<session>/ci/x.txt``
runs in the MAIN checkout. A worktree holding a scratch directory of the same
session id must not be held by it: the relative path never reaches the worktree.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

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

    def test_an_unreadable_environ_does_not_hide_a_cwd_inside_the_entry(self) -> None:
        """A process whose text could not be read still holds by its working directory."""
        # As the real reader produces it: a pid with a readable cwd is not unreadable, and
        # its text (environ) is absent. Only the cwd check can hold the entry.
        no_text = ProcessCwdReading({7: ROOT / SESSION}, (), {}, {})
        held = entry_in_use(
            SESSION,
            root=ROOT,
            relative_root="untracked/scratch",
            reading=no_text,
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
        wrapped = claude_wrapped(f"cd {MAIN} && {WATCH}")
        text = f"{wrapped}{ENVIRON_SEPARATOR}PWD={MAIN}"
        held = entry_in_use(
            SESSION,
            root=ROOT,
            relative_root="untracked/scratch",
            reading=ProcessCwdReading({7: MAIN}, (), {}, {7: text}),
            background=NO_BACKGROUND,
        )
        assert held is False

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


SNAPSHOT = "/root/.claude/shell-snapshots/snapshot-bash-1764-ab12cd.sh"
# The command line Claude Code gives every Bash command it runs (N869, process 3433388).
CLAUDE_WRAPPER = (
    f"/bin/bash -c source {SNAPSHOT} 2>/dev/null || true && \\builtin shopt -u extglob "
    '2>/dev/null || true && { \'eval\' \'case ":${LD_LIBRARY_PATH:-/}:" in *":/x:"*) :;; '
    '*) LD_LIBRARY_PATH="/x${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}";; esac\' 2>/dev/null '
    "|| :; } && eval 'PATH=/x/bin:$PATH python scripts/qa/run_pyright_check.py --json "
    f"> {FILE_RELATIVE} 2>&1' < /dev/null && pwd -P >| /tmp/claude-801b-cwd"
)


USER_COMMAND = "PATH=/x/bin:$PATH python scripts/qa/run_pyright_check.py --json > " + (
    f"{FILE_RELATIVE} 2>&1"
)

# The current Claude Code prelude (live probe, N869): unalias blocks and a long
# LD_LIBRARY_PATH sanitiser whose own text holds `$`, `eval` and embedded quotes.
CURRENT_PRELUDE = (
    "{ \\builtin unalias -- 'which'; \\builtin unset -f -- 'which'; } >/dev/null 2>&1 || true && "
    "{ \\builtin unalias -- 'unsetenv'; \\builtin unset -f -- 'unsetenv'; } >/dev/null 2>&1 "
    "|| true && { 'eval' 'case \":${LD_LIBRARY_PATH:-/}:\" in *[:\\;][!/]*) "
    '__cc_lib_rest="${LD_LIBRARY_PATH}:"; while :; do case "$__cc_lib_rest" in '
    "'\"'\"''\"'\"') break;; esac; __cc_lib_size=${#__cc_lib_rest}; "
    "case \"$__cc_lib_entry\" in /*|'\"'\"'$ORIGIN'\"'\"') :;; *) __cc_lib_drop=1;; esac; "
    "done;; esac' 2>/dev/null || :; } && "
)
CLAUDE_WRAPPER_CURRENT = (
    f"/bin/bash -c source {SNAPSHOT} 2>/dev/null || true && {CURRENT_PRELUDE}"
    f"eval '{USER_COMMAND}' < /dev/null && pwd -P >| /tmp/claude-553a-cwd"
)


def claude_wrapped(user_command: str) -> str:
    """The Claude Code wrapper line with ``user_command`` as its eval literal."""
    quoted = user_command.replace("'", "'\\''")
    wrapper = CLAUDE_WRAPPER.replace(f"eval '{USER_COMMAND}'", f"eval '{quoted}'")
    assert wrapper != CLAUDE_WRAPPER or user_command == USER_COMMAND
    return wrapper


def claude_wrapped_current(user_command: str) -> str:
    """The current-release wrapper line with ``user_command`` as its eval literal."""
    quoted = user_command.replace("'", "'\\''")
    wrapper = CLAUDE_WRAPPER_CURRENT.replace(f"eval '{USER_COMMAND}'", f"eval '{quoted}'")
    assert wrapper != CLAUDE_WRAPPER_CURRENT or user_command == USER_COMMAND
    return wrapper


class TestDenyByDefault:
    """Only a line whose every command is visible text is judged; anything else holds."""

    PRE = f"PRE={CHDIR} {WORKTREE}"
    ENVIRON = f"PWD={OTHER_WORKTREE}"

    RUN_TIME_COMMAND_CASES: ClassVar[list[tuple[str, str]]] = [
        ('MSG="a b" $PRE && cat {f}', PRE),
        ("X='a b' $PRE && cat {f}", PRE),
        ("T=$(date +%s) $PRE && cat {f}", PRE),
        ('case "$M" in a) $PRE ;; esac; cat {f}', PRE),
        ("2>/dev/null $PRE; cat {f}", PRE),
        ("time -p $PRE; cat {f}", PRE),
        ("command -p $PRE; cat {f}", PRE),
        ('\\source "$RC" && cat {f}', "RC=rcfile"),
        ('\\. "$RC" && cat {f}', "RC=rcfile"),
        ("'eval' \"$PRE\"; cat {f}", PRE),
        ('"source" rc; cat {f}', ""),
        ("cat `echo {f}`", ""),
    ]

    @pytest.mark.parametrize("user, extra", RUN_TIME_COMMAND_CASES)
    def test_inside_the_wrapper_literal_is_held(self, user: str, extra: str) -> None:
        wrapper = claude_wrapped(user.format(f=FILE_RELATIVE))
        assert process_entry(wrapper, OTHER_WORKTREE, f"{self.ENVIRON} {extra}") is True

    @pytest.mark.parametrize("user, extra", RUN_TIME_COMMAND_CASES)
    def test_bare_is_held(self, user: str, extra: str) -> None:
        command = "bash -c " + user.format(f=FILE_RELATIVE)
        assert process_entry(command, OTHER_WORKTREE, f"{self.ENVIRON} {extra}") is True

    def test_an_exported_function_in_the_environment_is_held(self) -> None:
        function = f"BASH_FUNC_setup%%=() {{  {CHDIR} {WORKTREE}\n}}"
        command = claude_wrapped(f"setup && cat {FILE_RELATIVE}")
        assert process_entry(command, OTHER_WORKTREE, f"{self.ENVIRON} {function}") is True

    def test_an_exported_function_holds_when_the_needle_is_in_the_command_line(self) -> None:
        function = f"BASH_FUNC_setup%%=() {{  {CHDIR} {WORKTREE}\n}}"
        command = f"bash -c setup && cat {FILE_RELATIVE}"
        assert process_entry(command, OTHER_WORKTREE, f"{self.ENVIRON} {function}") is True

    @pytest.mark.parametrize(
        "prefix",
        [
            ";",
            "\n",
            "&&",
            "||",
            "|",
            "{",
            "(",
            "a)",
            "then",
            "else",
            "if",
            "!",
            "time -p",
            "command -p",
            "exec",
            'X="a b"',
            "2>/dev/null",
            "-c --",
        ],
    )
    def test_every_generated_statement_start_is_held(self, prefix: str) -> None:
        user = f"{prefix} $PRE; cat {FILE_RELATIVE}"
        environ = f"{self.ENVIRON} {self.PRE}"
        assert process_entry("bash -c " + user, OTHER_WORKTREE, environ) is True
        assert process_entry(claude_wrapped(user), OTHER_WORKTREE, environ) is True

    def test_a_user_command_with_visible_text_only_is_released(self) -> None:
        environ = f"{self.ENVIRON} {NOISY_ENVIRON} OLDPWD=/main"
        assert process_entry(CLAUDE_WRAPPER, OTHER_WORKTREE, environ) is False

    def test_an_embedded_quote_in_the_literal_is_decoded_and_judged(self) -> None:
        wrapper = claude_wrapped(f"echo 'it'; cat {FILE_RELATIVE}")
        assert process_entry(wrapper, OTHER_WORKTREE, self.ENVIRON) is False

    def test_the_current_wrapper_with_a_visible_command_is_released(self) -> None:
        environ = f"{self.ENVIRON} {NOISY_ENVIRON} OLDPWD=/main"
        assert process_entry(CLAUDE_WRAPPER_CURRENT, OTHER_WORKTREE, environ) is False

    @pytest.mark.parametrize("user, extra", RUN_TIME_COMMAND_CASES)
    def test_inside_the_current_wrapper_literal_is_held(self, user: str, extra: str) -> None:
        wrapper = claude_wrapped_current(user.format(f=FILE_RELATIVE))
        assert process_entry(wrapper, OTHER_WORKTREE, f"{self.ENVIRON} {extra}") is True

    @pytest.mark.parametrize(
        "user",
        [
            "X=1;$PRE && cat {f}",
            "X=1&&$PRE&&cat {f}",
            "A=b|$PRE; cat {f}",
        ],
    )
    def test_a_statement_after_an_assignment_is_not_taken_into_it(self, user: str) -> None:
        wrapper = claude_wrapped(user.format(f=FILE_RELATIVE))
        assert process_entry(wrapper, OTHER_WORKTREE, f"{self.ENVIRON} {self.PRE}") is True

    @pytest.mark.parametrize("name", ["BASH_ENV", "ENV"])
    def test_a_startup_file_variable_in_the_environment_is_held(self, name: str) -> None:
        environ = f"{self.ENVIRON} {name}=/tmp/rc.sh"
        assert process_entry(CLAUDE_WRAPPER, OTHER_WORKTREE, environ) is True

    def test_an_empty_startup_file_variable_is_not_held(self) -> None:
        assert process_entry(CLAUDE_WRAPPER, OTHER_WORKTREE, f"{self.ENVIRON} BASH_ENV=") is False

    @pytest.mark.parametrize(
        "variant",
        [
            lambda w: w.replace("'\\''", "'\"'\"'"),
            lambda w: w.replace(" < /dev/null", ""),
        ],
        ids=["double-quote-encoding", "no-dev-null"],
    )
    def test_the_other_live_wrapper_shapes_are_released_with_a_plain_command(
        self, variant: Callable[[str], str]
    ) -> None:
        wrapper = variant(claude_wrapped(f"echo 'it'; cat {FILE_RELATIVE}"))
        assert wrapper != claude_wrapped(f"echo 'it'; cat {FILE_RELATIVE}")
        assert process_entry(wrapper, OTHER_WORKTREE, self.ENVIRON) is False

    @pytest.mark.parametrize(
        "variant",
        [
            lambda w: w.replace("'\\''", "'\"'\"'"),
            lambda w: w.replace(" < /dev/null", ""),
        ],
        ids=["double-quote-encoding", "no-dev-null"],
    )
    def test_the_other_live_wrapper_shapes_are_held_with_code_inside(
        self, variant: Callable[[str], str]
    ) -> None:
        wrapper = variant(claude_wrapped(f"echo 'it'; $PRE && cat {FILE_RELATIVE}"))
        assert process_entry(wrapper, OTHER_WORKTREE, f"{self.ENVIRON} {self.PRE}") is True

    @pytest.mark.parametrize("make", [claude_wrapped, claude_wrapped_current])
    def test_a_directory_change_in_the_prelude_is_held(self, make: Callable[[str], str]) -> None:
        wrapper = make(USER_COMMAND).replace(
            "2>/dev/null || true && ", f"2>/dev/null || true && {CHDIR} /x && ", 1
        )
        assert wrapper != make(USER_COMMAND)
        assert process_entry(wrapper, OTHER_WORKTREE, self.ENVIRON) is True

    def test_a_line_ending_in_the_eval_literal_without_the_snapshot_start_is_judged_whole(
        self,
    ) -> None:
        tail = f"eval '{USER_COMMAND}' < /dev/null && pwd -P >| /tmp/claude-1-cwd"
        line = f"/bin/bash -c true && {tail}"
        assert process_entry(line, OTHER_WORKTREE, self.ENVIRON) is True


class TestACommandLineThatRunsUnseenCodeHolds:
    """Code the text cannot show (eval, source, a run-time command name) may move the base."""

    PRE = f"PRE={CHDIR} {WORKTREE}"
    ENVIRON = f"PWD={OTHER_WORKTREE}"

    @pytest.mark.parametrize(
        "command, extra",
        [
            (f'bash -c eval "$PRE"; cat {FILE_RELATIVE}', PRE),
            (f"bash -c $PRE; cat {FILE_RELATIVE}", PRE),
            (f'bash -c source "$RC"; cat {FILE_RELATIVE}', "RC=rcfile"),
            (f'bash -c . "$RC"; cat {FILE_RELATIVE}', "RC=rcfile"),
            (f"bash -c `cat g`; cat {FILE_RELATIVE}", ""),
            (f"bash -c eval '{CHDIR} /x && cat {FILE_RELATIVE}'", ""),
            (f"bash -c $EDITOR {FILE_RELATIVE}", ""),
            (f"bash -c true && $(pick) {FILE_RELATIVE}", ""),
        ],
    )
    def test_is_held(self, command: str, extra: str) -> None:
        environ = f"{self.ENVIRON} {extra}".strip()
        assert process_entry(command, OTHER_WORKTREE, environ) is True

    STATEMENT_START_CASES: ClassVar[list[tuple[str, str]]] = [
        ("$PRE && cat {f}", PRE),
        ('source "$RC" && cat {f}', "RC=rcfile"),
        ('. "$RC" && cat {f}', "RC=rcfile"),
        ("`cat g` && cat {f}", ""),
        ("true\n$PRE\ncat {f}", PRE),
        ("true\nsource rc\ncat {f}", ""),
        ("if false; then :; else $PRE; fi; cat {f}", PRE),
        ("if $PRE; then cat {f}; fi", PRE),
        ("while $PRE; do cat {f}; done", PRE),
        ("until $PRE; do cat {f}; done", PRE),
        ("true; elif $PRE; then cat {f}", PRE),
        ("! $PRE; cat {f}", PRE),
        ("! time $PRE; cat {f}", PRE),
        ("command $PRE; cat {f}", PRE),
        ("builtin $PRE; cat {f}", PRE),
        ("time $PRE; cat {f}", PRE),
        ("exec $PRE; cat {f}", PRE),
        ('exec source "$RC"; cat {f}', "RC=rcfile"),
    ]

    @pytest.mark.parametrize("user, extra", STATEMENT_START_CASES)
    def test_a_statement_start_inside_the_claude_code_eval_literal_is_held(
        self, user: str, extra: str
    ) -> None:
        wrapper = claude_wrapped(user.format(f=FILE_RELATIVE))
        environ = f"{self.ENVIRON} {extra}".strip()
        assert process_entry(wrapper, OTHER_WORKTREE, environ) is True

    @pytest.mark.parametrize("user, extra", STATEMENT_START_CASES)
    def test_a_statement_start_in_a_bare_dash_c_script_is_held(self, user: str, extra: str) -> None:
        environ = f"{self.ENVIRON} {extra}".strip()
        command = "bash -c " + user.format(f=FILE_RELATIVE)
        assert process_entry(command, OTHER_WORKTREE, environ) is True

    def test_a_dash_c_double_dash_script_is_held(self) -> None:
        command = f'bash -c -- "$PRE"; cat {FILE_RELATIVE}'
        assert process_entry(command, OTHER_WORKTREE, f"{self.ENVIRON} {self.PRE}") is True

    def test_a_snapshot_is_the_only_source_that_is_seen_through(self) -> None:
        other = CLAUDE_WRAPPER.replace(SNAPSHOT, "/tmp/rc.sh")
        assert process_entry(other, OTHER_WORKTREE, self.ENVIRON) is True
