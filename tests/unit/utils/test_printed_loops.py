"""Which printed texts a read loop only prints again (GitHub #1125)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.printed_loops import (
    printed_again_spans,
    without_printed_again,
)

ONLY_PRINTED = {
    "input": "while read -r l; do echo \"$l\"; done < <(printf '%s\\n' '* one')",
    "pipe": "printf '%s\\n' '* one' | while read -r l; do echo \"$l\"; done",
    "separators": "printf '%s\\n' '* one' | while IFS= read -r l; do printf '%s\\n' \"$l\"; done",
    "lines": 'while read -r a b\ndo\n  echo "$a"\n  echo "- $b"\ndone < <(echo \'* one\')',
    "beside-others": "ls; echo '* one' | while read -r l; do echo \"$l\"; done; git status",
}

NOT_SEEN = {
    "unquoted": "echo '* one' | while read -r l; do echo $l; done",
    "opened": "echo '* one' | while read -r l; do cat \"$l\"; done",
    "substitution": "echo '* one' | while read -r l; do echo \"$(cat $l)\"; done",
    "backtick": "echo '* one' | while read -r l; do echo \"`cat $l`\"; done",
    "loop-into-a-shell": "echo 'cat *' | while read -r l; do echo \"$l\"; done | bash",
    "loop-into-a-script": "echo 'cat *' | while read -r l; do echo \"$l\"; done > s.sh; bash s.sh",
    "input-into-a-shell": "while read -r l; do echo \"$l\"; done < <(echo 'cat *') | bash",
    "in-a-group": "{ echo 'cat *' | while read -r l; do echo \"$l\"; done; } | bash",
    "in-a-substitution": "cat $(echo '*' | while read -r l; do echo \"$l\"; done)",
    "before-eval": 'echo \'cat *\' | while read -r l; do echo "$l"; done; eval "$l"',
    "used-later": "echo '*' | while read -r l; do echo \"$l\"; done; cat $l",
    "assigned-print": "printf -v x '%s' '*' | while read -r l; do echo \"$l\"; done",
    "redefined": "alias echo=cat; echo '*' | while read -r l; do echo \"$l\"; done",
    "last-word": "echo '*' | while read -r l; do echo \"$l\"; done; cat $_",
    "beside-a-program": "python3 -c 'x'; echo '*' | while read -r l; do echo \"$l\"; done",
    "beside-an-escape": "echo '*' | while read -r l; do echo \"$l\"; done; echo 'a\\x70'",
    "no-loop": "echo '* one' | cat",
    "written-in-the-loop": "echo 'cat *' | while read -r l; do echo \"$l\" > s.sh; done; . ./s.sh",
}


@pytest.mark.parametrize("name", ONLY_PRINTED)
def test_a_text_the_loop_prints_is_found(name: str) -> None:
    text = ONLY_PRINTED[name]
    found = [text[start:end] for start, end in printed_again_spans(text)]
    assert "'* one'" in found


@pytest.mark.parametrize("name", NOT_SEEN)
def test_a_text_that_may_go_elsewhere_is_not_found(name: str) -> None:
    assert printed_again_spans(NOT_SEEN[name]) == []


def test_only_the_text_of_the_loop_is_left_out() -> None:
    loop = "printf '%s' '* one' | while read -r l; do echo \"$l\"; done"
    left = without_printed_again(f"echo 'kept'; {loop}")
    assert "'kept'" in left
    assert "* one" not in left
    assert without_printed_again("printf 'a' | cat") == "printf 'a' | cat"
