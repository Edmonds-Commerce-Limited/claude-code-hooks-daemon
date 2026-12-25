"""A file-test operand is a metadata check, never a protected-path read (GitHub #464).

A script bootstrap changes into the directory of ``BASH_SOURCE[0]`` and walks up
with ``cd ..`` until ``[ -f conf/marker.cfg ]`` holds. The walk puts the command
in more directories than the guard resolves a relative word from, so the marker
path was denied as a word that may pass through a link. ``-f`` and its siblings
read the metadata of the file, never its content, so the operand is no read;
every other word of the command is judged as before.

Every fixture is synthetic: a throwaway project holding an untracked dummy
file named like a protected one, and a link to it.
"""

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project
from tests.load_scaling import scaled_seconds
from tests.not_judged import warning_for
from tests.scaling import SIZE_FACTOR, SUPERLINEAR_RATIO, scaling_ratio

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import (
    link_index,
    path_exclusion,
    protected_file_index,
    shell_expansion,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_PROTECTED = "id_" + "rsa"
_DUMMY = b"DUMMY\n"
_BOOTSTRAP = 'cd "$(dirname "${BASH_SOURCE[0]}")"; until [ -f conf/marker.cfg ]; do cd ..; done'
_SCRIPT = (
    "#!/usr/bin/env bash\n"
    'cd "$(dirname "${BASH_SOURCE[0]}")"\n'
    "until [ -f conf/marker.cfg ]; do\n"
    "    cd ..\n"
    "done\n"
)


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    deep = root / "a" / "b" / "c" / "d" / "e"
    deep.mkdir(parents=True)
    (root / "conf").mkdir()
    (root / "conf" / "marker.cfg").write_bytes(_DUMMY)
    (root / _PROTECTED).write_bytes(_DUMMY)
    (root / "secretlink").symlink_to(_PROTECTED)
    (root / "a" / "b" / "c" / "d" / "lnk").symlink_to(
        os.path.relpath(root / _PROTECTED, deep.parent)
    )
    monkeypatch.setattr(sfm, "LINK_DIRECTORY_CAP", 2)
    # Crossing a deadline is a fail-closed deny, so an ALLOW here must not depend
    # on how fast the host is.
    lengthen_deadlines(monkeypatch)
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(root))
        link_index.wait_for_link_index(60.0)
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _decide(root: Path, tool_name: str, tool_input: dict[str, Any]) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": tool_name,
        "tool_input": tool_input,
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    result = handler.handle(hook_input)
    # Shown by pytest when an assertion on the decision fails.
    print(f"reason: {(result.reason or '')[-900:]}")
    return result.decision


#: What the warning for a call that was not judged in full says.
_NOT_JUDGED = "Not judged"


def _bash(root: Path, command: str) -> Decision:
    return _decide(root, "Bash", {"command": command})


def _bash_warning(root: Path, command: str) -> str:
    call = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(root)}
    return warning_for(SecretFileGuardHandler(), call)


def _write(root: Path, content: str) -> Decision:
    return _decide(root, "Write", {"file_path": str(root / "boot.sh"), "content": content})


class TestAFileTestOperandReadsNoContent:
    """The reported bootstrap, and every file-test spelling of it, is allowed."""

    def test_the_reported_bootstrap_is_allowed(self, project: Path) -> None:
        assert _bash(project, _BOOTSTRAP) is Decision.ALLOW

    def test_the_reported_script_is_allowed_as_written_content(self, project: Path) -> None:
        assert _write(project, _SCRIPT) is Decision.ALLOW

    @pytest.mark.parametrize("operator", list("efdsrwxLhpSbcOGkugN"))
    def test_every_unary_file_test_operator_is_a_metadata_check(
        self, project: Path, operator: str
    ) -> None:
        command = f'cd "$(dirname "$0")"; until [ -{operator} conf/marker.cfg ]; do cd ..; done'
        assert _bash(project, command) is Decision.ALLOW

    @pytest.mark.parametrize(
        "template",
        [
            'cd "$(dirname "$0")"; until [[ -f conf/marker.cfg ]]; do cd ..; done',
            'cd "$(dirname "$0")"; until test -f conf/marker.cfg; do cd ..; done',
            'cd "$(dirname "$0")"; while [ ! -f conf/marker.cfg ]; do cd ..; done',
            'cd "$(dirname "$0")"; until [ -f "conf/marker.cfg" ]; do cd ..; done',
            'cd "$(dirname "$0")"; until [ -d a -a -f conf/marker.cfg ]; do cd ..; done',
            'cd "$(dirname "$0")"; until [ -f lnk ]; do cd ..; done',
        ],
    )
    def test_the_spellings_of_a_file_test_are_allowed(self, project: Path, template: str) -> None:
        assert _bash(project, template) is Decision.ALLOW

    def test_a_file_test_alone_names_no_read_without_any_move(self, project: Path) -> None:
        assert _bash(project, "[ -f lnk ] && echo yes") is Decision.ALLOW


class TestOnlyARealFileTestIsExempt:
    """Anything else in or around the walk is judged as before."""

    def test_a_real_read_after_the_walk_is_denied(self, project: Path) -> None:
        assert _bash(project, _BOOTSTRAP + "; cat secretlink") is Decision.DENY

    def test_a_real_read_in_the_loop_body_is_denied(self, project: Path) -> None:
        command = (
            'cd "$(dirname "$0")"; until [ -f conf/marker.cfg ]; do cat secretlink; cd ..; done'
        )
        assert _bash(project, command) is Decision.DENY

    def test_the_tested_word_read_elsewhere_is_still_a_read(self, project: Path) -> None:
        command = 'cd "$(dirname "$0")"; until [ -f lnk ]; do cd ..; done; cat lnk'
        assert _bash(project, command) is Decision.DENY

    def test_the_read_script_content_is_denied(self, project: Path) -> None:
        assert _write(project, _SCRIPT + "cat secretlink\n") is Decision.DENY

    @pytest.mark.parametrize(
        "test",
        [
            '[ "$x" = secretlink ]',
            "[ secretlink = secretlink ]",
            "[ -n secretlink ]",
            "[ -z secretlink ]",
            "[ -t secretlink ]",
            "[ -v secretlink ]",
            "[ secretlink -nt other ]",
            "echo -f secretlink",
            "ls -f secretlink",
        ],
    )
    def test_a_comparison_or_another_command_is_judged_as_before(
        self, project: Path, test: str
    ) -> None:
        command = f'cd "$(dirname "$0")"; until {test}; do cd ..; done'
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize(
        "test",
        [
            "[ -f $(cat secretlink) ]",
            '[ -f "$(cat secretlink)" ]',
            '[ -f "$(< secretlink)" ]',
            "[[ -f `cat secretlink` ]]",
            "[ -f secretlink -a -n $(cat secretlink) ]",
            "[ -f secretlink* ]",
            "[ -f secretlin? ]",
        ],
    )
    def test_a_read_inside_the_test_is_still_a_read(self, project: Path, test: str) -> None:
        command = f'cd "$(dirname "$0")"; until {test}; do cd ..; done'
        assert _bash(project, command) is Decision.DENY

    def test_an_unclosed_bracket_is_no_test(self, project: Path) -> None:
        command = 'cd "$(dirname "$0")"; until [ -f secretlink; do cd ..; done'
        assert _bash(project, command) is Decision.DENY

    def test_a_name_that_only_looks_like_a_test_is_no_test(self, project: Path) -> None:
        command = 'cd "$(dirname "$0")"; until mytest -f secretlink; do cd ..; done'
        assert _bash(project, command) is Decision.DENY


class TestADecodedReadOfAFileTestedNameIsStillARead:
    """A read spelled with quotes or escapes names the file-tested name, so it is denied."""

    _READS = (
        'cat secret""link',
        "cat secret\\link",
        "cat $'secret\\x6cink'",
        'cat secretlin"k"',
        "cat 'secret'link",
        f'cat {_PROTECTED[:3]}""{_PROTECTED[3:]}',
        f"cat {_PROTECTED[:3]}\\{_PROTECTED[3:]}",
    )

    @staticmethod
    def _tested(read: str) -> str:
        return _PROTECTED if _PROTECTED[:3] in read else "secretlink"

    @pytest.mark.parametrize("read", _READS)
    def test_as_a_bash_command(self, project: Path, read: str) -> None:
        assert _bash(project, f"[ -f {self._tested(read)} ] && {read}") is Decision.DENY

    @pytest.mark.parametrize("read", _READS)
    def test_as_written_content(self, project: Path, read: str) -> None:
        content = f"#!/bin/bash\nif [ -f {self._tested(read)} ]; then\n  {read}\nfi\n"
        assert _write(project, content) is Decision.DENY


