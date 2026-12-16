"""GitHub #484: three read shapes the secret guard let through.

Deep `$(` nesting before a brace-spelled name, a name split across variables,
and an ANSI-C quoted name inside a command substitution. Each must be denied;
the twins over a clean file must stay allowed.
"""

import shlex
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project
from tests.load_scaling import scaled_cpu_seconds
from tests.scaling import SIZE_FACTOR, SUPERLINEAR_RATIO, scaling_ratio

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils.assigned_variables import MAX_WORD_SPELLINGS

# Assembled so this file never spells a protected name itself.
_SUFFIX = "sec" + "ret"
_PROTECTED = f"demo.{_SUFFIX}"
_BRACED = "demo." + _SUFFIX[:3] + "{r,X}" + _SUFFIX[4:]
_ANSI_C = "$'demo." + _SUFFIX[:5] + "\\x" + "74'"
_HEAD = "demo." + _SUFFIX[:3]
_TAIL = _SUFFIX[3:]

#: Idle-host budget for a judgement that must only not hang; cost is the growth ratio.
_HANG_GUARD_SECONDS = 30.0


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A project whose root holds a protected file and ``sub`` a plain one."""
    # Crossing a deadline is a fail-closed deny, so an ALLOW here must not depend
    # on how fast the host is.
    lengthen_deadlines(monkeypatch)
    root = tmp_path / "project"
    root.mkdir()
    (root / _PROTECTED).write_bytes(b"not-a-real-secret\n")
    (root / "sub").mkdir()
    (root / "sub" / "plain.txt").write_bytes(b"hello\n")
    protected_file_index.reset_index_cache()
    with patch.object(guard_module, "resolve_project_root", return_value=str(root)):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _verdict(root: Path, command: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _nested(depth: int, body: str) -> str:
    return "echo " + "$(" * depth + body + ")" * depth


class TestDeepSubstitutionBeforeABraceSpelledName:
    """Nesting depth never moves a brace-spelled read onto a path that misses it."""

    @pytest.mark.parametrize("depth", [1, 5, 20, 63, 70, 200])
    def test_denied_at_any_depth(self, project: Path, depth: int) -> None:
        assert _verdict(project, _nested(depth, f"cat {_BRACED}")) is Decision.DENY

    @pytest.mark.parametrize("depth", [1, 5, 20])
    def test_clean_twin_stays_allowed(self, project: Path, depth: int) -> None:
        assert _verdict(project, _nested(depth, "cat sub/pl{a,X}in.txt")) is Decision.ALLOW

    @pytest.mark.parametrize("levels", [5, 8])
    def test_nested_shell_programs_before_a_brace_spelled_name_are_denied(
        self, project: Path, levels: int
    ) -> None:
        command = f"cat {_BRACED}"
        for _ in range(levels):
            command = "bash -c " + shlex.quote(command)
        assert _verdict(project, command) is Decision.DENY


class TestNameSplitAcrossVariables:
    """Adjacent expansions of values assigned earlier are judged as the joined word."""

    @pytest.mark.parametrize(
        "command",
        [
            f"x={_HEAD}; y={_TAIL}; cat $x$y",
            f'x={_HEAD}; y={_TAIL}; cat "$x$y"',
            f"x={_HEAD}; y={_TAIL}; cat ${{x}}${{y}}",
            f"x=demo; y=.{_SUFFIX[:3]}; z={_TAIL}; cat $x$y$z",
            f"x={_HEAD}; cat ${{x}}{_TAIL}",
            f"x={_SUFFIX[:3]}; cat demo.${{x}}{_TAIL}",
            f"x={_HEAD} y={_TAIL}; cat $x$y",
            f"x={_HEAD}; y={_TAIL}; echo $(cat $x$y)",
        ],
    )
    def test_denied(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "x=sub/pla; y=in.txt; cat $x$y",
            "x=sub/pla; y=in.txt; cat ${x}${y}",
        ],
    )
    def test_clean_twin_stays_allowed(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            f"x=demo; x+=.{_SUFFIX[:3]}; x+={_TAIL}; cat $x",
            f"cat ${{x:-{_HEAD}}}{_TAIL}",
            f"x={_SUFFIX[:3]}; cat demo.${{x:={_SUFFIX[:3]}}}{_TAIL}",
            f"printf -v x {_HEAD}; cat ${{x}}{_TAIL}",
        ],
    )
    def test_appends_defaults_and_printf_v_are_denied(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.DENY

    def test_the_split_name_is_denied_past_the_word_cap(self, project: Path) -> None:
        noise = "; ".join(f"x=n{n}" for n in range(MAX_WORD_SPELLINGS + 4))
        command = f"{noise}; x={_HEAD}; y={_TAIL}; cat $x$y"
        assert _verdict(project, command) is Decision.DENY


class TestPaddingCannotHideASplitName:
    """The latest-value spelling of every word is judged before any budgeted one."""

    def test_a_four_way_split_with_a_padded_part_is_denied(self, project: Path) -> None:
        noise = "; ".join(f"c=n{n}" for n in range(20))
        command = (
            f"{noise}; a=demo; b=.{_SUFFIX[:2]}; c={_SUFFIX[2:4]}; d={_SUFFIX[4:]}; cat $a$b$c$d"
        )
        assert _verdict(project, command) is Decision.DENY

    def test_words_padded_past_the_spelling_budget_do_not_hide_the_split(
        self, project: Path
    ) -> None:
        values = "; ".join(f"p=v{n}" for n in range(MAX_WORD_SPELLINGS))
        padding = " ".join(["$p"] * 300)
        command = f"{values}; echo {padding}; x={_HEAD}; y={_TAIL}; cat $x$y"
        assert _verdict(project, command) is Decision.DENY


_PAD = (
    " ".join(f"p={n};" for n in range(MAX_WORD_SPELLINGS))
    + " echo "
    + " ".join(["$p"] * 300)
    + "; "
)


class TestDeadAssignmentsCannotDisplaceTheLiveValue:
    """A padded command whose later assignment bash never keeps is still denied."""

    @pytest.mark.parametrize(
        "command",
        [
            _PAD + f"x={_HEAD}; y={_TAIL}; cat $x$y",
            f"x={_HEAD}; y={_TAIL}; cat $x$y; x=zz",
            _PAD + f"x={_HEAD}; y={_TAIL}; x=zz true; cat $x$y",
            _PAD + f"x={_HEAD}; y={_TAIL}; (x=zz); cat $x$y",
            _PAD + f"x={_HEAD}; y={_TAIL}; false && x=zz; cat $x$y",
            _PAD + f"x={_HEAD}; y={_TAIL}; if false; then x=zz; fi; cat $x$y",
            _PAD + f"x={_HEAD}; y={_TAIL}; f() {{ x=zz; }}; cat $x$y",
            _PAD + f"for i in 1 2; do cat $x$y; x={_HEAD}; y={_TAIL}; done",
            f"x={_HEAD}; y={_TAIL}; unset x; x={_HEAD}; cat $x$y",
            f"x={_HEAD}; y={_TAIL}; x=zz true; cat $x$y",
            " ".join(f"a={n};" for n in range(20))
            + f" a=demo; b=.; c={_HEAD[5:]}; d={_TAIL}; cat $a$b$c$d",
        ],
    )
    def test_denied(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.DENY

    def test_clean_twin_stays_allowed(self, project: Path) -> None:
        command = _PAD + "x=sub/pla; y=in.txt; false && x=zz; cat $x$y"
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.perf_sweep
    def test_many_words_are_judged_fast(self, project: Path) -> None:
        def command_at(count: int) -> str:
            return (
                " ".join(f"v{n}=a{n};" for n in range(count))
                + " echo "
                + " ".join(f"$v{n}x" for n in range(count))
            )

        large = 2000
        _verdict(project, "echo warm")
        started = time.monotonic()
        verdict = _verdict(project, command_at(large))
        # A hang guard only: the cost claim is the growth ratio below.
        assert time.monotonic() - started < scaled_cpu_seconds(_HANG_GUARD_SECONDS)
        assert verdict is Decision.ALLOW
        small = large // SIZE_FACTOR
        ratio = scaling_ratio(lambda n: _verdict(project, command_at(n)), small, command_at(large))
        assert ratio <= SUPERLINEAR_RATIO, f"cost grew {ratio:.1f}x for {SIZE_FACTOR}x the words"


class TestOrdinaryReassignmentIsAllowed:
    """A cap on spellings bounds the work; it never denies a command on its own."""

    def test_a_counter_assigned_seventeen_times_is_allowed(self, project: Path) -> None:
        command = "; ".join(f"i={n}" for n in range(17)) + "; echo $i"
        assert _verdict(project, command) is Decision.ALLOW

    def test_five_names_assigned_twice_are_allowed(self, project: Path) -> None:
        names = ["a", "b", "c", "d", "e"]
        assignments = "; ".join(f"{name}=1; {name}=2" for name in names)
        command = assignments + "; echo " + "".join("$" + name for name in names)
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.perf_sweep
    def test_a_hundred_assignments_are_judged_fast(self, project: Path) -> None:
        def command_at(count: int) -> str:
            return "; ".join(f"i={n}" for n in range(count)) + "; echo $i"

        small = 100
        _verdict(project, "echo warm")
        started = time.monotonic()
        verdict = _verdict(project, command_at(small))
        # A hang guard only: the cost claim is the growth ratio below.
        assert time.monotonic() - started < scaled_cpu_seconds(_HANG_GUARD_SECONDS)
        assert verdict is Decision.ALLOW
        large_command = command_at(SIZE_FACTOR * small)
        assert _verdict(project, large_command) is Decision.ALLOW
        ratio = scaling_ratio(lambda n: _verdict(project, command_at(n)), small, large_command)
        assert ratio <= SUPERLINEAR_RATIO, f"cost grew {ratio:.1f}x for {SIZE_FACTOR}x the input"


class TestDeepNestingInAuthoredContent:
    """Non-shell content nesting past the span bound is allowed with a warning (issue 484, #516).

    The literal re-read that follows an unparseable span is not taken past the
    depth bound: a span nested that deep is never re-read with the guard unsure,
    so the write is allowed and the warning says it was not fully judged.
    """

    def test_python_content_past_the_span_bound_warns_and_is_allowed(self, project: Path) -> None:
        handler = SecretFileGuardHandler()
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(project / "tool.py"),
                "content": 'import subprocess\nX = "' + "${a=x" * 80 + '"\n',
            },
            "cwd": str(project),
        }
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision is Decision.ALLOW
        assert result.rule is None
        text = " ".join(result.context or [])
        assert "could NOT fully judge" in text
        assert "its spans nest past the scanner's bound" in text


class TestAnsiCNameInsideSubstitution:
    """ANSI-C quoting is decoded inside a substitution as it is outside one."""

    @pytest.mark.parametrize(
        "command",
        [
            f"cat {_ANSI_C}",
            f"echo $(cat {_ANSI_C})",
            f'echo "$(cat {_ANSI_C})"',
            f"echo `cat {_ANSI_C}`",
            f"echo $(echo $(cat {_ANSI_C}))",
            f"diff <(cat {_ANSI_C}) sub/plain.txt",
        ],
    )
    def test_denied(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.DENY

    def test_clean_twin_stays_allowed(self, project: Path) -> None:
        assert _verdict(project, "echo $(cat $'sub/plain.tx\\x74')") is Decision.ALLOW
