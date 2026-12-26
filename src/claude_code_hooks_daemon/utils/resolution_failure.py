"""A failure while working out where a command's words lead is never a silent allow.

Review 614b (Plan 00614): a ``cd`` to a name the filesystem refuses to stat made
``Path.is_dir()`` raise inside the directory walk, and the raise reached the
secret guard's catch-all, which allows the call with an advisory (Plan 00483 A1:
an internal error never denies). Every protected read in the same command then
went unjudged. The functions that PLACE a command's words -- the directories it
moves through, where a link leads, what a glob reaches -- are wrapped in
:func:`fails_closed`, so a raise there surfaces as :class:`ResolutionFailedError`.
The secret guard then judges the command's other words and statements, and warns with
the cause where none of them is a finding (GitHub #1075, the owner's rule: it warns, and
never fails closed, on what it could not judge). Any other caller denies.

The scan's own limits are not failures of placement and pass through unchanged:
a deadline (``TimeoutError``) and an expansion cap
(:class:`~claude_code_hooks_daemon.utils.shell_expansion.TooManyToEnumerateError`)
keep their advisory routes.
"""

from __future__ import annotations

import functools
import itertools
from collections.abc import Callable, Sequence
from typing import ParamSpec, TypeVar

from claude_code_hooks_daemon.utils.shell_expansion import TooManyToEnumerateError

_Params = ParamSpec("_Params")
_Result = TypeVar("_Result")


class ResolutionFailedError(Exception):
    """Where a command's words lead could not be worked out; never a silent allow."""


class PlacementRaisedError(ResolutionFailedError):
    """An unexpected exception in a function that places words (:func:`fails_closed`).

    GitHub #1189: a fault of the guard. Every other :class:`ResolutionFailedError` is a
    limit it knows, whose text says what could not be placed.
    """


class IncompleteScanError(ResolutionFailedError):
    """A scan a placement depends on stopped before it finished.

    Independent review of Plan 00614 (D1, D2): a scan that stops early is not
    evidence that what it did not reach is harmless, so it is never allowed in silence.
    """


class IncompleteScanWithCauseError(IncompleteScanError):
    """An :class:`IncompleteScanError` whose scan says why it stopped (its budget or the tree).

    GitHub #958, #965 and the owner's rule for the secret guard: it warns, and never
    fails closed, on what it could not judge, so the guard allows with an
    advisory naming ``why``. A caller that only knows the base class still denies.
    """

    def __init__(self, detail: str, why: str) -> None:
        super().__init__(detail)
        self.why = why


class LinkUnresolvedError(ResolutionFailedError):
    """A word that may pass through a link could not be resolved through it.

    GitHub #394: a subclass so the guard can say the path could not be followed
    through a link, rather than claim a protected pattern matched it. ``token``
    is the word, so the guard can point at it.
    """

    def __init__(self, token: str, detail: str) -> None:
        super().__init__(detail)
        self.token = token


class UncertainReadRootError(ResolutionFailedError):
    """A recursive read whose root, or starting directory, cannot be placed with certainty.

    Raised for a root whose quoting or expansion hides a glob or a ``..``, an
    extended glob root, and a nested shell that may read startup files before
    its body runs. ``token`` is the word, so the guard can say what it could not place.
    """

    def __init__(self, token: str, detail: str) -> None:
        super().__init__(detail)
        self.token = token


class UncertainProgramOperandError(UncertainReadRootError):
    """An operand handed to a script or program run whose shape the guard cannot model.

    Only a caller that judges those operands meets it, and it is raised to that
    caller past the statements around it, never set aside as a doubt.
    """


class ShellPlacedRootError(UncertainReadRootError):
    """A root that holds an expansion, so only the running shell can place it (GitHub #988).

    A subclass, so every caller that treats an uncertain root alike still does; the
    quarantine guard takes a program operand of this kind as a doubt to warn on. An
    extended glob, a dot glob that can match ``..`` or a tilde after HOME is reassigned
    is a shape the guard cannot model, and stays a plain :class:`UncertainReadRootError`.
    """


class ReadRootDeadlineError(UncertainReadRootError):
    """The recursive-read search ran out of its own time before every root was placed.

    A subclass, so a caller that treats every uncertain root alike still does;
    the secret guard takes it as its deadline route (Plan 00664 2a, RR-10a),
    where a literal protected path is still denied and anything else warns.
    """


class UnscannedWordError(LinkUnresolvedError):
    """A relative word read after a move the guard could not place.

    GitHub #406. The link scan the move needed stopped before it finished, so
    ``token`` may lie on a link the scan never reached. A subclass of
    :class:`LinkUnresolvedError` so a later real match is still reported by its
    class, with ``token`` named so the caller knows which word to rewrite.
    """


class UnscannedWithCauseError(UnscannedWordError):
    """An :class:`UnscannedWordError` whose link scan says why it stopped.

    GitHub #958, #965 and the owner's rule for the secret guard: it warns, and never
    fails closed, on what it could not judge. A scan that ran out of its cap or its
    deadline, or met a directory it cannot list, is such a case, so the guard allows
    the command with an advisory naming ``token`` and ``why``. A caller that only knows
    :class:`UnscannedWordError` still denies.
    """

    def __init__(self, token: str, detail: str, why: str) -> None:
        super().__init__(token, detail)
        self.why = why


class ComputedGroupError(UnscannedWithCauseError):
    """A quoted value holds an extended-glob group whose text is computed (GitHub #1133).

    Nothing expands the value, so the guard warns that it cannot tell what the group spells.
    """


class ProcessViewRefusedError(ResolutionFailedError):
    """A word leads through the calling process's own view (see :data:`_PROCESS_VIEWS`).

    A subclass so the Bash mention scan can tell this refusal from every other
    placement failure and judge it as a mention, in the positions a protected
    name is judged (release review F2). Everywhere else it is a plain
    :class:`ResolutionFailedError`.
    """


#: Raised on purpose by the scan, and judged by their own routes.
_PASSED_THROUGH: tuple[type[BaseException], ...] = (
    TimeoutError,
    TooManyToEnumerateError,
    ResolutionFailedError,
)


#: Adjacent components that name the CALLING process's own view (ledger N668):
#: resolved by the daemon they lead through the daemon's cwd and descriptors,
#: not the shell's, so a word through one cannot be placed.
_PROCESS_VIEWS: frozenset[tuple[str, str]] = frozenset(
    {("proc", "self"), ("proc", "thread-self"), ("dev", "fd")}
)


#: Plain files directly under ``/proc/self`` (and ``thread-self``) that hold no
#: link onward, so naming one places nothing outside it. An allowlist, not a
#: denylist of ``cwd``/``root``/``fd``/...: a link entry a kernel adds later
#: stays unplaceable. ``/dev/fd`` has no such file; every entry is a descriptor.
_PLAIN_PROCESS_FILES: frozenset[str] = frozenset(
    {
        "cgroup",
        "cmdline",
        "comm",
        "gid_map",
        "io",
        "limits",
        "loginuid",
        "maps",
        "mountinfo",
        "mounts",
        "mountstats",
        "oom_score",
        "oom_score_adj",
        "sched",
        "schedstat",
        "sessionid",
        "setgroups",
        "smaps",
        "smaps_rollup",
        "stat",
        "statm",
        "status",
        "uid_map",
        "wchan",
    }
)


def _is_plain_process_file(parts: list[str], view_end: int) -> bool:
    """Whether the ``/proc`` view ending at ``parts[view_end]`` is followed by one plain file and no more."""
    return (
        parts[view_end - 1] == "proc"
        and len(parts) == view_end + 2
        and parts[view_end + 1] in _PLAIN_PROCESS_FILES
    )


def refuse_process_view(path: str) -> None:
    """Raise :class:`ProcessViewRefusedError` when ``path`` passes through ``/proc/self`` and kin.

    ``//`` and ``.`` are collapsed; ``..`` is not, because after a link it
    climbs from where the link leads. ``path`` is the word as placed: a
    relative word is joined to its base first by the caller. The one exception
    is a single plain file directly under ``/proc/self`` (``status``,
    ``cgroup``...), which leads nowhere else; a path that only ENDS at the view
    (``/proc/self``) is still refused, since a later word may be placed under it.
    """
    parts = [part for part in path.split("/") if part not in ("", ".")]
    for index, pair in enumerate(itertools.pairwise(parts), start=1):
        if pair in _PROCESS_VIEWS and not _is_plain_process_file(parts, index):
            raise ProcessViewRefusedError(
                "a path through the calling process's own /proc view cannot be placed"
            )


def fail_closed_finding(patterns: Sequence[str], detail: str) -> tuple[str, str] | None:
    """The finding every guard returns for a :class:`ResolutionFailedError` (Plan 00623).

    One handler for the secret, quarantine and flaggable guards and payload
    capture: a placement that could not finish is reported against the first
    protected pattern, with ``detail`` naming what could not be placed. With no
    pattern nothing is protected, so there is nothing to find.
    """
    return (patterns[0], detail) if patterns else None


def fails_closed(function: Callable[_Params, _Result]) -> Callable[_Params, _Result]:
    """``function``, with any unexpected ``Exception`` re-raised as :class:`PlacementRaisedError`."""

    @functools.wraps(function)
    def wrapper(*args: _Params.args, **kwargs: _Params.kwargs) -> _Result:
        try:
            return function(*args, **kwargs)
        except _PASSED_THROUGH:
            raise
        except Exception as exc:
            raise PlacementRaisedError(
                f"{function.__qualname__} raised {type(exc).__name__}"
            ) from exc

    return wrapper
