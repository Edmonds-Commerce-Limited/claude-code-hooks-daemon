"""Which command each `< file` redirect feeds, read from a Bash command's text.

A heredoc body is judged where it stands; a FILE redirected into an
interpreter (`bash -s < file`, `ssh host < file`) is the same program text,
held in a file. This module only finds the redirects: what the receiver does
with its stdin, and whether the file can be read, is the caller's call.
"""

import re
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.shell_segmentation import command_word, peel_command_wrappers

#: A leading `NAME=value` word: an assignment, not the command.
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
#: Characters that end a command when unquoted.
_STAGE_ENDERS: Final[frozenset[str]] = frozenset(";|&\n()")


class StdinFileRedirect(NamedTuple):
    """`receiver` (the command word's basename) reads stdin from `path`.

    `path` is None when the file is named by an expansion the text cannot resolve.
    """

    receiver: str
    path: str | None


class CommandStage(NamedTuple):
    """One simple command's words (quotes removed) and whether its output is piped on."""

    argv: tuple[str, ...]
    piped: bool


class _Word:
    """One word being read: its text with quotes removed, and whether an expansion is in it."""

    def __init__(self) -> None:
        self.text: list[str] = []
        self.dynamic = False
        self.started = False

    def add(self, char: str) -> None:
        self.text.append(char)
        self.started = True

    def value(self) -> str:
        return "".join(self.text)


def _skip_substitution(command: str, index: int) -> int:
    """The index just past the `$(...)` that opens at `index` (the `$`), quote-aware."""
    depth = 0
    quote = ""
    i = index + 1
    while i < len(command):
        char = command[i]
        if quote:
            if char == "\\" and quote == '"':
                i += 1
            elif char == quote:
                quote = ""
        elif char == "\\":
            i += 1
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(command)


class _Reader:
    """Splits a command into stages, each with its words and the files fed to its stdin."""

    def __init__(self, command: str) -> None:
        self.command = command
        self.found: list[StdinFileRedirect] = []
        self.stages: list[CommandStage] = []
        self.words: list[str] = []
        self.files: list[str | None] = []
        self.word = _Word()
        #: What the next finished word is: "" an argument, "stdin" the file read, "skip" other redirects.
        self.expect = ""

    def finish_word(self) -> None:
        if not self.word.started:
            return
        text = None if self.word.dynamic else self.word.value()
        if self.expect == "stdin":
            self.files.append(text)
        elif self.expect == "":
            self.words.append(self.word.value())
        self.expect = ""
        self.word = _Word()

    def finish_stage(self, *, piped: bool = False) -> None:
        self.finish_word()
        self.expect = ""
        argv = self.words
        if argv:
            self.stages.append(CommandStage(tuple(argv), piped))
        index = 0
        while index < len(argv):
            if _ASSIGNMENT.match(argv[index]):
                index += 1
                continue
            _names, offset = peel_command_wrappers(argv[index:])
            if offset == 0:
                break
            index += offset
        if index < len(argv):
            receiver = command_word(argv[index])
            self.found.extend(StdinFileRedirect(receiver, path) for path in self.files)
        self.words, self.files = [], []

    def read(self) -> "_Reader":
        command, index = self.command, 0
        while index < len(command):
            index = self.step(command, index)
        self.finish_stage()
        return self

    def step(self, command: str, index: int) -> int:
        char = command[index]
        if char in " \t":
            self.finish_word()
        elif char == "#" and not self.word.started:
            newline = command.find("\n", index)
            return len(command) if newline < 0 else newline
        elif char == "\\":
            if index + 1 < len(command):
                self.word.add(command[index + 1])
            return index + 2
        elif char == "'":
            close = command.find("'", index + 1)
            end = len(command) if close < 0 else close
            self.word.started = True
            self.word.text.extend(command[index + 1 : end])
            return end + 1
        elif char == '"':
            return self.double_quoted(command, index)
        elif char == "$" and command.startswith("$(", index):
            self.word.dynamic = self.word.started = True
            return _skip_substitution(command, index)
        elif char in "$`":
            self.word.dynamic = self.word.started = True
        elif char == "<":
            return self.input_redirect(command, index)
        elif char == ">":
            return self.output_redirect(command, index)
        elif char in _STAGE_ENDERS:
            return self.stage_end(command, index)
        else:
            self.word.add(char)
        return index + 1

    def double_quoted(self, command: str, index: int) -> int:
        self.word.started = True
        i = index + 1
        while i < len(command) and command[i] != '"':
            char = command[i]
            if char == "\\" and i + 1 < len(command):
                self.word.text.append(command[i + 1])
                i += 2
                continue
            if char == "$" and command.startswith("$(", i):
                self.word.dynamic = True
                i = _skip_substitution(command, i)
                continue
            if char in "$`":
                self.word.dynamic = True
            self.word.text.append(char)
            i += 1
        return i + 1

    def stage_end(self, command: str, index: int) -> int:
        char = command[index]
        if char == "&" and command.startswith("&>", index):
            self.finish_word()
            self.expect = ""
            return index + 1  # `&>` is a redirect: the `>` that follows reads its file
        piped = char == "|" and not command.startswith("||", index)
        self.finish_stage(piped=piped)
        width = 2 if command.startswith(("&&", "||", "|&"), index) else 1
        return index + width

    def descriptor(self) -> str | None:
        """The digits right before a redirect operator (`2<`), else None; they are consumed."""
        value = self.word.value()
        if self.word.started and value.isdigit() and not self.word.dynamic:
            self.word = _Word()
            return value
        self.finish_word()
        return None

    def input_redirect(self, command: str, index: int) -> int:
        fd = self.descriptor()
        if command.startswith("<<<", index) or command.startswith("<<", index):
            self.expect = "skip"
            return index + (3 if command.startswith("<<<", index) else 2)
        if command.startswith("<(", index):
            self.word.dynamic = self.word.started = True
            return _skip_substitution(command, index + 1)
        if command.startswith(("<&", "<>"), index):
            self.expect = "skip"
            return index + 2
        self.expect = "stdin" if fd in (None, "0") else "skip"
        return index + 1

    def output_redirect(self, command: str, index: int) -> int:
        self.descriptor()
        self.expect = "skip"
        width = 2 if command.startswith((">>", ">&", ">|"), index) else 1
        return index + width


def stdin_file_redirects(command: str) -> list[StdinFileRedirect]:
    """Every `< file` redirect in `command`, with the command word it feeds.

    Heredoc bodies must be removed first (they are not commands). A redirect on a
    stage with no command word feeds nothing and is not returned.
    """
    return _Reader(command).read().found


def command_stages(command: str) -> list[CommandStage]:
    """Every simple command of `command`, with its words and whether it is piped on.

    Heredoc bodies must be removed first. Words inside `$(...)` are not read.
    """
    return _Reader(command).read().stages


_ESCAPE: Final[re.Pattern[str]] = re.compile(
    r"\\(?:(?P<octal>0?[0-7]{1,3})|x(?P<hex>[0-9A-Fa-f]{1,2})"
    r"|u(?P<u4>[0-9A-Fa-f]{1,4})|U(?P<u8>[0-9A-Fa-f]{1,8})|(?P<char>.))",
    re.DOTALL,
)
_SIMPLE_ESCAPES: Final[dict[str, str]] = {
    "n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
    "e": "\x1b", "E": "\x1b", "\\": "\\", '"': '"', "'": "'",
}  # fmt: skip


def _decode_escape(match: re.Match[str]) -> str:
    try:
        for group, base in (("octal", 8), ("hex", 16), ("u4", 16), ("u8", 16)):
            digits = match.group(group)
            if digits is not None:
                return chr(int(digits, base) % 0x110000 if base != 8 else int(digits, 8) % 256)
    except ValueError:
        return match.group(0)
    char = match.group("char")
    return _SIMPLE_ESCAPES.get(char, match.group(0))


def interpret_escapes(text: str) -> str:
    """`text` as `printf` (and `echo -e`) print it: `\\n`, `\\t`, `\\\\`, octal and hex escapes decoded.

    `echo -e`'s `\\c` (stop printing) is not honoured: reading more is the safe side.
    """
    if "\\" not in text:
        return text
    return _ESCAPE.sub(_decode_escape, text)


def escape_interpreted_texts(command: str) -> list[str]:
    """The text each `printf` / `echo -e` of `command` that is piped on would print.

    One entry per such command: its arguments, escapes interpreted, joined with
    spaces; and each argument alone. A name hidden behind an escape
    (`printf 'cat id_\\162sa\\n' | ssh host`) is spelled out in these.
    """
    texts: list[str] = []
    for stage in command_stages(command):
        if not stage.piped or not stage.argv:
            continue
        name = command_word(stage.argv[0])
        args = list(stage.argv[1:])
        if name == "echo":
            flags = [a for a in args if re.fullmatch(r"-[neE]+", a)]
            if not any("e" in flag for flag in flags):
                continue
            args = [a for a in args if a not in flags]
        elif name != "printf":
            continue
        decoded = [interpret_escapes(a) for a in args]
        texts.extend(decoded)
        texts.append(" ".join(decoded))
    return [t for t in dict.fromkeys(texts) if t]
