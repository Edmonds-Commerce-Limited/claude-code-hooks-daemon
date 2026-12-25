"""The one quoted command an ``ssh`` statement runs on another host (GitHub #842).

``ssh host 'PROGRAM'`` hands PROGRAM to exactly one shell, on the host. Judged as a command of its
own it is read as that shell reads it; inside the local command its quotes hide which words are
text. Only a statement that is nothing but this is split: no pipe, redirection or second statement
takes the output, and the local shell computes no part of the text.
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
#: The host's own shell is asked for nothing.
_NOTHING: Final = "true"
#: Outside the quoted text one of these is a second statement, a file or a substitution.
_LOCAL_SHELL: Final = frozenset(";|&<>()`$#\n\\'\"")
#: In double quotes the local shell reads these.
_COMPUTED: Final = frozenset('$`\\!"')


def split_remote_command(command: str) -> tuple[str, str] | None:
    """``command`` with the remote text replaced by ``true``, and that text; None if not split."""
    command = command.strip()
    if _SSH not in command or command[-1:] not in ("'", '"'):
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
    if segment_command_word(local) != _SSH or not _names_only_a_host(words):
        return None
    return local + _NOTHING, text


def _names_only_a_host(words: list[str]) -> bool:
    """Whether the words after ``ssh`` are options and one host, with no option left open."""
    ssh = next((i for i, word in enumerate(words) if word.rsplit("/", 1)[-1] == _SSH), None)
    if ssh is None:
        return False
    hosts = 0
    takes_value = options_end = False
    for word in words[ssh + 1 :]:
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