_N = "secretlink"
#: A `[ -f N ]` line that is data (an array element, quoted text, a for list, a continued
#: argument), never a test in command position.
_DATA_POSITIONS = (
    f'a=(\n[ -f {_N} ]\n); cat "${{a[@]}}"',
    f'cat $(echo "\n[ -f {_N} ]\n")',
    f"for f in\n[ -f {_N} ]\n; do cat $f; done",
    f"grep -e x \\\n[ -f {_N} ] y",
    f'xargs cat <<< "x\n[ -f {_N} ]\n"',
    f"printf '%s' \"x\n[ -f {_N} ]\n\" | xargs cat",
)


class TestAFileTestInDataPositionIsNoMetadataCheck:
    """The operand is blanked only when its test sits in real command position."""

    @pytest.mark.parametrize("command", _DATA_POSITIONS)
    def test_as_a_bash_command(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("command", _DATA_POSITIONS)
    def test_as_written_content(self, project: Path, command: str) -> None:
        assert _write(project, "#!/bin/bash\n" + command + "\n") is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "[ -f lnk ] && echo ok",
            "test -f lnk -a -r lnk",
            "echo 'it' ; [ -f lnk ]",
            "# it's a note\n[ -f lnk ] && echo ok",
        ],
    )
    def test_a_real_test_stays_allowed(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.ALLOW


class TestAnExpandedReadOfAFileTestedNameIsStillARead:
    """Brace, ``$VAR/`` and line-continuation spellings of the tested name are reads."""

    _READS = (
        "cat $PWD/secretlink",
        "cat {secret,}link",
        "cat secret{l,}ink",
        "cat secret{,}link",
        "cat secret\\\nlink",
    )

    @pytest.mark.parametrize("read", _READS)
    def test_as_a_bash_command(self, project: Path, read: str) -> None:
        assert _bash(project, f"[ -f secretlink ] && {read}") is Decision.DENY

    @pytest.mark.parametrize("read", _READS)
    def test_as_written_content(self, project: Path, read: str) -> None:
        content = f"#!/bin/bash\nif [ -f secretlink ]; then\n  {read}\nfi\n"
        assert _write(project, content) is Decision.DENY


_Q = "'"
_TEST = f"[ -f {_N} ]"
#: Scripts where the scanner's quote state could diverge from bash's: each hides a read.
_QUOTE_DIVERGENCE = (
    f"# don{_Q}t\necho {_Q}x\n{_TEST}\n{_Q} | xargs cat",
    f"true\n# it{_Q}s fine\nprintf {_Q}%s\\n{_Q} {_Q}a\n{_TEST}\n{_Q} | xargs cat",
    f"echo $${_Q}\\{_Q}X{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f"echo \\${_Q}\\{_Q}X{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f'echo "a\nb"\n{_TEST} && cat {_N}',
    f"echo {_Q}a\nb{_Q}\n{_TEST} && cat {_N}",
    f"echo a\\ #x{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f"echo a\\;#x{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f"echo a\\(#x{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f"echo $(true)#x{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f"echo $((1))#x{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f"echo <(true)#x{_Q}\n{_TEST}\n{_Q} | xargs cat",
    f"echo `${_Q}`${_Q}`:\n{_TEST}\n{_Q} | xargs cat",
    # A line continuation outside quotes joins the next token: bash sees `${` and `(#`.
    f"grep -e zz $\\\n{{x:-\n{_TEST}\n}}",
    f'a=(\\\n#)\n{_TEST}\n)\ncat "${{a[@]}}"',
)


class TestAScannerThatDisagreesWithBashFailsClosed:
    """A comment apostrophe, ``$$'`` and a multi-line quote never earn the exemption."""

    @pytest.mark.parametrize("command", _QUOTE_DIVERGENCE)
    def test_as_a_bash_command(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("command", _QUOTE_DIVERGENCE)
    def test_as_written_content(self, project: Path, command: str) -> None:
        assert _write(project, "#!/bin/bash\n" + command + "\n") is Decision.DENY

    def test_a_test_before_the_first_multi_line_quote_stays_exempt(self, project: Path) -> None:
        assert _bash(project, "[ -f lnk ] && echo ok\necho 'a\nb'") is Decision.ALLOW

    def test_a_comment_apostrophe_before_a_real_test_stays_allowed(self, project: Path) -> None:
        assert _write(project, "#!/bin/bash\n# don't\n[ -f lnk ] && echo ok\n") is Decision.ALLOW


#: Scripts that may give ``[`` or ``test`` a new meaning: the "test" may be a read.
_REDEFINED_TEST = (
    f'[(){{ cat "$2"; }}; {_TEST}',
    f'[ () {{ cat "$2"; }}; {_TEST}',
    f'test(){{ cat "$2"; }}; test -f {_N}',
    f'function test {{ cat "$2"; }}; test -f {_N}',
    f"alias test=cat\ntest -f {_N}",
    f"enable -n test\ntest -f {_N}",
    f"en''able -n test; test -f {_N}",
    f"al\\ias test='cat --'\ntest -f {_N}",
    f"eval 'te''st(){{ cat \"$2\"; }}'; test -f {_N}",
    f"trap 'set -- $BASH_COMMAND; cat \"$3\"' DEBUG; {_TEST}",
    f"shopt -s expand_aliases; BASH_ALIASES[test]='cat --'\ntest -f {_N}",
)


class TestARedefinedTestCommandEarnsNoExemption:
    """A function, alias or ``enable`` that may rebind ``[``/``test`` refuses the exemption."""

    @pytest.mark.parametrize("command", _REDEFINED_TEST)
    def test_as_a_bash_command(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("command", _REDEFINED_TEST)
    def test_as_written_content(self, project: Path, command: str) -> None:
        assert _write(project, "#!/bin/bash\n" + command + "\n") is Decision.DENY


#: An operand that ASSIGNS a variable as it expands: the tested name is then read through it.
_ASSIGNING_OPERANDS = (
    f'[ -f "${{F:={_N}}}" ] && cat "$F"',
    f'[ -f "${{F={_N}}}" ] && cat "$F"',
    f'[ -f ${{F:={_N}}} ] && cat "$F"',
    f'test -e "${{F:={_N}}}" && cat "$F"',
)


#: The same binding with no file test around it.
_BINDING_WITHOUT_A_FILE_TEST = (
    f'echo "${{F:={_N}}}"; cat "$F"',
    f': "${{F={_N}}}"; cat "$F"',
)
#: A default or alternative word is the file the command reads.
_DEFAULT_WORD_READS = (
    f'cat "${{F:-{_N}}}"',
    f'cat "${{F-{_N}}}"',
    f'F=x; cat "${{F:+{_N}}}"',
)


class TestAnAssigningExpansionEarnsNoExemption:
    """``${F:=name}`` and ``${F=name}`` bind a variable; the operand is not a plain word."""

    @pytest.mark.parametrize("command", _ASSIGNING_OPERANDS)
    def test_as_a_bash_command(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("command", _ASSIGNING_OPERANDS)
    def test_as_written_content(self, project: Path, command: str) -> None:
        assert _write(project, "#!/bin/bash\n" + command + "\n") is Decision.DENY

    @pytest.mark.parametrize("command", _BINDING_WITHOUT_A_FILE_TEST)
    def test_a_binding_expansion_without_a_file_test_is_denied(
        self, project: Path, command: str
    ) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("command", _DEFAULT_WORD_READS)
    def test_a_default_word_read_is_denied(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("operand", ['"$HOME/lnk"', '"${HOME}/lnk"', "$HOME/lnk", "a=b/lnk"])
    def test_a_plain_variable_operand_stays_allowed(self, project: Path, operand: str) -> None:
        assert _bash(project, f"[ -f {operand} ] && echo ok") is Decision.ALLOW


#: Expansions whose name is a positional or special parameter, or an array element.
_POSITIONAL_AND_ARRAY_BINDINGS = (
    f'F="${{1:-{_N}}}"; cat "$F"',
    f'cat "${{1:-{_N}}}"',
    f'cat "${{@:-{_N}}}"',
    f'cat "${{*:-{_N}}}"',
    f': "${{1:={_N}}}"; cat "$1"',
    f'[ -f "${{1:={_N}}}" ] && cat "$1"',
    f'cat "${{A[0]:-{_N}}}"',
    f'echo "${{A[0]:={_N}}}"; cat "${{A[0]}}"',
)
#: A default word the shell joins from quoted pieces and a backslash.
_QUOTED_DEFAULT_WORDS = (
    "cat ${F:-'secret'link}",
    'cat ${F:-"secret"link}',
    "cat ${F:-secret''link}",
    "cat ${F:-secret\\link}",
    "cat ${F:-$'secret'link}",
)


class TestAnExpansionNameIsAnyParameter:
    """Positional, special and array-element names carry a word like any other."""

    @pytest.mark.parametrize("command", _POSITIONAL_AND_ARRAY_BINDINGS)
    def test_the_word_is_read(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("command", _QUOTED_DEFAULT_WORDS)
    def test_a_quote_joined_word_is_read(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            'echo "${F:-README.md}"',
            'echo "${HOME:-/tmp}/x"',
            'echo "${1:-README.md}" "${A[0]:-x}"',
            '[ -f "${CONF:-conf/marker.cfg}" ] && echo ok',
        ],
    )
    def test_a_harmless_word_stays_allowed(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.ALLOW


class TestTheScannersRunInLinearTime:
    """The guard judges every Bash command, so a hostile one must not stall it."""

    # Cost is measured as growth in this thread's CPU time between a run and one
    # SIZE_FACTOR times longer, which other processes on the host do not inflate: a
    # wall-clock bound failed on a loaded host while the scan stayed linear.

    def test_a_failing_file_test_operand_decides_quickly(self) -> None:
        def operand(repeats: int) -> str:
            return "$AAAAAA" * repeats + "*"

        assert sfm._FILE_TEST_OPERAND.fullmatch(operand(30)) is None
        small = 30
        ratio = scaling_ratio(
            lambda n: sfm._FILE_TEST_OPERAND.fullmatch(operand(n)),
            small,
            operand(SIZE_FACTOR * small),
        )
        assert ratio <= SUPERLINEAR_RATIO, f"cost grew {ratio:.1f}x for {SIZE_FACTOR}x the input"

    def test_a_long_run_of_unclosed_expansions_decides_quickly(self) -> None:
        _assert_the_tokeniser_reads_a_run_linearly("${a=")

    def test_a_long_run_of_unclosed_array_expansions_decides_quickly(self) -> None:
        _assert_the_tokeniser_reads_a_run_linearly("${a[")


def _assert_the_tokeniser_reads_a_run_linearly(opening: str) -> None:
    """The tokeniser's cost on ``opening`` repeated grows no faster than linearly."""
    large = 20000
    small = large // SIZE_FACTOR
    ratio = scaling_ratio(lambda n: sfm._tokenise_with_offsets(opening * n), small, opening * large)
    assert ratio <= SUPERLINEAR_RATIO, f"cost grew {ratio:.1f}x for {SIZE_FACTOR}x the input"


#: The protected name with one letter spelled as a brace group.
_BRACE_SPELLED_PROTECTED = _PROTECTED[:3] + "{" + _PROTECTED[3] + ",q}" + _PROTECTED[4:]

#: Many expansion heads sharing ONE later closing brace: each head must not rescan the text.
_SHARED_CLOSER_HEADS = 2000


class TestExpansionHeadsSharingOneCloserStayLinear:
    """Each ``${`` is paired with its own ``}``, so no closing brace serves many heads."""

    @pytest.mark.parametrize("quote", ["", "'"])
    def test_the_tokeniser_reads_shared_closer_heads_in_linear_time(self, quote: str) -> None:
        def command_at(heads: int) -> str:
            return "echo " + quote + "${a=x" * heads + "}" + quote

        command = command_at(_SHARED_CLOSER_HEADS)
        tokens = sfm._tokenise_with_offsets(command)
        # Linear in the input: the old scan produced about n*n/2 tokens here.
        assert len(tokens) < 4 * len(command)
        small = _SHARED_CLOSER_HEADS // SIZE_FACTOR
        ratio = scaling_ratio(lambda n: sfm._tokenise_with_offsets(command_at(n)), small, command)
        assert ratio <= SUPERLINEAR_RATIO, f"cost grew {ratio:.1f}x for {SIZE_FACTOR}x the input"

    @pytest.mark.parametrize(
        ("heads", "warning"),
        [(50, None), (500, _NOT_JUDGED)],
        ids=["within the span nesting bound", "past it"],
    )
    def test_the_guard_decides_a_shared_closer_command_quickly(
        self, project: Path, heads: int, warning: str | None
    ) -> None:
        """The quoted word is re-read as a command once its quotes are
        removed; past the span scanner's nesting bound that read is a doubt,
        which warns (issue 479, PR 482 review, GitHub #1075)."""
        command = "echo '" + "${a=x" * heads + "}'"
        started = time.perf_counter()
        if warning is None:
            assert _bash(project, command) is Decision.ALLOW
        else:
            assert warning in _bash_warning(project, command)
        assert time.perf_counter() - started < scaled_seconds(2.0)

    def test_deeply_nested_words_past_the_bound_warn(self, project: Path) -> None:
        depth = 1000
        command = "echo " + "${a:-" * depth + "x" + "}" * depth
        started = time.perf_counter()
        assert _NOT_JUDGED in _bash_warning(project, command)
        assert time.perf_counter() - started < scaled_seconds(2.0)

    # `$(` is left out: its nesting meets the older nested-command depth cap
    # (`_MAX_NESTED_SHELL_DEPTH`) long before this bound.
    @pytest.mark.parametrize("opening", ["${a=x", '"${a='])
    def test_a_deep_opening_run_warns_and_is_not_an_error(
        self, project: Path, opening: str
    ) -> None:
        """Issue 479: the brace-word scan overflowed Python's recursion limit
        at about 500 openings, and the guard's catch-all allowed with an
        advisory. Past the span scanner's depth bound the command is a doubt,
        and the warning says so."""
        started = time.perf_counter()
        with patch.object(guard_module.logger, "exception") as logged_an_error:
            assert _NOT_JUDGED in _bash_warning(project, opening * 600 + "; cat README.md")
        logged_an_error.assert_not_called()
        assert time.perf_counter() - started < scaled_seconds(2.0)

    @pytest.mark.parametrize("opening", ["${a=x", '"${a=', "$("])
    def test_a_protected_read_after_a_deep_opening_run_is_denied(
        self, project: Path, opening: str
    ) -> None:
        assert _bash(project, opening * 600 + "; cat " + _N) is Decision.DENY

    @pytest.mark.parametrize("depth", [65, 100])
    @pytest.mark.parametrize(
        "shape",
        [
            "echo {openings}{closers}; cat {braced}",
            "echo {openings}$(cat {braced}){closers}",
        ],
        ids=["read after the deep span", "read in a substitution inside it"],
    )
    def test_a_brace_spelled_read_beside_a_span_past_the_bound_is_denied(
        self, project: Path, shape: str, depth: int
    ) -> None:
        """PR 482 review: past the bound the scan gave up and only the literal
        re-check ran, which expands no brace, so a brace-spelled read passed."""
        command = shape.format(
            openings="${a=x" * depth, closers="}" * depth, braced=_BRACE_SPELLED_PROTECTED
        )
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("opening", ["${a=x", '"${a=', "$("])
    def test_a_shallow_opening_run_with_an_ordinary_read_stays_allowed(
        self, project: Path, opening: str
    ) -> None:
        assert _bash(project, opening * 3 + "; cat README.md") is Decision.ALLOW

    def test_the_bound_raises_an_incomplete_scan(self) -> None:
        depth = 1000
        command = "echo " + "${a:-" * depth + "x" + "}" * depth
        with pytest.raises(sfm.IncompleteScanError):
            sfm._tokenise_with_offsets(command)


#: A word holding a nested expansion: the word ends at ITS closing brace, not the inner one.
_NESTED_WORD_READS = (
    "cat ${KEY:-${HOME}/.ssh/" + _PROTECTED + "}",
    "cat ${F:-${G:-.}/" + _N + "}",
    "cat ${F:-${G}./" + _N + "}",
    'cat "${F:-${G:-.}/' + _N + '}"',
)
#: Indirection with a default word.
_INDIRECT_WORD_READS = (
    "cat ${!F:-" + _N + "}",
    "cat ${!F:-./" + _N + "}",
)


class TestANestedOrIndirectExpansionWordIsRead:
    """``${F:-${G:-.}/name}`` and ``${!F:-name}`` read ``name`` like any default word."""

    @pytest.mark.parametrize("command", _NESTED_WORD_READS + _INDIRECT_WORD_READS)
    def test_as_a_bash_command(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.DENY

    @pytest.mark.parametrize("command", _NESTED_WORD_READS + _INDIRECT_WORD_READS)
    def test_as_written_content(self, project: Path, command: str) -> None:
        assert _write(project, "#!/bin/bash\n" + command + "\n") is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            'echo "${F:-${HOME}/README.md}"',
            'echo "${F:-${G:-.}/README.md}"',
            'echo "${!F:-README.md}"',
            'echo "${HOME:-/tmp}/x"',
            'echo "${F:-a}b}"',
            _BOOTSTRAP,
        ],
    )
    def test_a_harmless_nested_word_stays_allowed(self, project: Path, command: str) -> None:
        assert _bash(project, command) is Decision.ALLOW

    def test_one_opening_pattern_is_shared_with_the_brace_reader(self) -> None:
        assert sfm._EXPANSION_HEAD is shell_expansion.DEFAULT_WORD_OPENER_RE
