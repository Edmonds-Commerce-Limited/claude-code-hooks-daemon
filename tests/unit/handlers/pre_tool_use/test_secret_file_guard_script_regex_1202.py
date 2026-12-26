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
    handler._workspace_root = tmp_path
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
