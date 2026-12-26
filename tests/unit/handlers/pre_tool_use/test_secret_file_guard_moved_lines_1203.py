"""An Edit that only moves or removes lines of a script adds no read to it (GitHub #1203)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_LOOP = 'for f in "$d"/.*tok; do\n  use "$f"\ndone\n'
_CHECK = "[[ -n $n ]] || return 1\n"
_OLD = _LOOP + _CHECK
_FILE = f"#!/usr/bin/env bash\npick() {{\n{_OLD}}}\n"


def _is_denied(
    tmp_path: Path, old: str, new: str, *, text: str = _FILE, replace_all: bool = False
) -> bool:
    script = tmp_path / "a.sh"
    script.write_text(text)
    handler = SecretFileGuardHandler()
    handler._workspace_root = tmp_path
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(script),
            "old_string": old,
            "new_string": new,
            "replace_all": replace_all,
        },
        "cwd": str(tmp_path),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize(
    "new",
    [
        _CHECK + _LOOP,
        _LOOP,
        f"\n{_CHECK}\n{_LOOP}\n",
        _CHECK + _LOOP.replace("\n", "\n  "),
    ],
    ids=["moved", "check-removed", "blank-lines-added", "indented"],
)
def test_lines_that_only_move_are_allowed(tmp_path: Path, new: str) -> None:
    assert not _is_denied(tmp_path, _OLD, new)


@pytest.mark.parametrize(
    "new",
    [
        _CHECK + _LOOP + _LOOP,
        _CHECK + _LOOP + "cat .*abc\n",
        _CHECK + _LOOP.replace("tok", "abc"),
        _CHECK + _LOOP.replace("use", "cat"),
        _CHECK + 'cat "$d"/.*tok\n',
        _CHECK + _LOOP.replace("done", "done | xargs cat"),
    ],
    ids=[
        "loop-twice",
        "second-pattern",
        "another-pattern",
        "another-command",
        "printed-instead",
        "handed-on",
    ],
)
def test_a_new_line_is_judged_as_before(tmp_path: Path, new: str) -> None:
    assert _is_denied(tmp_path, _OLD, new)


def test_an_old_text_that_occurs_twice_is_judged_as_before(tmp_path: Path) -> None:
    twice = _FILE + _FILE.removeprefix("#!/usr/bin/env bash\n")
    assert _is_denied(tmp_path, _OLD, _CHECK + _LOOP, text=twice)
    assert not _is_denied(tmp_path, _OLD, _CHECK + _LOOP, text=twice, replace_all=True)


@pytest.mark.parametrize(
    ("opening", "closing"),
    [("cat <<'EOF' > note.txt\n", "EOF\n"), ("note='one\n", "two'\n"), ('note="one\n', 'two"\n')],
    ids=["here-document", "single-quotes", "double-quotes"],
)
def test_a_line_that_moves_out_of_a_text_is_judged(
    tmp_path: Path, opening: str, closing: str
) -> None:
    line = 'cat "$d"/.*tok\n'
    text = f"#!/usr/bin/env bash\n{_LOOP}{opening}{line}{closing}"
    assert _is_denied(tmp_path, opening + line + closing, opening + closing + line, text=text)


def test_text_that_was_no_command_before_is_judged(tmp_path: Path) -> None:
    text = "#!/usr/bin/env bash\ncat <<'EOF' > note.txt\ncat .*abc\nEOF\n"
    assert _is_denied(
        tmp_path, "cat <<'EOF' > note.txt\ncat .*abc\nEOF\n", "cat .*abc\n", text=text
    )
