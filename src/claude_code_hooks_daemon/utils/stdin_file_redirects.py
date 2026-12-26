"""Which command each `< file` redirect feeds, read from a Bash command's text.

A heredoc body is judged where it stands; a FILE redirected into an
interpreter (`bash -s < file`, `ssh host < file`) is the same program text,
held in a file. This module only finds the redirects: what the receiver does
with its stdin, and whether the file can be read, is the caller's call.
"""

import re
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.shell_segmentation import command_word, peel_command_wrappers

#: A leading `NAME=value` word: an assignment, not the command.
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
#: Characters that end a command when unquoted.
_STAGE_ENDERS: Final[frozenset[str]] = frozenset(";|&\n()")


class StdinFileRedirect(NamedTuple):
    """`receiver` (the command word's basename) reads stdin from `path`.

    `path` is None when the file is named by an expansion the text cannot resolve.
    `argv` is the receiver's own words (wrappers and assignments removed), so a
    caller can tell whether the receiver reads a program or data from stdin.
    """

    receiver: str
    path: str | None
    argv: tuple[str, ...] = ()
    wrapped: bool = False


class CommandStage(NamedTuple):
    """One simple command's words (quotes removed) and whether its output is piped on."""

    argv: tuple[str, ...]
    piped: bool


def _command_start(argv: list[str]) -> int:
    """The index of the command word in `argv`, past assignments and wrappers."""
    index = 0
    while index < len(argv):
        if _ASSIGNMENT.match(argv[index]):
            index += 1
            continue
        _names, offset = peel_command_wrappers(argv[index:])
        if offset == 0:
            break
        index += offset
    return index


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
        index = _command_start(argv)
        if index < len(argv):
            receiver = command_word(argv[index])
            own = tuple(argv[index:])
            wrapped = any(not _ASSIGNMENT.match(word) for word in argv[:index])
            self.found.extend(
                StdinFileRedirect(receiver, path, own, wrapped) for path in self.files
            )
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


_SHELL_NAME: Final[re.Pattern[str]] = re.compile(r"(?:ba|da|z|k|a|c|tc|fi)?sh")
_SHELL_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}
)
_INTERPRETER_NAME: Final[re.Pattern[str]] = re.compile(
    r"(?P<family>python|pypy|node|nodejs|ruby|perl|php)[0-9.]*"
)
#: Per interpreter family, the flags that give the program on the command line.
_CODE_FLAGS: Final[dict[str, frozenset[str]]] = {
    "python": frozenset({"-c", "-m"}),
    "pypy": frozenset({"-c", "-m"}),
    "node": frozenset({"-e", "-p"}),
    "nodejs": frozenset({"-e", "-p"}),
    "ruby": frozenset({"-e"}),
    "perl": frozenset({"-e", "-E"}),
    "php": frozenset({"-r", "-f"}),
}
#: Other commands that start or forward to a program reader.
_PROGRAM_READER_WORDS: Final[frozenset[str]] = frozenset(
    {"ssh", "su", "sudo", "doas", "eval", "source", "."}
)
#: Commands that run the program named after them.
_FORWARDERS: Final[frozenset[str]] = frozenset(
    {
        "xargs", "env", "nice", "time", "nohup", "timeout", "stdbuf",
        "ionice", "command", "exec", "watch", "setsid", "busybox",
    }
)  # fmt: skip
#: `ssh` options that take a value in the next word.
_SSH_VALUE_OPTIONS: Final[frozenset[str]] = frozenset("bcDEeFIiJLlmOopQRSWw")


#: Text holding more than one command: a separator, pipe, group, or substitution.
_COMPOUND_TEXT: Final[re.Pattern[str]] = re.compile(r"[;&|\n(){}`$]")


def _names_program_reader(word: str) -> bool:
    """Whether `word` names a shell, an interpreter, ssh, or a privilege-switching command."""
    name = command_word(word)
    return bool(
        _SHELL_NAME.fullmatch(name)
        or _INTERPRETER_NAME.fullmatch(name)
        or name in _PROGRAM_READER_WORDS
    )


def _is_plain_command_text(text: str) -> bool:
    """Whether command text (an ssh remote command, a `-c` body) is one plain data command.

    One command only: no separator, pipe, group, substitution or expansion, nothing
    that cannot be split, nothing empty, and no word naming a shell, interpreter,
    ssh, su, sudo or doas.
    """
    if _COMPOUND_TEXT.search(text):
        return False
    try:
        words = linear_shlex.split(text)
    except ValueError:
        return False
    return bool(words) and not any(_names_program_reader(word) for word in words)


def _shell_stdin_is_data(args: tuple[str, ...]) -> bool:
    """A shell with a script operand, or a `-c` body that is one plain command."""
    code = False
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            index += 1
            if index >= len(args):
                return False
            arg = args[index]
        elif arg in _SHELL_VALUE_OPTIONS:
            index += 2
            continue
        elif arg.startswith("--"):
            index += 1
            continue
        elif len(arg) > 1 and arg[0] in "-+" and arg[1:].isalpha():
            if arg[0] == "-" and "s" in arg:
                return False
            code = code or (arg[0] == "-" and "c" in arg)
            index += 1
            continue
        elif arg.startswith("-"):
            return False
        return _is_plain_command_text(arg) if code else bool(arg)
    return False


def _interpreter_stdin_is_data(family: str, args: tuple[str, ...]) -> bool:
    """An interpreter whose FIRST argument is a code flag with a body, or a script file."""
    if not args:
        return False
    first = args[0]
    if first in _CODE_FLAGS[family]:
        return len(args) > 1
    return bool(first) and not first.startswith("-")


def _ssh_stdin_is_data(args: tuple[str, ...]) -> bool:
    """`ssh host` followed directly by one plain remote command."""
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            index += 1
            break
        if not arg.startswith("-") or len(arg) == 1:
            break
        index += 2 if len(arg) == 2 and arg[1] in _SSH_VALUE_OPTIONS else 1
    if index >= len(args):
        return False
    remote = args[index + 1 :]  # args[index] is the host
    if not remote or not remote[0] or remote[0].startswith("-"):
        return False
    return _is_plain_command_text(" ".join(remote))


def stdin_is_judged(argv: tuple[str, ...], wrapped: bool = False) -> bool:
    """Whether a file fed to the command `argv` must be judged as program text.

    Judged for every shell, ssh or interpreter receiver, and for a forwarder
    (`xargs`, `env`, `time`, ...) that names one, EXCEPT the plain data shapes:
    a shell with a script operand, a shell `-c` body that is one plain command,
    an interpreter with a code flag first or a script file first, and ssh with
    one plain remote command right after the host. A receiver behind a wrapper
    is always judged. Anything not positively matched is judged.
    """
    start = _command_start(list(argv))
    if start >= len(argv):
        return False
    name = command_word(argv[start])
    args = argv[start + 1 :]
    interpreter = _INTERPRETER_NAME.fullmatch(name)
    if name == "ssh" or interpreter is not None or _SHELL_NAME.fullmatch(name):
        if wrapped:
            return True
        if name == "ssh":
            return not _ssh_stdin_is_data(args)
        if interpreter is not None:
            return not _interpreter_stdin_is_data(interpreter.group("family"), args)
        return not _shell_stdin_is_data(args)
    if name in _PROGRAM_READER_WORDS:
        return True
    return name in _FORWARDERS and any(_names_program_reader(word) for word in args)


#: A shell's one-letter options with which it reads no script file, or runs none of it.
_NO_SCRIPT_LETTERS: Final[frozenset[str]] = frozenset("csn")


class RunScript(NamedTuple):
    """A script file a command runs; `by_shell` when a shell is named to run it.

    `in_place` when the shell itself reads it (`source f`, `. f`), so a directory
    change in it stays in force after it.
    """

    path: str
    by_shell: bool
    in_place: bool = False


def run_scripts(command: str) -> list[RunScript]:
    """The files `command` runs as scripts: `bash f`, `source f`, `. f` and `./f`.

    Heredoc bodies must be removed first. A name looked up on PATH is not a file here.
    """
    found: list[RunScript] = []
    for stage in command_stages(command):
        argv = stage.argv[_command_start(list(stage.argv)) :]
        if not argv:
            continue
        name = command_word(argv[0])
        if name in ("source", "."):
            found.extend(RunScript(path, True, in_place=True) for path in argv[1:2])
        elif _SHELL_NAME.fullmatch(name):
            operand = _shell_script_operand(argv[1:])
            if operand is not None:
                found.append(RunScript(operand, True))
        elif "/" in argv[0]:
            found.append(RunScript(argv[0], False))
    return found


def _shell_script_operand(args: tuple[str, ...]) -> str | None:
    """The script file a shell given `args` runs, or None."""
    index = 0
    while index < len(args) and len(args[index]) > 1 and args[index][0] in "-+":
        arg = args[index]
        if arg == "--":
            index += 1
            break
        if not arg.startswith("--") and arg[0] == "-" and _NO_SCRIPT_LETTERS & set(arg[1:]):
            return None
        takes_value = arg in _SHELL_VALUE_OPTIONS or (arg[0] == "-" and arg.endswith("o"))
        index += 2 if takes_value else 1
    return args[index] if index < len(args) else None


def is_shell_script(text: str) -> bool:
    """Whether the first line of `text` names a shell to run it."""
    first = text.split("\n", 1)[0]
    if not first.startswith("#!"):
        return False
    return any(_SHELL_NAME.fullmatch(command_word(word)) for word in first[2:].split())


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
    # The pattern only admits valid digits, so `int` cannot fail here.
    for group, base in (("octal", 8), ("hex", 16), ("u4", 16), ("u8", 16)):
        digits = match.group(group)
        if digits is not None:
            return chr(int(digits, base) % 0x110000 if base != 8 else int(digits, 8) % 256)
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

    The receiver is not looked at: the text is decoded for ANY pipe, so
    `printf '<name escaped>\\n' | grep x` is judged like a plain mention.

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
