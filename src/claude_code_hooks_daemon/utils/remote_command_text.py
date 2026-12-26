"""The one quoted command a statement hands to a shell it starts (GitHub #842, #1164).

``ssh host 'PROGRAM'`` hands PROGRAM to exactly one shell, on the host. So does an Ansible shell
call, and a shell script such as ``run.sh 'PROGRAM'`` that takes a command. Judged as a command of
its own the text is read as that shell reads it; inside the local command its quotes hide which
words are text. A text run on this machine is judged behind the statements before it, so in the
folder they lead to. The local shell must compute no part of the text, and what stands behind it may
take the output as text only: into a file, through a text filter or nowhere, never into a shell.
"""

import re
from itertools import pairwise
from typing import Final

from claude_code_hooks_daemon.utils.bash_flags import SPAN_SEPARATORS, split_statements
from claude_code_hooks_daemon.utils.named_file_reads import only_filters_text
from claude_code_hooks_daemon.utils.shell_segmentation import (
    segment_command_word,
    split_unquoted_spans,
)

_SSH: Final = "ssh"
#: ssh(1) option letters that take a value, and those that take none (OpenSSH).
_VALUE_LETTERS: Final = frozenset("BbcDEeFIiJLlmOoPpQRSWw")
_FLAG_LETTERS: Final = frozenset("46AaCfGgKkMNnqsTtVvXxYy")
_OPTIONS_END: Final = "--"
_SHELLS: Final = frozenset({"bash", "sh", "dash", "ksh", "zsh"})
#: Shell options that take no value and leave the next word the script.
_SHELL_FLAGS: Final = frozenset("efuvx")
_SCRIPT_SUFFIXES: Final = (".sh", ".bash")
_ANSIBLE: Final = "ansible"
_ANSIBLE_TEXT_OPTIONS: Final = (["-a"], ["--args"])
_ANSIBLE_MODULE_LONG: Final = "--module-name"
#: ansible(1) option letters that take no value, so another may follow in the same word.
_ANSIBLE_FLAG_LETTERS: Final = "bCDhKkov"
#: The collections a full module name may give for Ansible's own modules.
_ANSIBLE_COLLECTIONS: Final = re.compile(r"^ansible\.(?:builtin|legacy)\.")
#: Modules whose argument is a command line; without ``-m`` Ansible takes ``command``.
_ANSIBLE_COMMAND_MODULES: Final = frozenset({"shell", "command", "raw"})
#: The shell that would get the text is asked for nothing.
_NOTHING: Final = "true"
#: Outside the quoted text one of these is a second statement, a file or a substitution.
_LOCAL_SHELL: Final = frozenset(";|&<>()`$#\n\\'\"")
#: In double quotes the local shell reads these.
_COMPUTED: Final = frozenset('$`\\!"')
#: The plain words behind the quoted text, up to the first operator or redirection.
_FURTHER_WORDS: Final = re.compile(
    r"(?:[ \t]+(?!\d*[<>])[^\s;|&<>()`$#\\'\"]+)*(?=\s*$|[ \t]*(?:\d*[<>]|[;|&\n]))"
)
#: What ends a statement whatever its output was: no pipe.
_STATEMENT_END: Final = re.compile(r"&&|\|\||[;\n]")
#: An earlier statement holding one of these may change how the later text is read.
_EARLIER_COMPUTED: Final = frozenset("<()`$#\\'\"")
#: What may stand before a local program: assignments, and wrappers that change no folder.
_KEEPS_THE_FOLDER: Final = re.compile(
    r"(?:(?:\w+=\S*|(?:\S*/)?(?:env|ionice|nice|nohup|setsid|stdbuf|time|timeout)"
    r"(?: -[a-zA-BE-Z]\w*| \d[\d.]*[smhd]?)*)(?: |$))*"
)
#: A group or a compound statement that is still open where the text stands.
_OPEN: Final = re.compile(r"[{}]|(?<!\S)(?:if|while|until|for|case|select|then|else|elif|do)(?!\S)")
#: Texts split off one command; any further one stays where it is.
_MOST_TEXTS: Final = 8
_VARIABLE: Final = frozenset("$`")
_PIPE: Final = re.compile(r"\|(?!\|)")
#: A redirection holding one of these reads a file, or is a substitution.
_READS_OR_COMPUTES: Final = frozenset("<()`")
_WRITES: Final = re.compile(r">[>|]?\s*([^\s;|&<>]+)")
#: A shell, or a program that runs or opens what its input names.
_RUNS_TEXT: Final = re.compile(
    r"(?<![\w.-])(?:(?:ba|da|k|z)?sh|source|eval|exec|xargs|parallel)(?![\w.-])|^\.\s"
)


def split_remote_commands(command: str) -> tuple[str, ...] | None:
    """``command`` without the texts it hands to other shells, then each text; None without one."""
    texts: list[str] = []
    while len(texts) < _MOST_TEXTS and (sides := split_remote_command(command)) is not None:
        command, text = sides
        texts.append(text)
    return (command, *texts) if texts else None


def split_remote_command(command: str) -> tuple[str, str] | None:
    """``command`` with the handed text replaced by ``true``, and that text; None if not split."""
    command = command.strip()
    start = next((at for at, char in enumerate(command) if char in "'\""), 0)
    end = command.find(command[start : start + 1], start + 1)
    if end < 0 or not command[:start][-1:].isspace():
        return None
    before = max((sep.end() for sep in _STATEMENT_END.finditer(command, 0, start)), default=0)
    if not _EARLIER_COMPUTED.isdisjoint(command[:before]):
        return None
    local, text, behind = command[before:start], command[start + 1 : end], command[end + 1 :]
    if not _LOCAL_SHELL.isdisjoint(local) or (
        command[start] == '"' and not _COMPUTED.isdisjoint(text)
    ):
        return None
    further = _FURTHER_WORDS.match(behind)
    if further is None or not _takes_output_as_text(behind[further.end() :]):
        return None
    words = local.split()
    name = (segment_command_word(local) or "").rsplit("/", 1)[-1]
    at = next((i for i, word in enumerate(words) if word.rsplit("/", 1)[-1] == name), None)
    if at is None or words[0] == "{":
        return None
    if not _hands_text_to_a_shell(name, words[at + 1 :], further.group().split()):
        return None
    if name != _SSH:
        # Run on this machine, so in the folder the statements before it lead to.
        if not _KEEPS_THE_FOLDER.fullmatch(" ".join(words[:at])) or _OPEN.search(command[:before]):
            return None
        text = command[:before] + text
    return command[:start] + _NOTHING + behind, text


def _takes_output_as_text(rest: str) -> bool:
    """Whether ``rest``, what follows the statement's last word, runs no line of its output.

    The output may go to a file, through text filters, or be left alone. A later statement
    may read such a file, but neither run it nor hand anything to a shell.
    """
    first, *others = split_statements(_NOTHING + rest)
    spans = list(split_unquoted_spans(first, SPAN_SEPARATORS))
    pipeline = 1
    while pipeline < len(spans) and _PIPE.match(first, spans[pipeline - 1][1]):
        if not only_filters_text(first[slice(*spans[pipeline])].strip()):
            return False
        pipeline += 1
    output = first[: spans[pipeline - 1][1]]
    if not _READS_OR_COMPUTES.isdisjoint(output):
        return False
    written = {target.rsplit("/", 1)[-1] for target in _WRITES.findall(output)}
    later = [first[slice(*span)] for span in spans[pipeline:]] + [
        other[slice(*span)]
        for other in others
        for span in split_unquoted_spans(other, SPAN_SEPARATORS)
    ]
    return not any(_may_run_text(statement.strip(), written) for statement in later)


def _may_run_text(statement: str, written: set[str]) -> bool:
    """Whether ``statement`` starts a shell, or runs a file whose name is in ``written``."""
    typed = (statement.split() or [""])[0]
    run = {typed, segment_command_word(statement) or ""}
    return (
        _RUNS_TEXT.search(statement) is not None
        or not _VARIABLE.isdisjoint(typed)
        or not written.isdisjoint(word.rsplit("/", 1)[-1] for word in run)
    )


def _hands_text_to_a_shell(name: str, words: list[str], further: list[str]) -> bool:
    """Whether the program ``name``, given ``words``, takes the next word as a command line.

    ``further`` are the words behind that one. Only Ansible reads them as options of its own.
    """
    if further and not _asks_ansible_for_a_shell(words, further):
        return False
    if name == _SSH:
        return _names_only_a_host(words)
    if name == _ANSIBLE:
        return _asks_ansible_for_a_shell(words, further)
    if name in _SHELLS:
        script = next((word for word in words if not word.startswith("-")), None)
        flags = words[: words.index(script)] if script is not None else words
        return script is not None and all(_SHELL_FLAGS.issuperset(flag[1:]) for flag in flags)
    # A wrapper of any name that names such a module passes its words on to Ansible.
    return name.endswith(_SCRIPT_SUFFIXES) or (
        bool(_ansible_modules([*words, *further])) and _asks_ansible_for_a_shell(words, further)
    )


def _asks_ansible_for_a_shell(words: list[str], further: list[str]) -> bool:
    """Whether ``words`` end in Ansible's argument option, for a module that runs a command."""
    return words[-1:] in _ANSIBLE_TEXT_OPTIONS and _ANSIBLE_COMMAND_MODULES.issuperset(
        _ansible_modules([*words, *further])
    )


def _ansible_modules(words: list[str]) -> list[str]:
    """The last part of each module name given in ``words``, glued on or in the next word."""
    modules = []
    for word, following in pairwise(words):
        option, _, value = word.partition("=")
        if option != _ANSIBLE_MODULE_LONG:
            if not word.startswith("-") or word.startswith("--"):
                continue
            letters = word[1:].lstrip(_ANSIBLE_FLAG_LETTERS)
            if not letters.startswith("m"):
                continue
            value = letters[1:]
        modules.append(_ANSIBLE_COLLECTIONS.sub("", value or following))
    return modules


def _names_only_a_host(words: list[str]) -> bool:
    """Whether the words after ``ssh`` are options and one host, with no option left open."""
    hosts = 0
    takes_value = options_end = False
    for word in words:
        if takes_value:
            takes_value = False
        elif word == _OPTIONS_END:
            options_end = True
        elif options_end or not word.startswith("-"):
            hosts += 1
        else:
            letters = word[1:]
            flags = len(letters) - len(letters.lstrip("".join(_FLAG_LETTERS)))
            if flags < len(letters):
                if letters[flags] not in _VALUE_LETTERS:
                    return False
                takes_value = flags + 1 == len(letters)
    return hosts == 1 and not takes_value
