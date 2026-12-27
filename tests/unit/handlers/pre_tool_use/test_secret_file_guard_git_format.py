"""The format of a git listing is text git prints, judged like the text of an ``echo`` (GitHub #1125)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
    _bash,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

ONLY_PRINTED = {
    "log": "git log --format='* %s' -n 3",
    "log-double-quotes": 'git log --format="* %s" -n 3',
    "log-word-in-quotes": "git log '--format=* %s' -n 3",
    "log-pretty": "git log --pretty=format:'* %s' -n 3",
    "log-pretty-lines": "git log --pretty='tformat:* %h %s' v1..v2",
    "log-pretty-without-a-kind": "git log --pretty='* %h %s' -n 3",
    "stash": "git stash list --format='* %gd %s'",
    "log-in-a-folder": "git -C sub log --format='* %s (%an)'",
    "log-no-pager": "git --no-pager log --format='* %s'",
    "log-with-a-search": "git log --grep='a * b' --format='* %s'",
    "log-to-a-filter": "git log --format='* %s' | head -n 3",
    "log-to-a-note": "git log --format='* %s' -n 3 > notes.md",
    "log-before-a-command": "git log --format='* %s' -n 3; git status",
    "show": "git show -s --format='* %s' HEAD",
    "refs": "git for-each-ref --format='* %(refname)' refs/heads",
    "refs-separate": "git for-each-ref --format '* %(refname)' refs/heads",
    "branches": "git branch --format='* %(refname:short)'",
    "tags": "git tag --format='* %(refname:short)'",
}

READ_AGAIN = {
    "log-into-a-shell": "git log --format='cat *' -n 1 | bash",
    "log-into-xargs": "git log --format='* *' -n 1 | xargs cat",
    "log-as-words": "cat $(git log --format='* *' -n 1)",
    "log-into-a-script": "git log --format='cat *' -n 1 > s.sh; bash s.sh",
    "log-in-a-piped-group": "{ git log --format='cat *' -n 1; } | bash",
    "log-into-a-loop": "git log --format='* *' -n 1 | while read -r a; do cat $a; done",
    "log-last-word": "git log -n 1 --format='* *'; cat $_",
    "refs-into-a-shell": "git for-each-ref --format='cat *' | sh",
}

STILL_JUDGED = {
    "a-path": "git log --format='* %s' -- *; cat *",
    "another-command": "cat --format='* %s' *",
    "a-protected-path": f"git log --format='* %s' -- real/x{_SUFFIX}",
    "a-protected-blob": f"git show --format='* %s' HEAD:real/x{_SUFFIX}",
    "a-pager-exported": "export GIT_PAGER=bash; git log --format='cat * '",
    "a-general-pager": "export PAGER=bash; git log --format='cat * '",
    "a-pager-set-for-git": "git config core.pager bash; git log --format='cat * '",
    "a-pager-set-for-log": "git config pager.log bash && git log -n 1 --format='cat * '",
    "a-pager-around-a-shell": "export PAGER=bash; bash -c \"git log --format='cat * '\"",
    "an-output-file": "git log -n 1 --output=s.sh --format='cat * '; bash s.sh",
    "an-output-file-apart": "git log -n 1 --output s.sh --format='cat * ' && . ./s.sh",
    "a-pager-that-is-a-shell": "git -c core.pager=bash log --format='cat *'",
    "output-file-of-a-diff": "git log --format='* %s'; git diff --no-index a *",
}


@pytest.mark.parametrize("name", ONLY_PRINTED)
def test_a_format_that_is_only_printed_is_allowed(project: Path, name: str) -> None:
    assert _bash(project, ONLY_PRINTED[name]) == Decision.ALLOW


@pytest.mark.parametrize("name", [*READ_AGAIN, *STILL_JUDGED])
def test_a_format_that_is_read_again_is_refused(project: Path, name: str) -> None:
    assert _bash(project, {**READ_AGAIN, **STILL_JUDGED}[name]) == Decision.DENY
