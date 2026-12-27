"""The letters of a search command's option word are no file name.

``-fFILE`` hands a file to an option, so the guard reads what follows the first letter of an
option word as a name. In ``grep -nl`` no letter takes a value: ``l`` is an option there, also
when the folder holds a link called ``l``. Synthetic names only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

LETTERS_ONLY = {
    "grep": "grep -nl word a.txt",
    "a-digit": "grep -5l word a.txt",
    "path-to-grep": "/usr/bin/grep -nl word a.txt",
    "git-grep": "git grep -nl word -- a.txt",
    "git-with-an-option": "git --no-pager grep -nl word -- a.txt",
    "behind-another-command": "date; grep -nl word a.txt | sort",
    "a-pattern-with-a-bar": "grep -nl 'one\\|two' a.txt",
    "ripgrep": "rg -nl word a.txt",
    "recursive": "grep -rl word deeper",
    "two-letters": "grep -inl word a.txt",
    "a-pattern-behind-letters": "grep -nel a.txt",
    "a-count-behind-letters": "grep -nm5 word a.txt",
    "a-pattern-with-the-letter-of-a-file": "grep -nefl a.txt",
    "a-quoted-pattern-with-the-letter-of-a-file": "grep '-nefl' a.txt",
    "a-pattern-in-a-command-of-find": r"find . -name a.txt -exec grep -nefl {} \;",
}
A_FILE = {
    "the-value-of-an-option": "grep -fl a.txt",
    "a-file-behind-the-letters": "grep -lf l a.txt",
    "a-value-behind-a-letter": "grep -nfl a.txt",
    "a-value-behind-two-letters": "grep -infl a.txt",
    "a-quoted-value-behind-a-letter": "grep -nf'l' a.txt",
    "a-value-behind-a-letter-of-git-grep": "git grep -nfl",
    "a-value-behind-a-letter-of-ripgrep": "rg -nfl a.txt",
    "a-value-in-a-command-of-find": r"find . -name a.txt -exec grep -nfl {} \;",
    "a-value-in-a-later-command-of-find": r"find . -exec wc -l {} \; -exec grep -infl {} +",
    "a-value-in-a-command-of-find-in-its-folder": r"find . -name a.txt -execdir rg -nfl {} \;",
    "a-value-in-a-quoted-word": "grep '-nfl' a.txt",
    "a-value-in-a-word-in-double-quotes": 'grep "-infl" a.txt',
    "a-value-behind-a-quoted-letter": "grep -'n'fl a.txt",
    "a-value-behind-another-command": "date; egrep -hfl a.txt | sort",
    "an-option-git-gives-a-value": "git grep -Ol word",
    "two-letters-of-another-command": "tar -xnl a.txt",
    "a-word-of-its-own": "grep -nl word l",
    "a-quoted-word-of-its-own": "grep -nl word 'l'",
    "read-by-another-command": "grep -nl word a.txt; cat l",
    "an-input-file": "grep -nl word < l",
    "glued-to-the-redirection": "grep -nl word <l",
    "a-list-in-braces": "grep -nl word {a.txt,l}",
    "from-a-variable": "F=l; grep -nl word $F",
    "an-option-of-another-command": "tar -xl a.txt",
    "a-letter-the-grammar-does-not-know": "git grep -Yl word",
}


def _decide(folder: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> Decision:
    (folder / "a.txt").write_text("word\n")
    (folder / "deep").mkdir()
    (folder / "deep" / "zztok_rows").write_text("DUMMY\n")
    for link in ("l", "nl"):
        (folder / link).symlink_to(folder / "deep" / "zztok_rows")
    monkeypatch.chdir(folder)
    handler = SecretFileGuardHandler()
    monkeypatch.setattr(handler, "_protected_paths", ["*zztok*"])
    hook_input = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(folder),
    }
    return handler.handle(hook_input).decision if handler.matches(hook_input) else Decision.ALLOW


@pytest.mark.parametrize("command", LETTERS_ONLY.values(), ids=LETTERS_ONLY)
def test_an_option_letter_is_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command) == Decision.ALLOW


@pytest.mark.parametrize("command", A_FILE.values(), ids=A_FILE)
def test_a_link_that_may_be_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY
