"""Quoted text, an ``awk`` program and Python source are not pathname globs (GitHub #842).

Bash expands no pathname in a quoted value, in a program it hands to ``awk`` or
``python3``, or in a word whose ``[`` never closes. A quoted value becomes a glob only when
it is used without quotes later (``x='*'; cat $x``), and that use is refused.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
    _bash,
    _write,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index

_ = project

#: No word of these is a pathname glob to bash.
TEXT = {
    "greeting-double-quoted": 'greeting="* OK ready"\necho "$greeting"\n',
    "greeting-single-quoted": "greeting='* OK ready'\necho \"$greeting\"\n",
    "regex-value": "pat='.*\\\\n'\ngrep -qE \"$pat\" f.txt\n",
    "regex-value-with-text": "re='limit = .*\\\\n'\ngrep -qE \"$re\" f.txt\n",
    "json-value": 'x=\'{"a": []}\\n\'\nprintf "$x"\n',
    "json-printed-to-a-file": (
        'printf \'{"domain": null, "scripts": [], "accounts": []}\\n\' > "${d}/store.json"\n'
    ),
    "python-bytes": "python3 -c 'c.sendall(b\"* OK ready\\r\\n\")'\n",
    "python-bytes-in-a-heredoc": "python3 - <<'E'\nc.sendall(b\"* OK ready\\r\\n\")\nE\n",
    "python-regex-in-a-heredoc": "python3 - <<'E'\nre.search(r\"^x = .*\\\\n\", t)\nE\n",
    "awk-alternation": "awk '/x(15|16)\\*\\*/' docs/PLAN.md\n",
    "awk-escaped-brackets": "awk '/^fatal/ || /^\\[ERROR\\]/ || /^ERROR/ {print}' out.txt\n",
    "awk-line-numbers": "awk '/^(5[0-9][0-9]|6[0-9][0-9]|7[0-9][0-9])\\t/' out.txt\n",
    "apostrophe-in-a-comment": (
        '# The state directory\'s stamp\nn="$(wc -l < "${r[0]}")"\n[[ "$n" == *"f"* ]] && echo y\n'
    ),
}

#: The same characters where bash expands them.
EXPANDED = {
    "value-used-without-quotes": "x='*'; cat $x\n",
    "value-used-without-quotes-in-a-loop": 'x="*"; for f in $x; do cat "$f"; done\n',
    "bare-value": "x=*; cat $x\n",
    "beside-a-quoted-value": 'greeting="* OK ready"; cat *\n',
    "beside-an-awk-program": "awk '/x(15|16)\\*\\*/' *\n",
    "closed-bracket": "cat [ly]*\n",
    "awk-pipes-to-a-shell": 'awk \'{print "cat * a" | "sh"}\' f.txt\n',
    "awk-alternation-then-a-pipe": 'awk \'/a|b/ {print "cat * a" | "sh"}\' f.txt\n',
    "python-prints-to-a-shell": "python3 -c 'print(\"cat * a\")' | sh\n",
    "python-prints-to-a-file": "python3 -c 'print(\"cat * a\")' > x.sh\n",
    "python-writes-a-file": 'python3 -c \'open("x.sh", "w").write("cat * a")\'\n',
    "beside-a-python-program": "python3 -c 'print(\"* a\")'; cat *\n",
}

#: A spelling close to a protected name is refused, whether or not such a file exists.
CLOSE_SPELLINGS = ["cat .va*d", "cat .*pass-x", "cat .vault-p*d", "pat='.vau*x'\n"]


@pytest.mark.parametrize("name", TEXT)
def test_text_in_a_written_script_is_allowed(project: Path, name: str) -> None:
    assert _write(project, TEXT[name]) == Decision.ALLOW


@pytest.mark.parametrize("name", TEXT)
def test_text_in_a_command_is_allowed(project: Path, name: str) -> None:
    assert _bash(project, TEXT[name]) == Decision.ALLOW


@pytest.mark.parametrize("name", EXPANDED)
def test_a_glob_bash_expands_is_refused(project: Path, name: str) -> None:
    assert _bash(project, EXPANDED[name]) == Decision.DENY


@pytest.mark.parametrize("command", CLOSE_SPELLINGS)
def test_a_star_inside_a_close_spelling_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY


@pytest.mark.parametrize("by_link", [False, True], ids=["by-name", "by-link"])
@pytest.mark.parametrize("command", ["cat .*t", "cat .*\\t"])
def test_a_spelling_that_says_too_little_is_judged_by_the_file_it_reaches(
    project: Path, command: str, by_link: bool
) -> None:
    """Such a glob is not compared with the protected names, so the files must answer."""
    if by_link:
        (project / ".lnkt").symlink_to(project / "real" / f"x{_SUFFIX}")
    else:
        (project / f".k{_SUFFIX}").write_bytes(b"DUMMY\n")
    index_project(project, SecretFileGuardHandler()._patterns())
    link_index.reset_link_indexes()
    assert _bash(project, command) == Decision.DENY


@pytest.mark.parametrize("command", ["cat .*t", "cat .*\\t"])
def test_the_same_spelling_that_reaches_nothing_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW
