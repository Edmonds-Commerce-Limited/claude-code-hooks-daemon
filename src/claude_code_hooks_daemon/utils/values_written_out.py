"""The paths of a commit that a command keeps in plain variables, spelled out (GitHub #1231).

``P=docs/a.md; git commit -- "$P"`` names the same file as the command with the path in it.
:func:`with_paths_written_out` puts the path into the reading of the commit where each such variable
has one plain value on every path to its use, as ``literal_variable_values`` reads it. Where one
path of the commits stays unknown, all of them stay as they were read.

Only the paths change. Where the commit runs, what a ``git add`` in front of it stages, and an
option that stands in a variable are read as before, so a gate that asks for this judges no less
of them.

Known limits: a value set behind ``&&`` and a command with a here-document stay as they are.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Final

from claude_code_hooks_daemon.utils.git_commit_parsing import (
    CommitForm,
    CommitReading,
    is_shell_resolved,
    read_commit_form,
)
from claude_code_hooks_daemon.utils.literal_variable_values import literal_value_views

#: A quoted text; one with a backslash outside of it is read by nobody here. A double quote
#: that never closes takes the rest, so that no quote in the rest is tried again.
_QUOTED: Final = re.compile(r"""'[^']*'|"(?:[^"\\]|\\.)*+(?:"|\\?\Z)""", re.DOTALL)
_BLANK: Final = re.compile(r"\s")
#: What the shell reads inside double quotes.
_READ_INSIDE: Final = re.compile(r"[$`\\]")
#: A sign that no plain value holds. A command that holds it is left as it is.
_SIGN: Final = "\ue000"
#: Stands for a quoted text. Its blank keeps it from being taken for a plain value.
_STAND_IN: Final = re.compile(rf"'{_SIGN} (\d+)'")
#: ``export`` in front of values only changes what other programs see.
_EXPORTS: Final = re.compile(r"(?P<front>(?:\A|[;&\n])[ \t]*)export[ \t]+(?=[A-Za-z_]\w*=)")


def with_values_written_out(command: str) -> str:
    """``command`` with each variable written out that has one plain value wherever it is used."""
    if "$" not in command or _SIGN in command:
        return command
    texts: list[str] = []

    def stand_in(found: re.Match[str]) -> str:
        text = found[0]
        is_read = text.startswith('"') and _READ_INSIDE.search(text) is not None
        is_closed = text[-1] == text[0]
        if is_read or not is_closed or _BLANK.search(text) is None:
            return text
        texts.append(text)
        return f"'{_SIGN} {len(texts) - 1}'"

    # The words of a message are no commands that could change a value.
    plain = _EXPORTS.sub(lambda found: found["front"], _QUOTED.sub(stand_in, command))
    views = literal_value_views(plain)
    if len(views) != 1:
        return command
    return _STAND_IN.sub(lambda found: texts[int(found[1])], views[0])


def with_paths_written_out(reading: CommitReading, command: str) -> CommitReading:
    """``reading`` of ``command`` with its paths spelled out, if that is possible for all."""
    if not any("$" in path for path in reading.form.pathspecs):
        return reading
    spelled = read_commit_form(with_values_written_out(command))
    if len(spelled.runs) != len(reading.runs):
        return reading
    if any(map(is_shell_resolved, spelled.form.pathspecs)):
        return reading
    forms = [(reading.form, spelled.form)]
    forms += [(run.form, other.form) for run, other in zip(reading.runs, spelled.runs, strict=True)]
    if not all(_differ_in_paths_only(form, other) for form, other in forms):
        return reading
    runs = tuple(
        replace(run, form=other.form)
        for run, other in zip(reading.runs, spelled.runs, strict=True)
        if run.commits_all == other.commits_all
    )
    if len(runs) != len(reading.runs):
        return reading
    return replace(reading, form=spelled.form, runs=runs)


def _differ_in_paths_only(form: CommitForm, other: CommitForm) -> bool:
    """Whether the forms name as many paths and agree in all else, so no value was an option."""
    return len(form.pathspecs) == len(other.pathspecs) and replace(form, pathspecs=()) == replace(
        other, pathspecs=()
    )


__all__ = ["with_paths_written_out", "with_values_written_out"]
