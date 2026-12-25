"""The one quoted command a statement hands to a shell it starts (GitHub #842, #1164).

``ssh host 'PROGRAM'`` hands PROGRAM to exactly one shell, on the host. So does an Ansible shell
call, and a shell script such as ``run.sh 'PROGRAM'`` that takes a command. Judged as a command of
its own the text is read as that shell reads it; inside the local command its quotes hide which
words are text. Only a statement that is nothing but this is split: no pipe, redirection or second
statement takes the output, and the local shell computes no part of the text.
"""

from typing import Final

from claude_code_hooks_daemon.utils.shell_segmentation import (
    segment_command_word,
    shell_word_spans,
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
_ANSIBLE_TEXT_OPTIONS: Final = frozenset({"-a", "--args"})
_ANSIBLE_MODULE_OPTIONS: Final = frozenset({"-m", "--module-name"})
#: Modules whose argument is a command line; without ``-m`` Ansible takes ``command``.
_ANSIBLE_COMMAND_MODULES: Final = frozenset({"shell", "command", "raw"})
#: The shell that would get the text is asked for nothing.
_NOTHING: Final = "true"
#: Outside the quoted text one of these is a second statement, a file or a substitution.
_LOCAL_SHELL: Final = frozenset(";|&<>()`$#\n\\'\"")
#: In double quotes the local shell reads these.
_COMPUTED: Final = frozenset('$`\\!"')


def split_remote_command(command: str) -> tuple[str, str] | None:
    """``command`` with the handed text replaced by ``true``, and that text; None if not split."""
    command = command.strip()
    if command[-1:] not in ("'", '"'):
        return None
    spans = shell_word_spans(command)
    if not spans or spans[-1][1] != len(command):
        return None
    start = spans[-1][0]
    quote, text = command[start], command[start + 1 : -1]
    local = command[:start]
    if quote not in "'\"" or start + 1 == len(command) or not _LOCAL_SHELL.isdisjoint(local):
        return None
    if quote in text or (quote == '"' and not _COMPUTED.isdisjoint(text)):
        return None
    words = [command[first:last] for first, last in spans[:-1]]
    name = (segment_command_word(local) or "").rsplit("/", 1)[-1]
    at = next((i for i, word in enumerate(words) if word.rsplit("/", 1)[-1] == name), None)
    if at is None or not _hands_text_to_a_shell(name, words[at + 1 :]):
        return None
    return local + _NOTHING, text


def _hands_text_to_a_shell(name: str, words: list[str]) -> bool:
    """Whether the program ``name``, given ``words``, takes the next word as a command line."""
    if name == _SSH:
        return _names_only_a_host(words)
    if name == _ANSIBLE:
        return _asks_ansible_for_a_shell(words)
    if name in _SHELLS:
        script = next((word for word in words if not word.startswith("-")), None)
        flags = words[: words.index(script)] if script is not None else words
        return script is not None and all(_SHELL_FLAGS.issuperset(flag[1:]) for flag in flags)
    return name.endswith(_SCRIPT_SUFFIXES)


def _asks_ansible_for_a_shell(words: list[str]) -> bool:
    """Whether ``words`` end in Ansible's argument option, for a module that runs a command."""
    if not words or words[-1] not in _ANSIBLE_TEXT_OPTIONS:
        return False
    modules = [
        words[i + 1] if word in _ANSIBLE_MODULE_OPTIONS else word
        for i, word in enumerate(words[:-1])
        if word.startswith(tuple(_ANSIBLE_MODULE_OPTIONS))
    ]
    return _ANSIBLE_COMMAND_MODULES.issuperset(modules)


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
