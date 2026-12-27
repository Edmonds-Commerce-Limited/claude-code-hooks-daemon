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
#: A Bash command that runs on another machine reads no file here, so only a script is judged.
_READ_OVER_SSH = {
    "cat": "ssh h 'cat .*abc'\n",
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


@pytest.mark.parametrize("body", _SEARCHED_IN_A_PROGRAM.values(), ids=_SEARCHED_IN_A_PROGRAM.keys())
def test_what_a_grep_in_a_quoted_program_searches_for_is_allowed(tmp_path: Path, body: str) -> None:
    assert not _is_denied(tmp_path, body)
    assert not _is_denied_as_a_command(tmp_path, body)


@pytest.mark.parametrize("body", _READ_OVER_SSH.values(), ids=_READ_OVER_SSH.keys())
def test_what_a_program_for_another_machine_may_read_is_refused_in_a_script(
    tmp_path: Path, body: str
) -> None:
    assert _is_denied(tmp_path, body)


@pytest.mark.parametrize("body", _READ_IN_A_PROGRAM.values(), ids=_READ_IN_A_PROGRAM.keys())
def test_what_a_quoted_program_may_read_is_refused(tmp_path: Path, body: str) -> None:
    assert _is_denied(tmp_path, body)
    assert _is_denied_as_a_command(tmp_path, body)
