"""A text that comes back as a word of a command, or that a shell runs, is judged as one."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_harmless_value_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: Stands for a protected file that is there.
_NAME = "real/x" + _SUFFIX

READ_BACK = {
    "input": "cat $(< <(echo '*'))",
    "input-name": "cat $(< <(echo NAME))",
    "input-after-a-blank": "cat $( < <(printf '%s\\n' '*'))",
    "input-kept": "x=$(< <(echo '*')); cat $x",
    "input-quoted-name": 'cat "$(< <(echo NAME))"',
    "last-word": "echo '*'; cat $_",
    "last-word-if-it-worked": "echo '*' && cat $_",
    "last-word-quoted-name": 'echo NAME; cat "$_"',
    "last-word-of-two": "echo x '*'; grep -n foo $_",
    "last-word-of-a-colon": ": '*'; cat ${_}",
    "last-word-of-true": "true '*'; head $_",
    "awk-to-a-shell": "awk 'BEGIN{print \"cat *\"}' | bash",
    "awk-name-to-a-shell": "awk 'BEGIN{print \"cat NAME\"}' | sh",
    "awk-format-to-a-shell": 'awk \'BEGIN{printf "cat %s\\n", "NAME"}\' | bash',
    "awk-writes-what-is-sourced": 'awk \'BEGIN{print "cat *" > "s.sh"}\'; . ./s.sh',
    "awk-to-a-file-a-shell-runs": "awk 'BEGIN{print \"cat *\"}' > s.sh; bash s.sh",
    "awk-in-a-substitution": "cat $(awk 'BEGIN{print \"NAME\"}')",
    "awk-in-double-quotes": r'cat $(awk "BEGIN{print \"NAME\"}")',
    "loop-opens-the-line": "echo '*' | while read -r l; do cat $l; done",
    "loop-prints-for-a-shell": "echo 'cat *' | while read -r l; do echo \"$l\"; done | bash",
    "listing-into-a-loop": 'while read -r l; do echo "$l"; done < <(cat *)',
    "printed-words": "cat $(printf '%s ' '*')",
    "awk-star-in-a-substitution": "cat $(awk 'BEGIN{print \"*\"}')",
    "awk-star-kept": 'x=$(awk \'BEGIN{printf "%s\\n", "*"}\'); cat $x',
    "awk-to-sudo": "awk 'BEGIN{print \"cat *\"}' | sudo bash",
    "awk-to-env": "awk 'BEGIN{print \"cat *\"}' | env bash",
    "awk-group-to-a-shell": "{ awk 'BEGIN{print \"cat *\"}'; } | bash",
    "awk-to-a-quoted-file": 'awk \'BEGIN{print "cat *"}\' > "s.sh"; bash s.sh',
    "awk-file-run-with-a-setting": "awk 'BEGIN{print \"cat *\"}' > s.sh; env X=1 bash s.sh",
    "awk-file-named-in-quotes": 'awk \'BEGIN{print "cat *"}\' > s.sh; bash "./s.sh"',
    "git-star-in-a-substitution": "cat $(git log --format='*' -n 1)",
    "git-star-kept": "x=$(git log -n 1 --format='*'); cat $x",
    "git-star-in-a-loop": "for f in $(git log -n 1 --pretty=format:'*'); do cat $f; done",
    "spelled-name-before-a-loop": "python3 -c 'print(open(\"SPELLED\").read())'; "
    "echo '* one' | while read -r l; do echo \"$l\"; done",
    "spelled-name-behind-a-loop": "echo '* one' | while read -r l; do echo \"$l\"; done; "
    "python3 -c 'print(open(\"SPELLED\").read())'",
    "spelled-name-in-perl": "perl -e 'print `cat SPELLED`'; "
    "echo '* one' | while read -r l; do echo \"$l\"; done",
    "joined-name-before-a-loop": 'python3 -c \'print(open("NA" + "ME").read())\'; '
    "echo '* one' | while read -r l; do echo \"$l\"; done",
    "spelled-name-piped-on": "printf 'cat SPELLED\\n' | ssh h; "
    "echo '* one' | while read -r l; do echo \"$l\"; done",
}

ONLY_TEXT = {
    "loop-beside-plain-commands": "mkdir -p out; echo start; printf '%s\\n' '* one' | "
    'while read -r l; do echo "$l"; done; git status',
    "git-hash-kept": "x=$(git log -n 1 --format='%H %G?'); echo $x",
    "awk-removes-a-folder": 'cat $(awk \'{gsub(".*/", ""); print $1}\' t.txt)',
    "awk-splits": "for f in $(awk -F'[ ,]' '{print $2}' t.txt); do echo $f; done",
    "awk-group-without-a-shell": "{ awk '{print $1 * 2}' t.txt; } | sort",
    "awk-star-to-xargs": "awk '{print $1 * 2}' t.txt | xargs echo",
    "loop-prints-the-line": "while read -r l; do echo \"$l\"; done < <(printf '%s\\n' '* one')",
    "loop-behind-a-pipe": "printf '%s\\n' '* one' | while read -r l; do echo \"$l\"; done",
    "awk-plain-words-to-a-shell": "awk 'BEGIN{print \"echo done\"}' | bash",
    "awk-star": "awk 'BEGIN{print \"*\"}'",
    "awk-to-a-table": "awk '{print $1 \" * \" $2}' t.txt > o.txt",
    "awk-product": "awk '{print $1 * $2}' t.txt | sort",
    "awk-to-a-note": "awk 'BEGIN{print \"cat *\"}' > notes.txt",
    "awk-sum": "x=$(awk '{s+=$1*2} END{print s}' t.txt); echo $x",
    "a-note": 'x=$(< note.txt); echo "$x"',
    "a-number": "n=$(< <(echo 5)); echo $n",
    "counted": "wc -l <(echo '*')",
    "last-word-printed": "echo '*'; echo $_",
    "last-word-a-folder": "mkdir out; cd $_",
    "last-word-plain": "echo done; cat $_",
    "last-word-in-quotes": "printf '%s\\n' '* one'; echo \"$_\"",
}


@pytest.mark.parametrize("command", READ_BACK.values(), ids=READ_BACK.keys())
def test_a_text_that_is_read_back_is_refused(project: Path, command: str) -> None:
    spelled = f"{_NAME[:-1]}\\x{ord(_NAME[-1]):x}"
    command = command.replace("SPELLED", spelled).replace("NAME", _NAME)
    assert _bash(project, command) == Decision.DENY


@pytest.mark.parametrize("command", ONLY_TEXT.values(), ids=ONLY_TEXT.keys())
def test_a_text_that_stays_text_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command.replace("NAME", _NAME)) == Decision.ALLOW
