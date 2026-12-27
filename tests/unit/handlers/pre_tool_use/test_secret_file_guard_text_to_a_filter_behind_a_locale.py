"""A printed text piped into ``LC_ALL=C sort`` is judged as one piped into ``sort``.

A locale in front of a filter changes how it compares and prints, not what it runs, so the
text still only passes through. Any other assignment may change which program the name is, and
a shell behind a locale runs the text it is given: both are refused as before.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _bash,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_PASSED_ON = {
    "sort": "echo '!(a)' | sort\n",
    "sort-behind-a-locale": "echo '!(a)' | LC_ALL=C sort\n",
    "sort-with-an-option-behind-a-locale": "echo '!(a)' | LC_ALL=C sort -u\n",
    "two-locales": "echo '!(a)' | LANG=C LC_COLLATE=en_GB.UTF-8 sort\n",
    "grep-behind-a-locale": "echo '!(a)' | LC_ALL=C grep -c a\n",
    "two-filters": "echo '!(a)' | LC_ALL=C sort | LC_ALL=C uniq -c\n",
}

_MAY_BE_RUN = {
    "shell-behind-a-locale": "echo 'cat !(x)' | LC_ALL=C bash\n",
    "shell-behind-the-filter": "echo 'cat !(x)' | LC_ALL=C sort | bash\n",
    "loop-behind-the-filter": "echo '!(x)' | LC_ALL=C sort | while read x; do cat $x; done\n",
    "xargs-behind-a-locale": "echo '!(x)' | LC_ALL=C xargs cat\n",
    "another-assignment": "echo 'cat !(x)' | PATH=. sort\n",
    "another-assignment-behind-a-locale": "echo 'cat !(x)' | LC_ALL=C PATH=. sort\n",
    "another-assignment-before-a-locale": "echo 'cat !(x)' | PATH=. LC_ALL=C sort\n",
    "sort-into-a-file": "echo 'cat !(x)' | LC_ALL=C sort > s; . ./s\n",
    "sort-that-writes-a-file": "echo 'cat !(x)' | LC_ALL=C sort -o s; . ./s\n",
    "locale-from-a-substitution": "echo '!(x)' | LC_ALL=$(cat !(x)) sort\n",
}


@pytest.mark.parametrize("text", _PASSED_ON.values(), ids=_PASSED_ON.keys())
def test_a_text_that_only_passes_a_filter_is_allowed(project: Path, text: str) -> None:
    assert _bash(project, text) == Decision.ALLOW


@pytest.mark.parametrize("text", _MAY_BE_RUN.values(), ids=_MAY_BE_RUN.keys())
def test_a_text_that_may_be_run_or_opened_is_refused(project: Path, text: str) -> None:
    assert _bash(project, text) == Decision.DENY
