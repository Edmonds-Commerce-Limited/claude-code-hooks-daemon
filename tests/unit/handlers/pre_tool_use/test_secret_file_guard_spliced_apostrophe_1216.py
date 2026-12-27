"""An apostrophe spliced into a quoted text does not make its words file names (GitHub #1216).

``'It'\\''s done'`` is one word for bash, the text ``It's done``. A name in the part behind the
apostrophe is read as in the same text without one: a word of a text that is only printed,
unless the file is there or the command may open it. The same holds for an apostrophe inside
a word of a note, as in ``It's done``, which is no quote at all, and for a name that stands
first on a line of a note, where a shell would look for a command. Synthetic names only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_NAME = "zztok_rows.go"


def _note(*lines: str, target: str = "note.txt") -> str:
    return "\n".join([f"cat > {target} <<'EOF'", *lines, "EOF"])


NOTES = {
    "piped-to-a-sender": "printf '%s\\n' 'It'\\''s done: NAME is read.' | teamchat say --to one",
    "to-a-sender-with-a-limit": "printf '%s\\n' 'It'\\''s done: NAME is read.'"
    " | timeout 25 teamchat say --to one | cut -c 1-90",
    "to-a-sender-first": "printf '%s\\n' 'NAME is read.' | timeout 25 teamchat say --to one",
    "in-front": _note("It's done: NAME is read."),
    "around": _note("It's done: NAME isn't read."),
    "behind": _note("All done: NAME isn't read."),
    "on-the-line-above": _note("It's done.", "The NAME file is read."),
    "on-the-line-below": _note("The NAME file is read.", "It's done."),
    "two-in-front": _note("It's what they've done: NAME is read."),
    "three-in-front": _note("It's what they've said isn't done: NAME is read."),
    "a-list": _note("- it's done: NAME is read."),
    "in-markdown": _note("It's done: NAME is read.", target="note.md"),
    "first-on-the-line": _note("NAME is read. It is done."),
    "first-with-an-apostrophe-behind": _note("NAME is read. It's done."),
    "first-on-a-later-line": _note("All done.", "NAME is read. It's done."),
    "behind-a-dash": _note("- NAME is read."),
    "shown-afterwards": _note("NAME is read.") + "\ncat note.txt",
    "committed-afterwards": _note("NAME is read.") + "\ngit add note.txt && git commit -F note.txt",
}
RUN = {
    "a-script-with-a-read-below": _note("echo it's done", "cat NAME x", target="s.sh"),
    "a-read-on-the-same-line": _note("echo it's done; cat NAME x", target="s.sh"),
    "a-shell-reads-first": "bash <<'EOF'\ncat NAME\necho it's\nEOF",
    "a-shell-reads-below-the-apostrophe": "bash <<'EOF'\necho it's\ncat NAME x\nEOF",
    "a-note-run-in-place": _note("It's done", "cat NAME x") + "\n. ./note.txt",
    "a-note-given-to-a-shell": _note("NAME x", "cat NAME") + "\nbash note.txt",
    "a-note-fed-to-a-shell": _note("cat NAME x") + "\nsh < note.txt",
    "a-note-moved-to-a-script": _note("cat NAME x") + "\nmv note.txt s.sh",
    "a-note-and-a-script": "tee note.txt > s.sh <<'EOF'\ncat NAME x\nEOF",
    "a-read-behind-the-note": _note("NAME is read.") + "\ncat NAME",
    "a-body-that-expands": "cat > note.txt <<EOF\n$(cat NAME x)\nEOF",
    "first-in-a-script": _note("NAME x", target="s.sh"),
    "a-reader-in-front": _note("cat it's NAME x", target="s.sh"),
    "a-program-text-glued-to-its-option": "bash -c'cat NAME x'",
    "a-text-glued-to-a-value": "export X='cat NAME x'; $X",
    "a-glued-text-into-a-shell": "echo x'; cat NAME y' | sh",
    "a-glued-text-with-an-escape": "printf x'\\ncat NAME y\\n' | sh",
    "a-glued-substitution": 'echo x"y $(cat NAME z)"',
}
#: The quote opens behind letters: the text goes on with the word in front of it.
JOINED = {
    "into-a-shell": "echo cat' NAME x' | bash",
    "over-a-connection": "ssh h cat' NAME x'",
    "into-a-script": "echo cat' NAME x' > r.sh; bash r.sh",
    "a-loop": "for f in it' NAME x'; do cat $f; done",
    "a-letter-behind-the-quote": "echo ca't NAME x' | bash",
    "a-letter-over-a-connection": "ssh h ca't NAME x'",
    "a-letter-into-a-script": "echo ca't NAME x' > r.sh; bash r.sh",
}
#: The name is written to a list first, and the command opens what the list names.
LISTED = {
    "a-substitution": _note("NAME", target="l.txt") + "\ncat $(cat l.txt)",
    "xargs": _note("NAME", target="l.txt") + "\nxargs cat < l.txt",
    "a-loop": _note("NAME", target="l.txt") + '\nwhile read -r f; do cat "$f"; done < l.txt',
    "a-list-added-to": "cat >> l.txt <<'EOF'\nNAME\nEOF\ncat $(cat l.txt)",
    "only-written": _note("NAME", target="l.txt"),
}
PRINTED = {
    "printed-into-a-new-file": "printf '%s\\n' 'It'\\''s done: NAME is read.' > note.txt",
    "appended": "printf '%s\\n' 'It'\\''s done: NAME is read.' >> note.txt",
    "only-printed": "printf '%s\\n' 'It'\\''s done: NAME is read.'",
    "echoed": "echo 'It'\\''s done: NAME is read.' > note.txt",
    "two-apostrophes": "echo 'It'\\''s what the row'\\''s NAME is for' > note.txt",
    "two-side-by-side": "echo 'the rows'\\'''\\'' NAME is read' > note.txt",
    "in-front-of-the-apostrophe": "echo 'NAME isn'\\''t read' > note.txt",
}
OPENED = {
    "read-by-cat": "cat 'It'\\''s NAME here'",
    "run-by-a-shell": "bash -c 'echo '\\''a'\\''; cat NAME x'",
    "run-by-eval": "eval 'echo '\\''a'\\''; cat NAME x'",
    "read-by-a-word-of-its-own": "echo 'It'\\''s done' > note.txt; cat NAME",
    "a-redirection-behind-the-text": "echo 'It'\\''s done' < NAME",
    # The quote opens again in the middle of a word: bash hands on `It'NAME`, one name.
    "glued-to-the-apostrophe": "cat 'It'\\''NAME x'",
    "in-double-quotes-that-run-it": "echo 'It'\\''s'\"$(cat a NAME b)\"",
}


def _decide(
    folder: Path, monkeypatch: pytest.MonkeyPatch, command: str, name: str = _NAME
) -> Decision:
    monkeypatch.chdir(folder)
    handler = SecretFileGuardHandler()
    monkeypatch.setattr(handler, "_protected_paths", ["*zztok*"])
    hook_input = {
        "tool_name": "Bash",
        "tool_input": {"command": command.replace("NAME", name)},
        "cwd": str(folder),
    }
    return handler.handle(hook_input).decision if handler.matches(hook_input) else Decision.ALLOW


@pytest.mark.parametrize("command", PRINTED.values(), ids=PRINTED)
def test_a_name_in_a_printed_text_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command) == Decision.ALLOW


@pytest.mark.parametrize("command", PRINTED.values(), ids=PRINTED)
def test_with_and_without_the_apostrophe_the_verdict_is_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    plain = command.replace("'\\''", "")
    (tmp_path / _NAME).write_text("DUMMY\n")

    assert _decide(tmp_path, monkeypatch, command) == _decide(tmp_path, monkeypatch, plain)


@pytest.mark.parametrize("command", OPENED.values(), ids=OPENED)
def test_a_name_a_command_may_open_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY


@pytest.mark.parametrize("beside", [(), ("zztok_other.py", "zztok_more.md")])
@pytest.mark.parametrize("command", NOTES.values(), ids=NOTES)
def test_a_name_in_a_note_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, beside: tuple[str, ...]
) -> None:
    for name in beside:
        (tmp_path / name).write_text("DUMMY\n")

    assert _decide(tmp_path, monkeypatch, command) == Decision.ALLOW


@pytest.mark.parametrize("command", RUN.values(), ids=RUN)
def test_a_name_a_shell_may_open_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY


@pytest.mark.parametrize("name", [_NAME, "zztok_rows"])
@pytest.mark.parametrize("command", JOINED.values(), ids=JOINED)
def test_a_text_joined_to_a_word_is_judged_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, name: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command, name) == Decision.DENY


@pytest.mark.parametrize("command", LISTED.values(), ids=LISTED)
def test_a_file_named_by_a_list_is_refused_when_it_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    (tmp_path / _NAME).write_text("DUMMY\n")
    (tmp_path / "l.txt").write_text("a.txt\n")

    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY


def test_a_file_that_is_there_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / _NAME).write_text("DUMMY\n")

    command = PRINTED["printed-into-a-new-file"]

    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY


@pytest.mark.parametrize(
    "command",
    [
        r"printf '%s\n' 'It'\''s NAME x' 'and '\''NAME'\'' too' | timeout 60 teamchat say --to one",
        r"printf '%s\n' 'It'\''s NAME x' | timeout 60 teamchat say --to one | cut -c 1-90",
        r"printf '%s\n' 'It'\''s NAME x' | teamchat say --to one | cut -c 1-90",
    ],
)
def test_a_text_sent_within_a_time_limit_names_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    (tmp_path / _NAME).write_text("DUMMY\n")
    assert _decide(tmp_path, monkeypatch, command) == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        r"printf '%s\n' 'It'\''s NAME x' | timeout 60 xargs cat",
        "cat NAME | timeout 60 teamchat say --to one",
        "printf 'x' | timeout 60 teamchat say --to one; cat NAME",
    ],
)
def test_a_file_that_is_read_is_still_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    (tmp_path / _NAME).write_text("DUMMY\n")
    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY
