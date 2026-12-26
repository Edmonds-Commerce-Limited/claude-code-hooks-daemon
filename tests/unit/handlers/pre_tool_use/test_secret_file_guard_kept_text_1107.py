"""A text kept in a variable with a here-document is judged by what is done with the variable.

``x=$(cat <<'EOF' ... EOF)`` keeps the same value as ``x='...'`` (GitHub #1107).
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_comment_star_1163 import (
    _NAME,
    _is_denied,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_comment_star_1163 import (
    project as project,
)


def _kept(body: str, use: str, *, quote: str = "") -> str:
    return f"x={quote}$(cat <<'EOF'\n{body}\nEOF\n){quote}\n{use}"


_SHOWN = {
    "printed": _kept("- * is a star\n- a * b", 'echo "$x"'),
    "printed with a format": _kept("a * b", "printf '%s\\n' \"$x\""),
    "kept in quotes": _kept("a * b", 'echo "$x"', quote='"'),
    "with a quote in it": _kept("it's a * b", 'echo "$x"'),
    "a commit message": _kept("- a * b", 'git commit -q -m "$x" -- a.py'),
    "a comment": _kept("- a * b", 'gh issue comment 5 --body "$x"'),
    "counted": _kept("- a * b", 'echo "$x" | wc -c'),
    "two texts": _kept("a * b", _kept("c * d", 'echo "$x"')),
}
_USED = {
    "run by a shell": 'bash -c "$x"',
    "run by eval": 'eval "$x"',
    "piped into a shell": 'echo "$x" | bash',
    "given to a shell": 'bash <<< "$x"',
    "run as words": "$x",
    "opened": "cat $x",
    "written and run": 'printf "%s" "$x" > f.sh; bash f.sh',
    "run in a function": 'f() { bash -c "$x"; }; f',
    "run by a program": "export x; bash -c 'eval \"$x\"'",
    "handed on": 'y="$x"; bash -c "$y"',
    "a commit message that is run": 'git commit -m "$x"; bash -c "$(git log -1 --format=%B)"',
    "the message file of a commit": "git commit -F $x",
    "copied, then run": 'echo "$x" | tee f | bash',
    "run elsewhere": 'ssh h "$x"',
}


@pytest.mark.parametrize("text", _SHOWN.values(), ids=_SHOWN.keys())
def test_a_kept_text_that_is_only_shown_is_allowed(project: Path, text: str) -> None:
    assert not _is_denied(project, "Bash", {"command": text})


@pytest.mark.parametrize("quote", ["", '"'])
@pytest.mark.parametrize("body", ["cat *", f"cat {_NAME}", "# it's\\n\ncat *"])
@pytest.mark.parametrize("use", _USED.values(), ids=_USED.keys())
def test_a_kept_text_that_is_run_or_opened_is_refused(
    project: Path, use: str, body: str, quote: str
) -> None:
    assert _is_denied(project, "Bash", {"command": _kept(body, use, quote=quote)})


@pytest.mark.parametrize("body", ["cat *", f"cat {_NAME}"])
def test_a_kept_text_run_by_its_own_statement_is_refused(project: Path, body: str) -> None:
    text = f"x=$(cat <<'EOF'\n{body}\nEOF\n) bash -c 'eval \"$x\"'"
    assert _is_denied(project, "Bash", {"command": text})
