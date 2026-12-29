"""A regular expression a bash script only compares with text names no file (GitHub #1202).

``.*`` at its beginning read as a glob reaches any hidden file, so with the default list of
protected names a script was refused for ``[[ $line =~ .*abc ]]`` though it opens nothing.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_COMPARED = {
    "regex": "[[ $line =~ .*abc ]]\n",
    "regex-quoted": "[[ $line =~ '.*abc' ]]\n",
    "regex-in-double-quotes": '[[ $line =~ ".*abc" ]]\n',
    "equal": "[[ $line == .*abc ]]\n",
    "single-equal": "[[ $line = .*abc ]]\n",
    "not-equal": "[[ $line != .*abc ]]\n",
    "after-and": "[[ -n $x && $line =~ .*abc ]]\n",
    "arm": "case $1 in .*abc) echo x;; esac\n",
    "second-arm": "case $1 in a | .*abc) echo x;; esac\n",
    "assigned": "re='.*abc[.]efi'\n[[ $line =~ $re ]]\n",
    "assigned-braced": 're=".*abc"\n[[ $line =~ ${re} ]] && echo y\n',
    "assigned-and-not-used": "re='.*abc'\n",
    "assigned-in-a-function": "f() {\n  local re='.*abc'\n  [[ $1 =~ $re ]]\n}\n",
    "assigned-twice": "re='.*abc'\n[[ $a == b ]] && re='.*efg'\n[[ $line =~ $re ]]\n",
    "grep-in-a-function": 'f() { grep -c ".*abc" "$1"; }\n',
    "grep-in-a-function-with-the-keyword": "function f { grep -q '.*abc' \"$1\"; }\n",
}
_READ = {
    "cat": "cat .*abc\n",
    "cp": "cp .*abc /x\n",
    "arm-that-reads": "case $1 in .*abc) cat .*abc;; esac\n",
    "test-before-a-read": "[[ $line =~ .*abc ]] && cat .*abc\n",
    "substitution-in-the-test": "[[ $line == $(cat .*abc) ]]\n",
    "substitution-behind-the-pattern": "[[ $line =~ .*abc$(cat .*abc) ]]\n",
    "single-bracket": "[ $line == .*abc ]\n",
    "assigned-and-read": "re='.*abc'\ncat $re\n",
    "assigned-tested-and-read": "re='.*abc'\n[[ $line =~ $re ]] && cat $re\n",
    "assigned-and-read-in-braces": "re='.*abc'\ncat ${re}\n",
    "assigned-and-read-without-the-end": "re='.*abc'\ncat ${re%x}\n",
    "assigned-and-listed": "re='.*abc'\nfor f in $re; do cat \"$f\"; done\n",
    "assigned-and-named": "re='.*abc'\nn=re\ncat ${!n}\n",
    "assigned-and-sent": "export re='.*abc'\n./other\n",
    "assigned-and-sourced": "re='.*abc'\n. ./other\n",
    "assigned-and-evaluated": "re='.*abc'\neval \"cat $x\"\n",
    "assigned-for-a-command": "re='.*abc' ./other\n",
    "assigned-to-an-array": "re=('.*abc')\ncat ${re[0]}\n",
    "assigned-as-the-whole-list": "re='.*abc'\nset -a\n./other\n",
    "file-of-a-grep-in-a-function": "f() { grep -c x '.*abc'* .*abc; }\n",
}


def _is_denied(tmp_path: Path, body: str) -> bool:
    (tmp_path / "sub").mkdir()
    handler = SecretFileGuardHandler()
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(tmp_path / "sub" / "a.sh"),
            "content": f"#!/usr/bin/env bash\n{body}",
        },
        "cwd": str(tmp_path),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize("body", _COMPARED.values(), ids=_COMPARED.keys())
def test_a_compared_expression_is_allowed(tmp_path: Path, body: str) -> None:
    assert not _is_denied(tmp_path, body)


@pytest.mark.parametrize("body", _READ.values(), ids=_READ.keys())
def test_an_expression_that_may_name_a_file_is_refused(tmp_path: Path, body: str) -> None:
    assert _is_denied(tmp_path, body)


_SEARCHED_IN_A_PROGRAM = {
    "single-quotes": "on_host 'bootlist -v | grep -E \".*abc[.]efi\"'\n",
    "double-quotes": "on_host \"bootlist -v | grep -E '.*abc[.]efi'\"\n",
    "captured": "x=$(on_host 'bootlist -v | grep -E \".*abc[.]efi\"')\n",
    "quiet": "on_host 'bootlist -v | grep -q \".*abc\"' || exit 1\n",
    "with-an-option-for-the-pattern": "on_host \"grep -e '.*abc' log\"\n",
    "for-bash": "bash -c \"bootlist -v | grep -E '.*abc[.]efi'\"\n",
    "for-bash-with-a-path-and-options": "/bin/bash -e -uc 'bootlist | grep -E \".*abc\"'\n",
    "with-an-option-before-the-host": "on_host -q h 'bootlist | grep -E \".*abc\"'\n",
    "read-by-awk": "on_host 'bootlist | grep -E \".*abc\"' | awk '{print $1}'\n",
    "beside-python": "on_host 'bootlist | grep -E \".*abc\"'\npython3 other.py\n",
    "over-ssh": "ssh h \"bootlist -v | grep -E '.*abc[.]efi'\"\n",
    "over-ssh-with-options": "ssh -p 22 u@h 'bootlist -v | grep -E \".*abc[.]efi\"'\n",
}
#: Known limit, refused in a script as in v3.88.12, a false refusal, Task 4.36.
_SEARCHED_IN_AN_ARGUMENT_AMONG_OTHERS = (
    "run_leg list on_env dev h1 -b -m shell -a 'bootlist -v | grep -iE \".*abc[.]efi\"'\n"
)
#: A Bash command that runs on another machine reads no file here, so only a script is judged.
_READ_OVER_SSH = {
    "cat": "ssh h 'cat .*abc'\n",
    "cat-behind-an-option": "ssh -a h 'cat .*abc'\n",
    "cat-directly-behind-an-option": "ssh -a 'cat .*abc'\n",
    "unquoted-pattern": "ssh h 'grep .*abc log'\n",
    "cat-behind-the-grep": "ssh h \"grep -q '.*abc' log && cat .*abc\"\n",
    "output-run-here": "ssh h \"grep '.*abc' list\" | sh\n",
}
_READ_IN_A_PROGRAM = {
    "cat": "on_host 'cat .*abc'\n",
    "cat-behind-the-grep": "on_host \"grep -q '.*abc' log && cat .*abc\"\n",
    "file-of-the-grep": "on_host 'grep x .*abc'\n",
    "quoted-file-of-the-grep": "on_host \"grep x '.*abc'\"\n",
    "file-of-the-grep-behind-its-pattern": "on_host \"grep '.*abc' .*abc\"\n",
    "unquoted-pattern": "on_host 'grep .*abc log'\n",
    "joined-from-parts": "on_host 'bootlist | grep '\".*abc\"\n",
    "joined-behind": "on_host \"bootlist | grep '.*abc'\"' .*abc'\n",
    "joined-by-eval": "eval cat \"x | grep '.*abc'\"\n",
    "a-shell-in-the-program": "on_host \"echo x | sh -c 'cat .*abc'\"\n",
    "a-shell-behind-the-grep": "on_host \"grep '.*abc' list | sh\"\n",
    "a-grep-of-its-own": "on_host \"grep() { cat .*abc; }; grep '.*abc'\"\n",
    # Known limit, refused as in v3.88.12, a false refusal, Task 4.36.
    "known-limit-search-in-an-argument": "on_env -a 'bootlist -v | grep -iE \".*abc[.]efi\"'\n",
    "cat-in-an-argument": "on_env -a 'cat .*abc'\n",
    "file-of-the-grep-in-an-argument": "on_env -a 'grep x .*abc'\n",
    "file-behind-an-argument": "on_env -a 'grep \".*abc\" log' .*abc\n",
    "argument-joined-from-parts": "on_env -a 'bootlist | grep '\".*abc\"\n",
    "argument-with-a-variable": "on_env -a \"grep '.*abc' $x\"\n",
    "argument-with-a-variable-in-the-middle": "on_env -a \"grep '.*abc' $x log\"\n",
    "argument-with-a-value-with-a-default": "on_env -a \"grep '.*abc' ${x:-log}\"\n",
    "argument-with-a-variable-for-the-program": "on_env -a 'grep \".*abc\" $x'\n",
    "argument-with-a-substitution": "on_env -a 'grep \".*abc\" $(cat l)'\n",
    "argument-with-a-substitution-in-backticks": "on_env -a 'grep \".*abc\" `cat l`'\n",
    # Refused as in v3.88.12, a false refusal, Task 4.36.
    "known-limit-argument-whose-pattern-ends-a-line": "on_env -a \"grep '.*abc$' log\"\n",
    "argument-behind-a-variable": "$RUN -a 'grep \".*abc\" log'\n",
    "argument-of-perl": "perl -a -e 'grep \".*abc\" log'\n",
    "argument-of-ruby": "ruby -a 'cat .*abc'\n",
    "argument-of-perl-alone": "perl -a 'grep \".*abc\" log'\n",
    "argument-of-find": "find . -exec on_env -a 'grep \".*abc\" log' \\;\n",
    "argument-of-xargs": "xargs on_env -a 'grep \".*abc\" log'\n",
    "argument-of-xargs-over-two-lines": "xargs \\\n  on_env -a 'grep \".*abc\" log'\n",
    "argument-of-parallel-over-two-lines": "parallel \\\n  on_env -a 'grep \".*abc\" log'\n",
    "argument-of-perl-over-two-lines": "perl x \\\n  y -a 'grep \".*abc\" log'\n",
    "argument-behind-a-variable-over-two-lines": "$RUN \\\n  y -a 'grep \".*abc\" log'\n",
    "argument-of-xargs-behind-a-backslash": "\\xargs on_env -a 'grep \".*abc\" log'\n",
    "argument-of-perl-behind-a-backslash": "\\perl -a 'grep \".*abc\" log'\n",
    "argument-behind-a-substitution": "$(cat p) on_env -a 'grep \".*abc\" log'\n",
    "argument-of-perl-behind-a-file-it-writes": "perl >| l y -a 'grep \".*abc\" log'\n",
    "argument-of-perl-behind-a-file-for-both": "perl >& l y -a 'grep \".*abc\" log'\n",
    "argument-in-a-list": "a=(on_env -a 'grep \".*abc\" log')\n",
    "argument-in-a-list-over-lines": "RUN=(\n  perl x -a 'grep \".*abc\" log'\n)\n",
    "argument-in-a-list-below-its-program": "RUN=(\n  perl\n  x -a 'grep \".*abc\" log'\n)\n",
    "argument-in-a-list-behind-a-list-of-its-own": (
        "a=(perl $(b=(c))\n  x -a 'grep \".*abc\" log'\n)\n"
    ),
    "argument-in-a-text-for-perl": "perl <<'E'\nx -a 'grep \".*abc\" log'\nE\n",
    # Refused as in v3.88.12, a false refusal, Task 4.36.
    "known-limit-argument-over-two-lines": "on_env \\\n  -a 'grep \".*abc\" log'\n",
    "behind-another-option": "on_env -a h1 -e 'grep \".*abc\" log'\n",
    "for-python": "python3 -c 'grep -E \".*abc\" log'\n",
    "for-python-with-a-path": "/usr/bin/python3.13 -I -c 'grep -E \".*abc\" log'\n",
    "for-python-behind-a-wrapper": "timeout 5 python3 -c 'grep -E \".*abc\" log'\n",
    "for-python-in-a-variable": "$PY -c 'grep -E \".*abc\" log'\n",
    "for-perl": "perl -ne 'grep \".*abc\" log'\n",
    "for-ruby": "ruby -e 'grep \".*abc\" log'\n",
    "for-node": "node --eval='grep \".*abc\" log'\n",
    "for-perl-behind-a-host": "on_host 'grep \".*abc\" log'; perl -e 'grep \".*efg\" log'\n",
    "printed-for-python": "echo 'grep \".*abc\" log' | python3\n",
    "printed-for-perl": "printf '%s' 'grep \".*abc\" log' | perl\n",
    "in-a-variable-for-a-substitution": 'p=\'grep ".*abc" log\'\nx=$(python3 -c "$p")\n',
    "here-string-for-python": "python3 <<< 'grep \".*abc\" log'\n",
    "in-a-variable-for-python": 'p=\'grep ".*abc" log\'\npython3 -c "$p"\n',
    "here-string-handed-on": "cat <<< 'grep \".*abc\" log' | python3\n",
    "printed-in-a-condition": "if echo 'grep \".*abc\" log' | python3; then echo y; fi\n",
    "for-php": "php -r 'grep \".*abc\" log'\n",
}


def _is_denied_as_a_command(tmp_path: Path, command: str) -> bool:
    handler = SecretFileGuardHandler()
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(tmp_path),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


def _verdicts(tmp_path: Path, body: str) -> dict[str, bool]:
    """Whether the text is refused in a script and as a command, so that a red names both."""
    return {
        "script": _is_denied(tmp_path, body),
        "command": _is_denied_as_a_command(tmp_path, body),
    }


@pytest.mark.parametrize("body", _SEARCHED_IN_A_PROGRAM.values(), ids=_SEARCHED_IN_A_PROGRAM.keys())
def test_what_a_grep_in_a_quoted_program_searches_for_is_allowed(tmp_path: Path, body: str) -> None:
    assert _verdicts(tmp_path, body) == {"script": False, "command": False}


#: Everything that may stand in front of a command, and a list and a here-document that have
#: ended. A script has a line in front, so only a command begins the text.
_IN_FRONT = {
    "nothing": "{}\n",
    "a-line-end": "true\n{}\n",
    "a-semicolon": "true; {}\n",
    "and": "true && {}\n",
    "or": "false || {}\n",
    "a-substitution": "x=$({})\n",
    "a-list-that-ended": "a=(b c)\n{}\n",
    "a-text-that-ended": "cat <<'E'\nx\nE\n{}\n",
}


@pytest.mark.parametrize("line", _IN_FRONT.values(), ids=_IN_FRONT.keys())
@pytest.mark.parametrize(
    "argument",
    ["on_env -a 'grep \".*abc\" log'", "on_env -a 'grep x .*abc'"],
    ids=["known-limit-a-search", "a-read"],
)
def test_an_argument_is_refused_whatever_stands_in_front(
    tmp_path: Path, line: str, argument: str
) -> None:
    assert _verdicts(tmp_path, line.format(argument)) == {"script": True, "command": True}


def test_known_limit_a_search_in_an_argument_among_others_is_refused_in_a_script(
    tmp_path: Path,
) -> None:
    verdicts = _verdicts(tmp_path, _SEARCHED_IN_AN_ARGUMENT_AMONG_OTHERS)

    assert verdicts == {"script": True, "command": False}


@pytest.mark.parametrize(
    "body",
    [_SEARCHED_IN_AN_ARGUMENT_AMONG_OTHERS, _READ_IN_A_PROGRAM["cat-in-an-argument"]],
    ids=["known-limit-a-search", "a-read"],
)
def test_an_argument_an_edit_puts_in_is_judged_alike(tmp_path: Path, body: str) -> None:
    script = tmp_path / "a.sh"
    script.write_text("#!/usr/bin/env bash\necho one\necho two\n", encoding="utf-8")
    handler = SecretFileGuardHandler()
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(script),
            "old_string": "echo one\n",
            "new_string": f"echo one\n{body}",
        },
        "cwd": str(tmp_path),
    }

    assert handler.matches(hook_input)
    assert handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize("body", _READ_OVER_SSH.values(), ids=_READ_OVER_SSH.keys())
def test_what_a_program_for_another_machine_may_read_is_refused_in_a_script(
    tmp_path: Path, body: str
) -> None:
    assert _is_denied(tmp_path, body)


@pytest.mark.parametrize("body", _READ_IN_A_PROGRAM.values(), ids=_READ_IN_A_PROGRAM.keys())
def test_what_a_quoted_program_may_read_is_refused(tmp_path: Path, body: str) -> None:
    assert _verdicts(tmp_path, body) == {"script": True, "command": True}
