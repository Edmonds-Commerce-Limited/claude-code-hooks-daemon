"""A check that is repeated further up in the function it stands in (GitHub #1222)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SHEBANG,
    _judge,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_CHECK = """  if ! [[ "$n" =~ ^[A-Za-z0-9_-]+$ ]]; then
    fail "no name"
    return 1
  fi
"""
_LOOP = """  for f in *; do
    cat "$f"
  done
"""
_HEAD = 'pick() {\n  local n="$1"\n  local f\n'
_NO_LOCAL = 'pick() {\n  local n="$1"\n'
_TAIL = '  echo "$n"\n}\npick "$1"\n'
_SOURCE = "source lib.sh\n"


def _script(front: str, between: str, check: str = _CHECK, tail: str = _TAIL) -> str:
    return f"{_SOURCE}{front}{between}{check}{tail}"


def _with_copy(front: str, between: str, copy: str = _CHECK, tail: str = _TAIL) -> str:
    return f"{_SOURCE}{front}{copy}{between}{_CHECK}{tail}"


#: The script before the edit, and as edited.
_ALLOWED = {
    "a-copy-above-the-loop": (_script(_HEAD, _LOOP), _with_copy(_HEAD, _LOOP)),
    "a-loop-value-named-nowhere-else": (
        _script(_NO_LOCAL, _LOOP),
        _with_copy(_NO_LOCAL, _LOOP),
    ),
    "a-plain-value-between": (
        _script(_HEAD, "  f=a\n" + _LOOP),
        _with_copy(_HEAD, "  f=a\n" + _LOOP),
    ),
    "exit-for-return": (
        _script(_HEAD, _LOOP, _CHECK.replace("return", "exit")),
        _with_copy(_HEAD, _LOOP).replace("return", "exit"),
    ),
    "with-another-branch": (
        _script(_HEAD, _LOOP, _CHECK.replace("  fi\n", "  else\n    return 0\n  fi\n")),
        _with_copy(_HEAD, _LOOP).replace("  fi\n", "  else\n    return 0\n  fi\n"),
    ),
}
_REFUSED = {
    "loop-value-read-by-the-caller": (
        _script(_NO_LOCAL, _LOOP, tail=_TAIL + 'echo "$f"\n'),
        _with_copy(_NO_LOCAL, _LOOP, tail=_TAIL + 'echo "$f"\n'),
    ),
    "cd-between": (
        _script(_HEAD, "  cd real\n" + _LOOP),
        _with_copy(_HEAD, "  cd real\n" + _LOOP),
    ),
    "call-between": (
        _script(_HEAD, "  other\n" + _LOOP),
        _with_copy(_HEAD, "  other\n" + _LOOP),
    ),
    "part-of-a-match-read-between": (
        _script(_HEAD, '  cat "${BASH_REMATCH[1]}"\n' + _LOOP),
        _with_copy(_HEAD, '  cat "${BASH_REMATCH[1]}"\n' + _LOOP),
    ),
    "text-run-between": (
        _script(_HEAD, '  eval "$2"\n' + _LOOP),
        _with_copy(_HEAD, '  eval "$2"\n' + _LOOP),
    ),
    "path-set-between": (
        _script(_HEAD, "  PATH=a\n" + _LOOP),
        _with_copy(_HEAD, "  PATH=a\n" + _LOOP),
    ),
    "value-of-the-check-set-between": (
        _script(_HEAD, "  n=a\n" + _LOOP),
        _with_copy(_HEAD, "  n=a\n" + _LOOP),
    ),
    "no-leaving-behind-the-call": (
        _script(_HEAD, _LOOP, _CHECK.replace("    return 1\n", "")),
        _with_copy(_HEAD, _LOOP).replace("    return 1\n", ""),
    ),
    "one-branch-that-stays": (
        _script(_HEAD, _LOOP, _CHECK.replace("  fi\n", "  else\n    echo a\n  fi\n")),
        _with_copy(_HEAD, _LOOP).replace("  fi\n", "  else\n    echo a\n  fi\n"),
    ),
    "no-copy-in-the-function": (
        f"{_SOURCE}{_HEAD}{_LOOP}{_TAIL}",
        f"{_SOURCE}{_HEAD}{_CHECK}{_LOOP}{_TAIL}",
    ),
    "copy-in-another-function": (
        f"{_SOURCE}other() {{\n{_CHECK}}}\n{_HEAD}{_LOOP}{_TAIL}",
        f"{_SOURCE}other() {{\n{_CHECK}}}\n{_HEAD}{_CHECK}{_LOOP}{_TAIL}",
    ),
    "copy-in-a-block": (
        _script(_HEAD, _LOOP, f'  if [[ -n "$2" ]]; then\n{_CHECK}  fi\n'),
        f'{_SOURCE}{_HEAD}{_CHECK}{_LOOP}  if [[ -n "$2" ]]; then\n{_CHECK}  fi\n{_TAIL}',
    ),
    "copy-in-front": (
        f"{_SOURCE}{_HEAD}{_CHECK}{_LOOP}{_TAIL}",
        f"{_SOURCE}{_HEAD}{_CHECK}{_LOOP}{_CHECK}{_LOOP}{_TAIL}",
    ),
    "pattern-given-to-the-call": (
        _script(_HEAD, _LOOP).replace('fail "no name"', "fail *"),
        _with_copy(_HEAD, _LOOP).replace('fail "no name"', "fail *"),
    ),
    "another-text": (
        _script(_HEAD, _LOOP),
        _with_copy(_HEAD, _LOOP, _CHECK.replace("no name", "no names")),
    ),
    "another-call": (
        _script(_HEAD, _LOOP),
        _with_copy(_HEAD, _LOOP, _CHECK.replace("fail", "fall")),
    ),
    "another-check": (
        _script(_HEAD, _LOOP),
        _with_copy(_HEAD, _LOOP, _CHECK.replace("_-", "_")),
    ),
    "another-status": (
        _script(_HEAD, _LOOP),
        _with_copy(_HEAD, _LOOP, _CHECK.replace("return 1", "return 2")),
    ),
    "text-run-elsewhere": (
        _script(_HEAD, _LOOP, tail=_TAIL + 'eval "$2"\n'),
        _with_copy(_HEAD, _LOOP, tail=_TAIL + 'eval "$2"\n'),
    ),
    "folder-changed-in-the-copy": (
        _script(_HEAD, _LOOP),
        _with_copy(_HEAD, _LOOP, _CHECK.replace("fail", "cd sub && fail")),
    ),
    "file-read-in-by-the-copy": (
        _script(_HEAD, _LOOP),
        _with_copy(_HEAD, _LOOP, _CHECK.replace("    return", "    source a.sh\n    return")),
    ),
    "loop-that-reads-more-now": (
        _script(_HEAD, _LOOP.replace("*;", "*.md;")),
        _with_copy(_HEAD, _LOOP),
    ),
}


def _edit(root: Path, old: str, new: str) -> Decision:
    script = root / "scripts" / "x.bash"
    script.write_text(_SHEBANG + old)
    return _judge(root, "Edit", {"file_path": str(script), "old_string": old, "new_string": new})


@pytest.mark.parametrize(("old", "new"), _ALLOWED.values(), ids=_ALLOWED)
def test_the_same_check_further_up_is_allowed(project: Path, old: str, new: str) -> None:
    # The whole script is refused as a new one, before and after: the edit is what is judged.
    assert _write(project, old) == Decision.DENY
    assert _write(project, new) == Decision.DENY
    harmful = new.replace("  for f", "  cd ..\n  for f")
    assert _edit(project, old, harmful) == Decision.DENY

    assert _edit(project, old, new) == Decision.ALLOW


@pytest.mark.parametrize(("old", "new"), _REFUSED.values(), ids=_REFUSED)
def test_any_other_block_is_judged_as_before(project: Path, old: str, new: str) -> None:
    assert _write(project, new) == Decision.DENY

    assert _edit(project, old, new) == Decision.DENY
