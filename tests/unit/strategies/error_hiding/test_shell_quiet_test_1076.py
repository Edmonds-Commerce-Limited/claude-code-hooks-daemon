"""A silenced command whose exit status is tested hides no error (GitHub #1076).

``if cmd &>/dev/null; then`` throws the output away and acts on the status. The same redirect on
a command whose status nobody reads still hides a failure.
"""

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.error_hiding_blocker import (
    ErrorHidingBlockerHandler,
)

_SILENCED = ["&>/dev/null", "&> /dev/null", ">/dev/null 2>&1", "> /dev/null  2>&1"]


def _is_refused(script: str) -> bool:
    return ErrorHidingBlockerHandler().matches(
        {
            "tool_name": "Write",
            "tool_input": {"file_path": "/repo/tool.sh", "content": f"#!/bin/bash\n{script}\n"},
        }
    )


@pytest.mark.parametrize("silenced", _SILENCED)
@pytest.mark.parametrize(
    "script",
    [
        'if findmnt -rno TARGET "$dev" {}; then\n  echo mounted\nfi',
        "if ! cmd {}; then exit 1; fi",
        "if cmd {}\nthen\n  echo yes\nfi",
        "if a; then :; elif cmd {}; then echo yes; fi",
        "while cmd {}; do sleep 1; done",
        "until cmd {}; do sleep 1; done",
        "until cmd {}\ndo\n  sleep 1\ndone",
        "cmd {} || exit 1",
        "cmd {} || return 0",
        "cmd {} || (echo failed; exit 1)",
        'cmd {} || {{ echo "cmd failed" >&2; exit 1; }}',
        "cmd {} && echo yes",
        "if cmd {} && other; then echo yes; fi",
        "if cmd {} \\\n  && other; then echo yes; fi",
        'if cmd {} "$file"; then echo yes; fi',
        "if cmd {} </dev/null; then echo yes; fi",
        "if a | grep -q x {}; then echo yes; fi",
    ],
)
def test_a_tested_status_hides_nothing(script: str, silenced: str) -> None:
    assert not _is_refused(script.format(silenced))


@pytest.mark.parametrize("silenced", _SILENCED)
@pytest.mark.parametrize(
    "script",
    [
        "cmd {}",
        "cmd {}; next",
        "! cmd {}",
        "cmd {} || true",
        "cmd {} || :",
        "cmd {} || :; next",
        "cmd {} || /bin/true",
        "cmd {} || \\\n  true",
        "cmd {} || {{ true; }}",
        "cmd {} || {{\n  true\n}}",
        "cmd {} || (true)",
        "cmd {} || ( : )",
        "cmd {} || {{ :; }}",
        "cmd {} || command true",
        "cmd {} || builtin :",
        'cmd {} || "true"',
        "cmd {} || ':'",
        "cmd {} || \\true",
        "cmd {}\nthen=1",
        "cmd {}; do-it",
        "if cmd {}; other; then echo yes; fi",
        "if a; then\n  cmd {}\nfi",
        "if a; then cmd {}; fi",
        "while a; do cmd {}; done",
        "cmd {} &",
        "cmd {} | other",
        "x=$(cmd {})",
        "if cmd {}; then echo yes; fi\nother {}",
        "cmd {} # && not a test",
    ],
)
def test_a_status_nobody_reads_is_refused(script: str, silenced: str) -> None:
    count = script.count("{}")
    assert _is_refused(script.format(*[silenced] * count))


@pytest.mark.parametrize("script", ["if cmd &>/dev/null; then\n  other || true\nfi", "set +e"])
def test_the_other_patterns_are_judged_as_before(script: str) -> None:
    assert _is_refused(script)


def test_an_edit_that_adds_the_line_is_allowed() -> None:
    edit = {"file_path": "/repo/tool.sh", "old_string": "x", "new_string": "if a &>/dev/null; then"}
    assert not ErrorHidingBlockerHandler().matches({"tool_name": "Edit", "tool_input": edit})
