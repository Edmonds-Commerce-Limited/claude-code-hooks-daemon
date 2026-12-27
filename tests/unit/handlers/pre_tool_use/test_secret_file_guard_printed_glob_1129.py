"""A quoted glob that echo prints is judged where another command gets the text (GitHub #1129)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_harmless_value_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils.secret_file_matching import _ShellRuns
from claude_code_hooks_daemon.utils.shell_segmentation import split_unquoted_spans

_LOOP = "while read x; do cat $x; done"

READ_AGAIN = {
    "piped": f"echo '*.sec*' | {_LOOP}",
    "group": f"{{ echo '*.sec*'; }} | {_LOOP}",
    "group-printf": f"{{ printf '%s' '*.sec*'; }} | {_LOOP}",
    "subshell": f"( echo '*.sec*' ) | {_LOOP}",
    "loop": f"for a in b; do echo '*.sec*'; done | {_LOOP}",
    "branch": f"if true; then echo '*.sec*'; fi | {_LOOP}",
    "last-argument": "echo '*.sec*'; cat $_",
    "last-argument-braces": "echo '*.sec*'; cat ${_}",
    "last-argument-of-grep": "grep '*.sec*'; cat $_",
    "process-substitution": "cat $(grep . <(echo '*.sec*'))",
    "function": "f() {\n  echo '*.sec*'\n}\ncat $(f)",
    "function-piped": f"f() {{\n  echo '*.sec*'\n}}\nf | {_LOOP}",
    "second-shell-piped": f"bash -c 'echo \"*.sec*\"' | {_LOOP}",
    "second-shell-in-a-group": f"{{ bash -c 'echo \"*.sec*\"'; }} | {_LOOP}",
    "second-shell-in-a-substitution": "cat $(bash -c 'echo \"*.sec*\"')",
}

# Without the `:;` the text is refused for its place alone, whatever the function's use.
_F = "f() { :; echo '*.sec*'; }; "
READ_AGAIN |= {
    "function-in-quotes": _F + f'"f" | {_LOOP}',
    "function-with-a-backslash": _F + f"\\f | {_LOOP}",
    "function-in-a-variable": _F + "F=f; cat $($F)",
    "function-in-an-eval": _F + f"eval 'f' | {_LOOP}",
    "function-exported": _F + f"export -f f; bash -c 'f' | {_LOOP}",
    "function-with-a-comment": "f() { # ; }\n:; echo '*.sec*'\n}; cat $(f)",
    "function-with-a-default": "f() { : ${y:-a;}; echo '*.sec*'; }; cat $(f)",
    "function-with-a-here-document": "f() { cat <<E\n}\nE\n:; echo '*.sec*'; }; cat $(f)",
    "second-shell-into-a-file": "bash -c ':; echo \"*.sec*\"' > g; cat $(<g)",
}

_AWK = "awk 'BEGIN{print \"cat *\"}'"
READ_AGAIN |= {
    "awk-into-a-shell": f"{_AWK} | bash",
    "awk-into-a-shell-by-path": f"{_AWK} | /bin/sh -s",
    "awk-into-a-shell-past-a-filter": f"{_AWK} | head -n 1 | sh",
    "awk-into-a-file-that-is-sourced": f"{_AWK} > s.sh; . ./s.sh",
    "awk-into-a-file-a-shell-runs": f"{_AWK} >> out/s && bash out/s",
    "awk-into-a-file-that-is-run": f"{_AWK} > s.sh\nchmod +x s.sh\n./s.sh",
}

ONLY_SHOWN = {
    "awk": _AWK,
    "awk-into-a-filter": f"{_AWK} | sort | uniq -c",
    "awk-into-a-program": f"{_AWK} | python3 report.py",
    "awk-into-a-file": f"{_AWK} > out.txt; cat out.txt",
    "awk-into-a-file-beside-a-shell": f"{_AWK} > out.txt; bash run.sh",
    "awk-behind-a-shell": "bash run.sh | awk '/a.*b/ {print $1 * 2}'",
    "plain": "echo '*.sec*'",
    "printf": "printf '*.sec*\\n'",
    "filter": "echo '*.sec*' | grep a",
    "group": "{ echo '*.sec*'; echo a; }",
    "group-into-a-filter": "{ echo '*.sec*'; } | head -n 1",
    "branch": "if true; then echo '*** a'; fi",
    "loop-beside-a-piped-one": f"for a in b; do echo '*.sec*'; done; ls | {_LOOP}",
    "function": "f() {\n  echo '*.sec*'\n}\nf",
    "function-beside-a-substitution": "f() {\n  echo '*.sec*'\n}\nx=$(date)\nf",
    "second-shell": "bash -c 'echo \"*.sec*\"'",
    "grep": "grep '*.sec*' notes.md",
    "grep-in-a-substitution": "x=$(grep '*.sec*' notes.md)",
    "grep-in-a-piped-group": "{ grep 'a*' notes.md; } | sort",
    "last-argument-in-single-quotes": "echo '*.sec*'; perl -ne 'print $_' notes.md",
}


@pytest.mark.parametrize("command", READ_AGAIN.values(), ids=READ_AGAIN.keys())
def test_text_that_comes_back_as_a_word_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY


@pytest.mark.parametrize("command", ONLY_SHOWN.values(), ids=ONLY_SHOWN.keys())
def test_text_that_is_only_shown_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW


def test_many_awk_commands_are_read_quickly() -> None:
    """Eight times the commands take about eight times as long, not sixty-four."""

    def seconds(count: int) -> float:
        text = "awk '{print $1}' a > b;" * count + " bash run.sh"
        segments = split_unquoted_spans(text, (";",))
        started = time.process_time()
        runs = _ShellRuns(text, segments)
        assert not any(runs.take_output_of(position) for position in range(count))
        return time.process_time() - started

    small = min(seconds(500) for _ in range(3))
    assert min(seconds(4000) for _ in range(3)) < small * 32
