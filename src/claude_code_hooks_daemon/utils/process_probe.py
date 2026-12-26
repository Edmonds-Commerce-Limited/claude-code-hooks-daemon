"""Classify the process probes in a Bash command, and whether they match themselves.

The Bash tool runs every command through ``bash -c "<command>"``, so the
pattern a command searches for is ALWAYS present in the searching shell's own
argv. A field report recorded the consequence::

    until ! pgrep -f "run_02" >/dev/null; do sleep 30; done

The job had finished hours earlier. ``pgrep -f`` matches against the full
command line of every process, and one of those processes is the very shell
running the loop — whose command line contains ``run_02``. The probe could
never return empty, so the wait could never end.

Three shapes share the defect:

* ``pgrep -f <literal>`` / ``pkill -f <literal>`` — the pattern is in the
  waiting shell's argv.
* ``ps … | grep <literal>`` — the ``grep`` process's own line appears in the
  ``ps`` output it is filtering.
* ``pgrep -f <literal> | xargs kill`` — the ``pkill`` outcome by another route.

**The test applied here is the tool's own semantics, not a pattern list.**
``pgrep -f`` matches an extended regular expression against a command line, so
this module asks exactly that question: does the pattern, read as a regex,
match the text of the probe's own command line? That single test explains every
documented remedy without enumerating them — ``[r]un_02`` no longer matches its
own spelling, ``run_0[3-9]`` never did, and ``pgrep -x`` compares the whole
line rather than searching within it.

The "probe's own command line" is the WHOLE ``bash -c`` argv, confirmed
against real ``pgrep``: a simple command that is not the tail of the script
(anything followed by ``|| …`` or ``; …``) is never exec-optimised away, so
its cmdline stays the full script text for as long as the shell runs. A
bracket-tricked probe can therefore still self-match through text the probe
never wrote itself — most often its OWN ``|| echo "no <name>"`` fallback,
which is exactly the shape this project's own diagnostics reach for. That is
a real hazard, not a false positive, so it stays denied; ``ProcessProbe``
distinguishes it as ``external_match`` so the message names what the bracket
trick cannot fix and why, rather than repeating advice already applied.

The same report records a second, compounding shape: the loop itself. A
``while``/``until`` whose condition is a process probe and whose body is only
``sleep`` has nothing that can stop it but the probe changing its answer, and
the Bash tool caps only FOREGROUND calls. :func:`classify_liveness_loops`
describes those separately, because a loop waiting on an ARTEFACT
(``until grep -q "PLAY RECAP" run.log``) is the recommended remedy and must
never be confused with the defect.

The report's FIRST waiter failed a third way, before the pattern was ever
involved::

    setsid nohup ./job.bash > run.log 2>&1 &
    until ! kill -0 $!; do sleep 15; done

``$!`` is the pid of ``setsid``, not of the job. ``setsid`` forks when it is
not already a process-group leader and its parent exits at once, so that pid
was gone in milliseconds and the waiter announced "finished" while the job was
in its fourth minute. :func:`classify_wrapper_pid_waits` reports that shape:
which wrapper stands between ``$!`` and the job, and whether the wrapper
outlives the job or abandons it.

Deliberately a classifier, not a shell parser. It reports; the handler decides.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Final

from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.command_evasion import normalise_line_continuations
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.shell_segmentation import (
    END_OF_OPTIONS,
    FLAG_PREFIX,
    LONE_DASH,
    peel_command_wrappers,
    strip_quoted_heredoc_bodies,
)

logger = logging.getLogger(__name__)


class ProbeKind(StrEnum):
    """Which flavour of process probe a command span carries."""

    PGREP = "pgrep"
    PKILL = "pkill"
    PS_GREP = "ps-grep"
    PS_PID = "ps-pid"
    KILL_PID = "kill-pid"


class ProbeVerdict(StrEnum):
    """Whether a probe can see the shell that is running it.

    ``UNRESOLVED`` is not a hedge between the other two: it means the pattern
    is built by expansion, so no static reading of the command can say what is
    searched for. A caller must never DENY on it.
    """

    SELF_MATCHING = "self-matching"
    UNRESOLVED = "unresolved"
    SAFE = "safe"


class WaitConstruct(StrEnum):
    """The construct a probe sits inside, when that construct waits on it.

    The distinction a caller cares about: a self-matching probe run ONCE gives
    a wrong answer, while the same probe inside one of these never terminates.
    """

    LOOP = "loop"
    WATCH = "watch"
    TIMEOUT = "timeout"


#: Highest-precedence construct first. A loop inside a ``timeout`` is reported
#: as a loop: the inner construct is the more specific truth about the probe.
_CONSTRUCT_PRECEDENCE: Final[tuple[WaitConstruct, ...]] = (
    WaitConstruct.LOOP,
    WaitConstruct.WATCH,
    WaitConstruct.TIMEOUT,
)


@dataclass(frozen=True, slots=True)
class ProcessProbe:
    """One classified process probe found in a Bash command.

    Attributes:
        kind: Which probe shape this is.
        text: The probe's own command text, as written.
        pattern: The pattern operand as bash would pass it (quotes removed),
            or None when the probe names a PID or carries no pattern.
        verdict: Whether the pattern can match the probing shell.
        signals: Whether a match is SIGNALLED rather than reported —
            ``pkill`` always, and ``pgrep … | xargs kill`` by another route.
            Recorded independently of the verdict so a caller can warn about
            an unresolvable pattern that would kill whatever it does match.
        wait_construct: The waiting construct the probe sits inside, if any.
        external_match: Set only when this probe is SELF_MATCHING for a
            reason the bracket trick cannot fix: the pattern's own literal
            spelling in THIS probe's text does not match, but some OTHER text
            in the command still spells it out unescaped — most often a
            companion ``|| echo "no <name>"`` fallback naming the same
            target. Holds the matched substring, so a caller can name it back
            rather than recommend a rewrite that has already been applied.
            ``None`` for every other verdict, and for the ordinary case where
            the probe's own text is what matches.
        rewrite: The WHOLE command exactly as typed — every flag, selector,
            pipeline stage, fallback and redirect kept — with only the
            offending pattern word of every self-matching probe
            bracket-tricked, and only once re-classifying that whole text has
            confirmed nothing in it self-matches any more. The same text for
            every self-matching probe in one command. ``None`` when no such
            faithful rewrite exists: a generic template would change what the
            command means (issue #491 had one drop a ``grep -v`` and a
            ``ps -g`` selection), so no suggestion beats a wrong one.
    """

    kind: ProbeKind
    text: str
    pattern: str | None
    verdict: ProbeVerdict
    signals: bool
    wait_construct: WaitConstruct | None
    external_match: str | None = None
    rewrite: str | None = None

    @property
    def is_self_matching(self) -> bool:
        """Whether this probe's pattern matches its own command line."""
        return self.verdict is ProbeVerdict.SELF_MATCHING

    @property
    def lethal(self) -> bool:
        """Whether acting on this probe's match would signal the caller itself."""
        return self.signals and self.is_self_matching

    @property
    def safe_rewrite(self) -> str | None:
        """The bracket-trick spelling of this probe, when a faithful one exists."""
        if not self.is_self_matching:
            return None
        return self.rewrite


def bracket_trick(pattern: str) -> str | None:
    """Rewrite ``pattern`` so it can no longer match its own spelling.

    ``run_02`` becomes ``[r]un_02``: as a regex it still matches ``run_02`` in
    any OTHER process's command line, but the probing shell's argv now contains
    ``[r]un_02``, which the regex does not match.

    Returns None when the rewrite is not safely mechanical — an empty pattern,
    one that already contains a bracket expression, or one whose first
    character is a regex metacharacter rather than a literal to hide.
    """
    if not pattern or "[" in pattern:
        return None
    first = pattern[0]
    if not (first.isalnum() or first == "_"):
        return None
    return f"[{first}]{pattern[1:]}"


@dataclass(frozen=True, slots=True)
class LivenessLoop:
    """One ``while``/``until`` loop, and whether it can ever stop.

    The incident's second failure mode. A loop whose CONDITION is a process
    probe and whose BODY is nothing but ``sleep`` has no way to stop except by
    the probe changing its answer — so when the probe is wrong, the loop is a
    silent, unbounded wait. The Bash tool caps a FOREGROUND call at ten
    minutes; a ``run_in_background`` call is capped only in unattended sessions
    (``-p``, Agent SDK, CI, cloud), which is where the reported night went.

    Attributes:
        keyword: ``while`` or ``until``.
        text: The loop as written, opener to ``done``.
        condition: The text between the keyword and ``do``.
        body: The text between ``do`` and ``done``.
        probes: The process probes in the CONDITION. Empty when the loop waits
            on something else — an artefact (``until grep -q MARKER log``),
            which is the remedy and must never be flagged.
        body_only_sleeps: Whether the body does nothing but idle.
        bounded: Whether something caps the iterations.
    """

    keyword: str
    text: str
    condition: str
    body: str
    probes: tuple[ProcessProbe, ...]
    body_only_sleeps: bool
    bounded: bool

    @property
    def is_unbounded_liveness_wait(self) -> bool:
        """Whether this loop waits on a process, idly, with nothing to stop it."""
        return bool(self.probes) and self.body_only_sleeps and not self.bounded


@dataclass(frozen=True, slots=True)
class WrapperPidWait:
    """One wait on ``$!`` whose pid belongs to a wrapper, not to the job.

    ``$!`` holds the pid of the last command the shell BACKGROUNDED. When that
    command is a wrapper — ``setsid``, ``nohup sh -c``, ``timeout``, ``env sh -c`` —
    the pid is the one the WRAPPER was given, and every question asked of it
    may be a question about the wrapper's lifetime rather than the job's.

    Attributes:
        wrapper: The wrapper that was handed the pid, as it is spoken about in
            a message (``setsid``, ``nohup sh -c``, ``timeout``, ``env sh -c``).
        detaching: Whether that wrapper's parent exits AT ONCE, leaving ``$!``
            naming a pid that is already gone. True for ``setsid``, which is
            the unambiguous case: the wait ends immediately and reports
            success. False for the rest, where whether the pid is handed on or
            kept turns on what the wrapper was asked to run — which the
            command text does not say, and which is why a caller must not deny
            on them.
        reference: How the pid is spelt at this site — ``$!``, or ``$pid``
            when it was captured into a variable first.
        site: The command text doing the waiting.
        job: The backgrounded command text, as written.
        wait_construct: The waiting construct the site sits inside, if any.
    """

    wrapper: str
    detaching: bool
    reference: str
    site: str
    job: str
    wait_construct: WaitConstruct | None


def classify_process_probes(command: str) -> tuple[ProcessProbe, ...]:
    """Classify every process probe in ``command``, in the order they appear.

    Args:
        command: The raw Bash command string, exactly as the tool received it.

    Returns:
        One :class:`ProcessProbe` per recognised probe. Empty when the command
        contains none — which includes prose that merely names one, since a
        quoted argument and a quoted-delimiter heredoc body are both data.
    """
    if not command.strip():
        return ()
    normalised, found = _found_in(command)
    rewrite = _whole_command_rewrite(normalised, found)
    return tuple(
        replace(item.probe, rewrite=rewrite) if item.probe.is_self_matching else item.probe
        for item in found
    )


def _found_in(command: str) -> tuple[str, list[_Found]]:
    """``command`` normalised, and every probe in it with its rewrite targets.

    Targets are placed only when the normalised text is still a faithful copy
    of what will run. Joining line continuations changes nothing bash sees,
    but a quoted heredoc body blanked by normalisation would be lost from a
    rewrite of the whole command, so such a command offers none.
    """
    joined = normalise_line_continuations(command)
    normalised = strip_quoted_heredoc_bodies(joined)
    base = 0 if normalised == joined else None
    return normalised, list(_analyse(normalised, subject=normalised, inherited=None, base=base))


def classify_liveness_loops(command: str) -> tuple[LivenessLoop, ...]:
    """Describe every ``while``/``until`` loop in ``command``.

    A loop written inside a quoted ``bash -c`` script is deliberately NOT
    reported. That is not a gap being tolerated, it is the answer: the shapes
    that hide a loop in a quoted argument are the ones that BOUND it
    (``timeout 3600 bash -c '…'``), so reporting them would advise against the
    fix. Probes inside such a script are still classified — see
    :func:`classify_process_probes`, which does recurse.

    Args:
        command: The raw Bash command string.

    Returns:
        One :class:`LivenessLoop` per loop, in the order they appear.
    """
    if not command.strip():
        return ()
    normalised = _normalise(command)
    words = _scan_words(normalised)
    return tuple(_describe_loop(structure, normalised) for structure in _loop_structures(words))


def classify_wrapper_pid_waits(command: str) -> tuple[WrapperPidWait, ...]:
    """Report every wait on a ``$!`` that names a wrapper rather than the job.

    Nothing is reported unless the SAME command both backgrounds a job behind a
    forking wrapper and then asks about ``$!``. A command that only does one of
    those two things is not judged: ``$!`` inherited from an earlier Bash call
    is meaningless anyway, and a backgrounded job nobody waits on has no bug.

    Args:
        command: The raw Bash command string.

    Returns:
        One :class:`WrapperPidWait` per waiting site, in the order they appear.
    """
    if not command.strip():
        return ()
    normalised = _normalise(command)
    words = _scan_words(normalised)
    jobs = _background_jobs(words, normalised)
    if not jobs:
        return ()
    return tuple(_wrapper_pid_waits(words, normalised, jobs))


def _normalise(command: str) -> str:
    """Join line continuations and blank literal heredoc bodies, once."""
    return strip_quoted_heredoc_bodies(normalise_line_continuations(command))


# --------------------------------------------------------------------------
# Lexing
# --------------------------------------------------------------------------

_SINGLE_QUOTE: Final = "'"
_DOUBLE_QUOTE: Final = '"'
_ESCAPE: Final = "\\"

#: Operators that end a word wherever they appear, longest first so ``&&`` is
#: never read as two ``&``. ``{`` and ``}`` are absent deliberately: bash treats
#: them as reserved words only when they stand alone, and splitting them inline
#: would cut ``xargs -I{}`` in half.
_OPERATORS: Final[tuple[str, ...]] = ("&&", "||", ";;", ";", "|", "&", "\n", "(", ")")

#: A redirection, matched BEFORE the operator table so ``2>&1`` stays one word
#: instead of being split on its ``&``.
_REDIRECT: Final[re.Pattern[str]] = re.compile(r"\d*(?:&>>|&>|>>|>&|<&|>\||>|<)")

#: A leading ``VAR=value`` assignment, which prefixes a command without being it.
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"^\w+=")

#: Words after which the NEXT word names a command. The loop keywords are here
#: too, which is what makes ``until ! pgrep …`` resolve to ``pgrep``.
_COMMAND_POSITION_MARKERS: Final[frozenset[str]] = frozenset(
    {
        "&&",
        "||",
        ";",
        ";;",
        "|",
        "&",
        "\n",
        "(",
        ")",
        "{",
        "}",
        "!",
        "if",
        "then",
        "elif",
        "else",
        "fi",
        "while",
        "until",
        "for",
        "in",
        "do",
        "done",
        "case",
        "esac",
        "time",
    }
)

#: Separators that end a statement, used to bound a ``watch``/``timeout`` region.
_STATEMENT_SEPARATORS: Final[frozenset[str]] = frozenset({"&&", "||", ";", ";;", "&", "\n"})

_PIPE: Final = "|"
_LOOP_OPENERS: Final[frozenset[str]] = frozenset({"while", "until", "for"})

#: The loops whose iteration count is decided by a CONDITION rather than by a
#: fixed list, so they are the ones that can spin for ever.
_CONDITIONAL_LOOP_OPENERS: Final[frozenset[str]] = frozenset({"while", "until"})
_LOOP_CLOSER: Final = "done"


@dataclass(frozen=True, slots=True)
class _Word:
    """One lexed word, with the offsets that place it inside a wait region."""

    start: int
    end: int
    text: str


def _scan_words(text: str) -> list[_Word]:
    """Split ``text`` into quote-aware words, operators kept as words of their own."""
    words: list[_Word] = []
    buffer: list[str] = []
    start = 0
    in_single = False
    in_double = False
    index = 0

    def flush(end: int) -> None:
        if buffer:
            words.append(_Word(start, end, "".join(buffer)))
            buffer.clear()

    while index < len(text):
        char = text[index]
        if char == _ESCAPE and not in_single:
            if not buffer:
                start = index
            buffer.append(char)
            index += 1
            if index < len(text):
                buffer.append(text[index])
                index += 1
            continue
        if char == _SINGLE_QUOTE and not in_double:
            in_single = not in_single
        elif char == _DOUBLE_QUOTE and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if char.isspace() and char != "\n":
                flush(index)
                index += 1
                continue
            redirect = _REDIRECT.match(text, index)
            if redirect is not None:
                if not buffer:
                    start = index
                buffer.append(redirect.group(0))
                index = redirect.end()
                continue
            operator = next((op for op in _OPERATORS if text.startswith(op, index)), None)
            if operator is not None:
                flush(index)
                words.append(_Word(index, index + len(operator), operator))
                index += len(operator)
                continue
        if not buffer:
            start = index
        buffer.append(char)
        index += 1

    flush(len(text))
    return words


# --------------------------------------------------------------------------
# Wait regions
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Region:
    """A span of the command inside which a probe is being waited on."""

    start: int
    end: int
    construct: WaitConstruct


#: Wrappers that make the command they run a WAIT rather than a one-shot. Which
#: words ARE wrappers, and how to skip their flags, is the shared
#: ``shell_segmentation.COMMAND_WRAPPERS`` table; this module adds only the
#: waiting meaning two of them carry.
_WAIT_WRAPPERS: Final[dict[str, WaitConstruct]] = {
    "watch": WaitConstruct.WATCH,
    "timeout": WaitConstruct.TIMEOUT,
}


def _wait_regions(words: list[_Word], end: int) -> list[_Region]:
    """Locate every region of the command that waits on what it contains."""
    regions: list[_Region] = []
    open_loops: list[int] = []
    at_command_position = True

    for position, word in enumerate(words):
        # `done` closes a loop only in COMMAND position. As an ARGUMENT it is
        # an ordinary word, and `grep -q done run.log` inside a wait loop is
        # exactly the artefact-polling shape the report recommends — closing
        # the loop there would lose the loop that is actually open.
        if at_command_position and word.text == _LOOP_CLOSER and open_loops:
            regions.append(_Region(open_loops.pop(), word.end, WaitConstruct.LOOP))
        elif at_command_position and word.text in _LOOP_OPENERS:
            open_loops.append(word.start)
        elif at_command_position and word.text in _WAIT_WRAPPERS:
            regions.append(
                _Region(word.start, _statement_end(words, position, end), _WAIT_WRAPPERS[word.text])
            )
        at_command_position = word.text in _COMMAND_POSITION_MARKERS

    # An opener with no `done` is a syntax error, so the command cannot run as
    # written. Reporting the loop anyway is the reading that survives the
    # author fixing their typo.
    regions.extend(_Region(start, end, WaitConstruct.LOOP) for start in open_loops)
    return regions


def _statement_end(words: list[_Word], position: int, end: int) -> int:
    """Offset at which the statement starting at ``position`` ends."""
    for word in words[position + 1 :]:
        if word.text in _STATEMENT_SEPARATORS:
            return word.start
    return end


_LOOP_BODY_OPENER: Final = "do"

#: Commands a loop body may run while still counting as "doing nothing but
#: waiting". A body that acts on anything is not an idle spin, however long it
#: sleeps, so it is out of scope for the unbounded-wait advisory.
_IDLE_BODY_COMMANDS: Final[frozenset[str]] = frozenset(
    {"sleep", "echo", "printf", "date", "true", ":"}
)
_SLEEP: Final = "sleep"

#: Text that proves the author already bounded the loop themselves. An
#: arithmetic expansion is the counter idiom (``i=$((i+1))``) and a numeric
#: test is the cap that reads it, so either one stands the advisory down.
_COUNTER_MARKERS: Final[tuple[str, ...]] = ("((", "-lt", "-le", "-gt", "-ge")


@dataclass(frozen=True, slots=True)
class _LoopStructure:
    """The three word ranges a shell loop is made of."""

    keyword: _Word
    condition: list[_Word]
    body: list[_Word]
    end: int


def _loop_structures(words: list[_Word]) -> list[_LoopStructure]:
    """Locate each ``while``/``until`` loop's condition and body word ranges.

    ``for`` is deliberately excluded: its "condition" is a fixed list, so it
    iterates a known number of times and cannot be an unbounded wait.
    """
    structures: list[_LoopStructure] = []
    stack: list[list[int]] = []
    at_command_position = True

    for position, word in enumerate(words):
        if at_command_position and word.text == _LOOP_CLOSER and stack:
            opener, body_start = stack.pop()
            if body_start >= 0:
                structures.append(
                    _LoopStructure(
                        keyword=words[opener],
                        condition=words[opener + 1 : body_start],
                        body=words[body_start + 1 : position],
                        end=word.end,
                    )
                )
        elif at_command_position and word.text in _CONDITIONAL_LOOP_OPENERS:
            stack.append([position, -1])
        elif word.text == _LOOP_BODY_OPENER and stack and stack[-1][1] < 0:
            stack[-1][1] = position
        at_command_position = word.text in _COMMAND_POSITION_MARKERS

    return structures


def _describe_loop(structure: _LoopStructure, text: str) -> LivenessLoop:
    """Classify one loop: what it waits on, and whether anything caps it."""
    condition = _slice(text, _trim_separators(structure.condition))
    body = _slice(text, _trim_separators(structure.body))
    return LivenessLoop(
        keyword=structure.keyword.text,
        text=text[structure.keyword.start : structure.end],
        condition=condition,
        body=body,
        probes=tuple(
            item.probe for item in _analyse(condition, subject=text, inherited=None, base=None)
        ),
        body_only_sleeps=_body_only_sleeps(body),
        bounded=any(marker in condition or marker in body for marker in _COUNTER_MARKERS),
    )


def _slice(text: str, words: list[_Word]) -> str:
    """The source text spanned by ``words``."""
    return text[words[0].start : words[-1].end] if words else ""


def _trim_separators(words: list[_Word]) -> list[_Word]:
    """Drop the statement separators bracketing a condition or body.

    The ``;`` before ``done`` belongs to the loop's syntax, not to its body,
    and leaving it in makes the reported text read as an unfinished command.
    """
    start = 0
    end = len(words)
    while start < end and words[start].text in _STATEMENT_SEPARATORS:
        start += 1
    while end > start and words[end - 1].text in _STATEMENT_SEPARATORS:
        end -= 1
    return words[start:end]


def _body_only_sleeps(body: str) -> bool:
    """Whether every command in ``body`` idles, and at least one sleeps."""
    names = [_basename(span.words[0].text) for span in _spans(_scan_words(body)) if span.words]
    return bool(names) and _SLEEP in names and all(name in _IDLE_BODY_COMMANDS for name in names)


def _construct_at(regions: list[_Region], offset: int) -> WaitConstruct | None:
    """The highest-precedence wait construct enclosing ``offset``."""
    enclosing = {region.construct for region in regions if region.start <= offset < region.end}
    return next(
        (construct for construct in _CONSTRUCT_PRECEDENCE if construct in enclosing),
        None,
    )


# --------------------------------------------------------------------------
# Spans
# --------------------------------------------------------------------------


@dataclass(slots=True)
class _Span:
    """One simple command: its words, and which pipeline it belongs to."""

    words: list[_Word] = field(default_factory=list)
    pipeline: int = 0
    start: int = 0


def _spans(words: list[_Word]) -> list[_Span]:
    """Group ``words`` into simple commands, tracking pipeline membership."""
    spans: list[_Span] = []
    current: _Span | None = None
    pipeline = 0

    for word in words:
        if word.text == _PIPE:
            current = None
            continue
        if word.text in _COMMAND_POSITION_MARKERS:
            current = None
            pipeline += 1
            continue
        if current is None:
            current = _Span(words=[word], pipeline=pipeline, start=word.start)
            spans.append(current)
        else:
            current.words.append(word)

    return spans


# --------------------------------------------------------------------------
# Command resolution
# --------------------------------------------------------------------------

_INTERPRETERS: Final[frozenset[str]] = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
_INTERPRETER_SCRIPT_FLAG: Final = "-c"
#: As a parsed option, so ``bash -lc '…'`` is read as a script too.
_INTERPRETER_SCRIPT_FLAGS: Final[frozenset[str]] = frozenset({_INTERPRETER_SCRIPT_FLAG})

_GREP_FAMILY: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep", "ugrep"})
_KILLERS: Final[frozenset[str]] = frozenset({"kill", "pkill", "killall"})
_XARGS: Final = "xargs"

_PS: Final = "ps"
_KILL: Final = "kill"
_PGREP: Final = "pgrep"
_PKILL: Final = "pkill"


@dataclass(frozen=True, slots=True)
class _OptionSpec:
    """Which of one command's options take a value, so that value is not an operand.

    Per command, because the tools disagree: ``-s`` is a session selector to
    ``pgrep`` and ``ps`` but a flag-only "suppress errors" to ``grep``, and
    ``-F`` is ``pgrep``'s pidfile but ``grep``'s fixed-string switch. Reading
    grep through pgrep's table made ``grep -s name`` swallow its own pattern.
    """

    long_values: frozenset[str]
    short_values: frozenset[str]


#: The default for commands with no table of their own.
_DEFAULT_OPTIONS: Final = _OptionSpec(
    long_values=frozenset(
        {
            "--delimiter",
            "--pgroup",
            "--group",
            "--parent",
            "--session",
            "--terminal",
            "--euid",
            "--uid",
            "--pidfile",
            "--signal",
            "--ns",
            "--nslist",
        }
    ),
    short_values=frozenset("dgGPstuUF"),
)

#: `pgrep`/`pkill`. Missing one would read a uid or a terminal name as the pattern.
#: Not the default: ``-r`` takes no value in ``xargs -r kill``.
_PGREP_OPTIONS: Final = _OptionSpec(
    long_values=_DEFAULT_OPTIONS.long_values | {"--older", "--runstates", "--cgroup", "--queue"},
    short_values=_DEFAULT_OPTIONS.short_values | frozenset("Orq"),
)

#: GNU grep. ``-e``/``-f`` carry the PATTERN, which then is not an operand.
_GREP_OPTIONS: Final = _OptionSpec(
    long_values=frozenset(
        {
            "--regexp",
            "--file",
            "--max-count",
            "--after-context",
            "--before-context",
            "--context",
            "--directories",
            "--devices",
            "--label",
            "--include",
            "--exclude",
            "--exclude-from",
            "--exclude-dir",
            "--group-separator",
        }
    ),
    short_values=frozenset("efmABCdD"),
)

#: procps-ng ``ps`` (``ps --help all``).
_PS_OPTIONS: Final = _OptionSpec(
    long_values=frozenset(
        {
            "--pid",
            "--ppid",
            "--quick-pid",
            "--sid",
            "--group",
            "--Group",
            "--user",
            "--User",
            "--tty",
            "--format",
            "--sort",
            "--cols",
            "--columns",
            "--width",
            "--rows",
            "--lines",
        }
    ),
    short_values=frozenset("CDGOgopqstuU"),
)

#: ``bash -o pipefail -c '…'``: the option value is not the script.
_INTERPRETER_OPTIONS: Final = _OptionSpec(
    long_values=frozenset({"--rcfile", "--init-file"}),
    short_values=frozenset("oO"),
)

#: Each command's own grammar.
_OPTION_SPECS: Final[dict[str, _OptionSpec]] = {
    **dict.fromkeys(_GREP_FAMILY, _GREP_OPTIONS),
    **dict.fromkeys(_INTERPRETERS, _INTERPRETER_OPTIONS),
    **dict.fromkeys((_PGREP, _PKILL), _PGREP_OPTIONS),
    _PS: _PS_OPTIONS,
}

_FULL_MATCH_FLAGS: Final[frozenset[str]] = frozenset({"-f", "--full"})
_EXACT_FLAGS: Final[frozenset[str]] = frozenset({"-x", "--exact"})

_GREP_INVERT_SHORT: Final = "-v"
_GREP_INVERT_LONG: Final = "--invert-match"
#: The shortest prefix of ``--invert-match`` GNU getopt accepts: ``--in`` is
#: shared with ``--include`` and ``--initial-tab``.
_GREP_INVERT_MIN_PREFIX: Final = len("--inv")


def _is_invert_option(name: str) -> bool:
    """Whether a parsed grep option is ``-v`` or an accepted spelling of ``--invert-match``."""
    if name == _GREP_INVERT_SHORT:
        return True
    return len(name) >= _GREP_INVERT_MIN_PREFIX and _GREP_INVERT_LONG.startswith(name)


#: Regex anchors. An anchored exclusion depends on where ``ps`` starts a line.
_ANCHORS: Final[frozenset[str]] = frozenset("^$")
_GREP_EXPLICIT_PATTERN: Final[frozenset[str]] = frozenset({"-e", "--regexp"})
_GREP_PATTERN_FILE: Final[frozenset[str]] = frozenset({"-f", "--file"})
_GREP_FIXED: Final[frozenset[str]] = frozenset({"-F", "--fixed-strings"})
_GREP_IGNORE_CASE: Final[frozenset[str]] = frozenset({"-i", "-y", "--ignore-case"})
_GREP_WORD: Final[frozenset[str]] = frozenset({"-w", "--word-regexp"})
_GREP_LINE: Final[frozenset[str]] = frozenset({"-x", "--line-regexp"})
_FGREP: Final = "fgrep"

#: ``ps`` selectors that, given a literal NUMBER, cannot name this pipeline.
#: A ``ps`` carrying one with no grep stage is a pid probe in its own right.
#:
#: The processes a ``ps … | grep`` can wrongly find are the probing shell (whose
#: argv holds the whole command) and the pipeline stages (its children). All of
#: them are created FOR this Bash call, so their pids are fresh and no number
#: written into the command beforehand can be one of them: ``-p``/``-q``.
#:
#: ``-s`` and a numeric ``-g`` select by SESSION (procps reads a wholly numeric
#: ``-g`` list as sessions, otherwise as effective group names). The Bash tool
#: starts each command's shell as its own session and process-group leader
#: (observed: pid == pgid == sid for the ``bash -c`` shell), so that session id
#: is also fresh and a literal cannot name it. ``-g $$`` / ``-s $$`` DO name it,
#: which is why only a literal number qualifies — an expansion may be ``$$``.
#:
#: ASSUMPTION this whole exemption rests on: every Bash tool call runs in a
#: FRESH shell that leads its own session and process group. A harness that
#: kept one persistent shell across calls would give a literal from an earlier
#: call's ``$$`` the power to name this pipeline, and the exemption would then
#: be a false allow.
#:
#: Deliberately absent: ``--ppid`` — the shell's PARENT is a long-lived,
#: knowable process (``$PPID`` from any earlier call), so ``--ppid <that>``
#: lists the probing shell, whose argv holds the pattern. ``--group`` — despite
#: the shared help line it selects by effective group, which this shell shares.
_PS_NUMBER_SELECTORS: Final[frozenset[str]] = frozenset(
    {"-p", "--pid", "-q", "--quick-pid", "-g", "-s", "--sid"}
)

#: ``ps`` options that only shape the OUTPUT. Selection in procps is ADDITIVE,
#: so any option outside this set and the selectors above might widen the
#: listing back to the probing shell — an unknown option forfeits the exemption.
_PS_DISPLAY_ONLY: Final[frozenset[str]] = frozenset(
    {
        "-o",
        "-O",
        "--format",
        "-f",
        "-F",
        "-l",
        "-j",
        "-y",
        "-c",
        "-L",
        "-T",
        "-m",
        "-M",
        "-H",
        "-P",
        "-w",
        "-D",
        "--forest",
        "--width",
        "--cols",
        "--columns",
        "--rows",
        "--lines",
        "--headers",
        "--no-headers",
        "--no-heading",
        "--sort",
        "--context",
        "--cumulative",
        "--signames",
    }
)

#: ``ps`` invocations that print help or a version, never a process.
_PS_NO_LISTING: Final[frozenset[str]] = frozenset({"--help", "-V", "--version", "--info"})

#: A selector value naming processes or sessions by number only: ``4242``,
#: ``4242,4243`` or a quoted ``'4242 4243'``.
_NUMBER_LIST: Final[re.Pattern[str]] = re.compile(r"^\d+(?:[,\s]+\d+)*$")

_SIGNAL_ZERO: Final = "-0"

#: The shell variable that holds the current shell's own PID, so excluding it
#: is a self-exclusion however it is quoted.
_OWN_PID: Final = "$$"


#: Punctuation bash strips off the front of a command word while deciding what
#: command it names: grouping, substitution openers and the escape that
#: suppresses alias expansion. ``\pgrep``, ``(pgrep`` and ``"pgrep"`` all
#: invoke pgrep, so a guard comparing names has to compare what bash resolves.
#: Same rule as ``shell_segmentation._command_word``.
_WORD_GROUPING_PREFIXES: Final = "(){}`\\$"


def _basename(text: str) -> str:
    """The command name bash resolves ``text`` to, quoting and path removed."""
    unquoted = text.replace(_DOUBLE_QUOTE, "").replace(_SINGLE_QUOTE, "")
    return unquoted.lstrip(_WORD_GROUPING_PREFIXES).rsplit("/", 1)[-1]


def _is_quoted_script(text: str) -> bool:
    """Whether ``text`` is a quoted string holding a command rather than a word."""
    if len(text) < 3 or text[0] not in (_SINGLE_QUOTE, _DOUBLE_QUOTE):
        return False
    return text[-1] == text[0] and any(char.isspace() for char in text[1:-1])


def _unquote(text: str) -> str:
    """The value bash would pass, with quoting removed."""
    try:
        parsed = linear_shlex.split(text)
    except ValueError:
        return text.replace(_DOUBLE_QUOTE, "").replace(_SINGLE_QUOTE, "")
    return parsed[0] if parsed else ""


def _is_expanded(raw: str) -> bool:
    """Whether bash would build this word by expansion rather than pass it as-is."""
    if len(raw) >= 2 and raw.startswith(_SINGLE_QUOTE) and raw.endswith(_SINGLE_QUOTE):
        return False
    return "$" in raw or "`" in raw


def _is_redirect(text: str) -> bool:
    return _REDIRECT.match(text) is not None


def _is_bare_redirect(text: str) -> bool:
    """A redirect operator with no target attached, so the target is the next word."""
    match = _REDIRECT.match(text)
    return match is not None and match.end() == len(text)


@dataclass(frozen=True, slots=True)
class _Option:
    """One parsed option, a short cluster's letters each counting as their own.

    Attributes:
        name: ``-v`` or ``--invert-match``; ``-iv`` yields ``-i`` and ``-v``.
        value: The option's value as bash passes it, when it takes one.
        raw_value: The value as written, quotes included.
        value_word: The word holding the value when it is a word of its own
            (``-e pat``), which is what lets a rewrite replace it in place.
            ``None`` when the value is glued on (``-epat``, ``--regexp=pat``).
    """

    name: str
    value: str | None = None
    raw_value: str | None = None
    value_word: _Word | None = None


@dataclass(frozen=True, slots=True)
class _Invocation:
    """A resolved command: its name, its flags and its positional operands.

    Attributes:
        name: The command bash resolves the first word to.
        flags: Every option word exactly as written.
        options: The same words parsed with this command's own grammar.
        operands: Positional operands, quotes removed.
        raw_operands: Positional operands as written.
        operand_words: Positional operands as lexed words, with offsets.
        arguments: Every argument after the name, quotes removed and
            redirects dropped — the process's own argv as ``ps`` prints it.
        construct: The wait construct a peeled wrapper establishes.
    """

    name: str
    flags: tuple[str, ...]
    options: tuple[_Option, ...]
    operands: tuple[str, ...]
    raw_operands: tuple[str, ...]
    operand_words: tuple[_Word, ...]
    arguments: tuple[str, ...]
    construct: WaitConstruct | None


def _strip_wrappers(words: list[_Word]) -> tuple[list[_Word], WaitConstruct | None]:
    """Peel ``watch``/``timeout``/``sudo``/... off the front of a span.

    Returns the remaining words and the wait construct the peeled wrappers
    establish, so ``watch -n 5 pgrep -f x`` resolves to ``pgrep`` while still
    reporting that it is being watched.
    """
    names, start = peel_command_wrappers([word.text for word in words])
    # The innermost waiting wrapper names the construct: `timeout 60 watch
    # pgrep` is a watch, bounded by a timeout.
    construct = next(
        (_WAIT_WRAPPERS[name] for name in reversed(names) if name in _WAIT_WRAPPERS), None
    )
    return list(words[start:]), construct


def _resolve(span: _Span) -> tuple[list[_Word], _Invocation] | None:
    """Resolve a span to the command it actually runs, or None if it runs none."""
    # Only LEADING assignments prefix a command. One further in is an argument:
    # dropping it turned `ps -o args= -p 1` into `-o` swallowing `-p`.
    words, construct = _strip_wrappers(span.words[_skip_assignments(span.words, 0) :])
    words = words[_skip_assignments(words, 0) :]
    if not words:
        return None

    name = _basename(words[0].text)
    spec = _OPTION_SPECS.get(name, _DEFAULT_OPTIONS)
    flags: list[str] = []
    options: list[_Option] = []
    operand_words: list[_Word] = []
    arguments: list[str] = []
    options_ended = False
    index = 1
    while index < len(words):
        word = words[index]
        argument = word.text
        if _is_redirect(argument):
            index += 2 if _is_bare_redirect(argument) else 1
            continue
        arguments.append(_unquote(argument))
        index += 1
        if options_ended:
            operand_words.append(word)
            continue
        if argument == END_OF_OPTIONS:
            options_ended = True
            continue
        if argument.startswith(FLAG_PREFIX) and argument != LONE_DASH:
            flags.append(argument)
            following = words[index] if index < len(words) else None
            parsed, consumed = _parse_option(argument, following, spec)
            options.extend(parsed)
            if consumed and following is not None:
                arguments.append(_unquote(following.text))
                index += 1
            continue
        operand_words.append(word)

    return words, _Invocation(
        name=name,
        flags=tuple(flags),
        options=tuple(options),
        operands=tuple(_unquote(word.text) for word in operand_words),
        raw_operands=tuple(word.text for word in operand_words),
        operand_words=tuple(operand_words),
        arguments=tuple(arguments),
        construct=construct,
    )


def _parse_option(
    text: str, following: _Word | None, spec: _OptionSpec
) -> tuple[list[_Option], bool]:
    """Parse one option word with getopt's rules; say whether it took the next word.

    A short cluster is read letter by letter: the first letter that takes a
    value takes the REST of the cluster as that value, or the next word when
    nothing is left — so ``-vE`` is two flags, ``-p4242`` is ``-p 4242``, and
    ``-ve pat`` is ``-v`` then ``-e pat``.
    """
    if text.startswith("--"):
        name, separator, inline = text.partition("=")
        if separator:
            return [_Option(name, _unquote(inline), inline)], False
        if name in spec.long_values and following is not None:
            return [_value_option(name, following)], True
        return [_Option(name)], False
    parsed: list[_Option] = []
    for offset, letter in enumerate(text[1:], start=2):
        name = f"{FLAG_PREFIX}{letter}"
        if letter not in spec.short_values:
            parsed.append(_Option(name))
            continue
        rest = text[offset:]
        if rest:
            parsed.append(_Option(name, rest, rest))
            return parsed, False
        if following is None:
            parsed.append(_Option(name))
            return parsed, False
        parsed.append(_value_option(name, following))
        return parsed, True
    return parsed, False


def _value_option(name: str, word: _Word) -> _Option:
    """An option whose value is the separate ``word``."""
    return _Option(name, _unquote(word.text), word.text, word)


def _has_option(invocation: _Invocation, names: frozenset[str]) -> bool:
    """Whether any of ``names`` was given, alone or inside a short cluster."""
    return any(option.name in names for option in invocation.options)


# --------------------------------------------------------------------------
# Self-match test
# --------------------------------------------------------------------------

_REGEX_METACHARACTERS: Final[frozenset[str]] = frozenset("[](){}.*+?|^$\\")


def _as_python_regex(pattern: str) -> str:
    """Re-spell a POSIX ERE so Python's engine reads it the same way.

    Only the anchors differ in a way that matters here: ERE treats ``^`` as an
    anchor at the start and ``$`` at the end, and both as ORDINARY characters
    anywhere else. Python anchors them wherever they appear, which would read
    the literal pattern ``$PATTERN`` as "end of string, then PATTERN" and find
    no match where the real tool finds one.
    """
    result: list[str] = []
    in_bracket = False
    index = 0
    last = len(pattern) - 1
    while index < len(pattern):
        char = pattern[index]
        if char == _ESCAPE and index < last:
            result.append(pattern[index : index + 2])
            index += 2
            continue
        if in_bracket:
            in_bracket = char != "]"
            result.append(char)
        elif char == "[":
            in_bracket = True
            result.append(char)
        elif char == "^" and index != 0:
            result.append(r"\^")
        elif char == "$" and index != last:
            result.append(r"\$")
        else:
            result.append(char)
        index += 1
    return "".join(result)


def _located_match(pattern: str, subject: str) -> str | None:
    """The substring of ``subject`` that ``pattern`` matches, or None.

    A pattern with no metacharacters is answered by containment, which is both
    faster and exact. Anything else is compiled — and an uncompilable pattern
    falls back to containment rather than being waved through, because the tool
    would still have matched the literal text sitting right there.
    """
    if not pattern:
        return None
    if not _REGEX_METACHARACTERS.intersection(pattern):
        return pattern if pattern in subject else None
    try:
        match = re.search(_as_python_regex(pattern), subject)
    except re.error:
        return pattern if pattern in subject else None
    return match.group(0) if match is not None else None


def _matches_own_command_line(pattern: str, subject: str) -> bool:
    """Whether ``pattern`` would match the text of the command that runs it."""
    return _located_match(pattern, subject) is not None


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Found:
    """One classified probe, and the pattern words a rewrite would bracket.

    Attributes:
        probe: The probe as reported, before any rewrite is attached.
        targets: The pattern words that make it self-match, placed in the
            OUTERMOST command's text. ``None`` when one of them cannot be
            placed there, which rules out a rewrite of the whole command.
    """

    probe: ProcessProbe
    targets: tuple[_GrepPattern, ...] | None = ()


def _analyse(
    text: str,
    *,
    subject: str,
    inherited: WaitConstruct | None,
    base: int | None,
) -> Iterator[_Found]:
    """Yield every probe in ``text``, in order of appearance.

    Args:
        text: The command text being analysed — the whole command, or the
            script argument of a nested ``bash -c``.
        subject: The command line a probe's pattern is tested against. Always
            the OUTERMOST command, because that is what sits in the shell's
            argv whatever depth the probe was written at.
        inherited: The wait construct enclosing ``text``, when it is nested.
        base: Where ``text`` starts inside the outermost command, so a target
            word can be placed there. ``0`` for the outermost command itself,
            ``None`` when ``text`` is not a verbatim slice of it.
    """
    words = _scan_words(text)
    regions = _wait_regions(words, len(text))
    resolved = [(span, _resolve(span)) for span in _spans(words)]
    pipelines = _pipeline_index(resolved)

    for span, resolution in resolved:
        if resolution is None:
            continue
        remaining, invocation = resolution
        construct = invocation.construct or _construct_at(regions, span.start) or inherited
        nested = _nested_script(remaining, invocation)
        if nested is not None:
            script, holder = nested
            yield from _analyse(
                script,
                subject=subject,
                inherited=construct,
                base=_nested_base(holder, base),
            )
            continue
        yield from _probes_for(
            _ProbeContext(
                invocation=invocation,
                text=text,
                span_extent=(span.start, _span_end(span)),
                subject=subject,
                construct=construct,
                downstream=pipelines.get(span.pipeline, ()),
                base=base,
            )
        )


def _nested_base(holder: _Word, base: int | None) -> int | None:
    """Where a nested script's text starts in the outermost command, if it is verbatim.

    Only a single-quoted script is a verbatim slice: bash changes nothing
    inside single quotes, so the script's offsets are the word's plus one.
    Double quotes and backslashes rewrite the text on the way in.
    """
    raw = holder.text
    verbatim = (
        len(raw) >= 2
        and raw[0] == _SINGLE_QUOTE
        and raw[-1] == _SINGLE_QUOTE
        and _SINGLE_QUOTE not in raw[1:-1]
    )
    if base is None or not verbatim:
        return None
    return base + holder.start + 1


def _span_end(span: _Span) -> int:
    return span.words[-1].end if span.words else span.start


def _pipeline_index(
    resolved: list[tuple[_Span, tuple[list[_Word], _Invocation] | None]],
) -> dict[int, tuple[_Invocation, ...]]:
    """Every resolved invocation, grouped by the pipeline it belongs to."""
    grouped: dict[int, list[_Invocation]] = {}
    for span, resolution in resolved:
        if resolution is not None:
            grouped.setdefault(span.pipeline, []).append(resolution[1])
    return {pipeline: tuple(items) for pipeline, items in grouped.items()}


def _nested_script(words: list[_Word], invocation: _Invocation) -> tuple[str, _Word] | None:
    """The script an interpreter span runs and the word holding it, or None.

    Two shapes reach here: ``bash -c '<script>'`` and a wrapper handed a quoted
    command (``watch 'pgrep -f x'``), whose first remaining word IS the script.
    """
    if invocation.name in _INTERPRETERS and _has_option(invocation, _INTERPRETER_SCRIPT_FLAGS):
        if not invocation.operand_words:
            return None
        return invocation.operands[0], invocation.operand_words[0]
    if invocation.construct is not None and words and _is_quoted_script(words[0].text):
        return _unquote(words[0].text), words[0]
    return None


@dataclass(frozen=True, slots=True)
class _ProbeContext:
    """Everything a builder needs to classify one resolved invocation.

    One object rather than five parameters because the builders share a
    signature by contract (they are dispatch-table values), and each uses a
    different subset of it.

    Attributes:
        invocation: The resolved command, flags and operands.
        text: The analysed text every word offset points into.
        span_extent: Where the probe's own command sits in ``text``.
        subject: The command line a pattern is tested against.
        construct: The wait construct enclosing the probe, if any.
        downstream: The other invocations in the same pipeline.
        base: Where ``text`` starts in the outermost command, or None when it
            is not a verbatim slice of it (see :func:`_analyse`).
    """

    invocation: _Invocation
    text: str
    span_extent: tuple[int, int]
    subject: str
    construct: WaitConstruct | None
    downstream: tuple[_Invocation, ...]
    base: int | None

    @property
    def span_text(self) -> str:
        """The probe's own text, quoted back to the caller."""
        start, end = self.span_extent
        return self.text[start:end]

    def placed(self, targets: list[_GrepPattern]) -> tuple[_GrepPattern, ...] | None:
        """``targets`` with their words moved to outermost-command offsets.

        None when any of them cannot be placed: the text is not a verbatim
        slice, or a pattern is glued to its option and has no word of its own.
        A non-zero base means the text sits inside a single-quoted script.
        """
        if self.base is None:
            return None
        placed: list[_GrepPattern] = []
        for target in targets:
            if target.word is None:
                return None
            word = target.word
            moved = _Word(word.start + self.base, word.end + self.base, word.text)
            placed.append(replace(target, word=moved, in_single_quotes=self.base > 0))
        return tuple(placed)


_ProbeBuilder = Callable[[_ProbeContext], "_Found | None"]


def _probes_for(context: _ProbeContext) -> Iterator[_Found]:
    """Yield the probes a single resolved invocation carries."""
    builder = _PROBE_BUILDERS.get(context.invocation.name)
    if builder is None:
        return
    found = builder(context)
    if found is not None:
        yield found


def _pattern_verdict(
    invocation: _Invocation, subject: str, own_text: str
) -> tuple[str | None, ProbeVerdict, str | None]:
    """The pattern a ``pgrep``/``pkill`` searches for, and what it can see.

    Name mode and ``-x`` are SAFE by construction, so neither needs the regex
    test: name mode compares against ``comm`` (``bash`` for the waiting shell,
    never the pattern), and ``-x`` demands the WHOLE command line equal the
    pattern rather than contain it.

    A self-match is checked TWICE once the whole ``subject`` matches: first
    against ``own_text`` — this probe's own command text — because that is
    the classic incident shape and the bracket trick fixes it directly. Only
    when the probe's own text does NOT explain the match is the third element
    of the return populated with the matched substring found elsewhere in
    ``subject`` — a companion ``|| echo "no <name>"`` is the common shape —
    so a caller can point at what actually needs to change instead of
    recommending a rewrite that has already been applied.
    """
    if not _has_option(invocation, _FULL_MATCH_FLAGS):
        return None, ProbeVerdict.SAFE, None
    if _has_option(invocation, _EXACT_FLAGS):
        return None, ProbeVerdict.SAFE, None
    if not invocation.operands:
        return None, ProbeVerdict.SAFE, None
    pattern = invocation.operands[0]
    if _is_expanded(invocation.raw_operands[0]):
        return pattern, ProbeVerdict.UNRESOLVED, None
    if not _matches_own_command_line(pattern, subject):
        return pattern, ProbeVerdict.SAFE, None
    if _matches_own_command_line(pattern, own_text):
        return pattern, ProbeVerdict.SELF_MATCHING, None
    return pattern, ProbeVerdict.SELF_MATCHING, _located_match(pattern, subject)


def _build_pgrep(context: _ProbeContext) -> _Found | None:
    """``pgrep`` reports matches; a pipeline stage may then act on them."""
    return _pattern_probe(context, ProbeKind.PGREP, signals=_pipeline_kills(context.downstream))


def _build_pkill(context: _ProbeContext) -> _Found | None:
    """``pkill -f`` signals every match, so a self-match kills the caller."""
    return _pattern_probe(context, ProbeKind.PKILL, signals=True)


def _pattern_probe(context: _ProbeContext, kind: ProbeKind, *, signals: bool) -> _Found:
    """The probe a ``pgrep``/``pkill`` carries, and the word a rewrite would bracket."""
    invocation = context.invocation
    pattern, verdict, external = _pattern_verdict(invocation, context.subject, context.span_text)
    targets: tuple[_GrepPattern, ...] | None = ()
    if verdict is ProbeVerdict.SELF_MATCHING:
        targets = context.placed(
            [
                _GrepPattern(
                    invocation.operands[0], invocation.raw_operands[0], invocation.operand_words[0]
                )
            ]
        )
    probe = ProcessProbe(
        kind=kind,
        text=context.span_text,
        pattern=pattern,
        verdict=verdict,
        signals=signals,
        wait_construct=context.construct,
        external_match=external,
    )
    return _Found(probe, targets)


def _build_ps(context: _ProbeContext) -> _Found | None:
    """``ps`` is a probe only once something filters it, or it names a PID."""
    if _has_option(context.invocation, _PS_NO_LISTING):
        return None
    filters = tuple(item for item in context.downstream if item.name in _GREP_FAMILY)
    if not filters:
        if not _has_option(context.invocation, _PS_NUMBER_SELECTORS):
            return None
        return _Found(
            ProcessProbe(
                kind=ProbeKind.PS_PID,
                text=context.span_text,
                pattern=None,
                verdict=ProbeVerdict.SAFE,
                signals=False,
                wait_construct=context.construct,
            )
        )
    judged = _grep_verdict(tuple(_grep_stage(item) for item in filters), context.subject)
    if judged.verdict is ProbeVerdict.SELF_MATCHING and _selects_only_by_number(context.invocation):
        judged = replace(judged, verdict=ProbeVerdict.SAFE, targets=[], external=None)
    probe = ProcessProbe(
        kind=ProbeKind.PS_GREP,
        text=context.span_text,
        pattern=judged.pattern,
        verdict=judged.verdict,
        signals=False,
        wait_construct=context.construct,
        external_match=judged.external,
    )
    return _Found(probe, context.placed(judged.targets) if judged.targets else ())


def _selects_only_by_number(invocation: _Invocation) -> bool:
    """Whether this ``ps`` lists only processes named by a literal number.

    See :data:`_PS_NUMBER_SELECTORS` for which selectors qualify and why. Every
    other option must be display-only, because procps unions selections: one
    ``-e`` or ``-u`` beside a ``-p`` lists the probing shell again. A bare
    operand is a BSD option list (``aux``) unless it is itself a pid list.
    """
    selectors = [o for o in invocation.options if o.name in _PS_NUMBER_SELECTORS]
    if not selectors:
        return False
    if any(o.name not in _PS_NUMBER_SELECTORS | _PS_DISPLAY_ONLY for o in invocation.options):
        return False
    values = [o.raw_value for o in selectors] + list(invocation.raw_operands)
    return all(
        value is not None
        and not _is_expanded(value)
        and _NUMBER_LIST.match(_unquote(value)) is not None
        for value in values
    )


@dataclass(frozen=True, slots=True)
class _GrepPattern:
    """One pattern a probe searches for, and the word a rewrite would replace.

    ``word`` is None when the pattern is glued to its option (``-epat``,
    ``--regexp=pat``): there is no clean word to replace, so no rewrite.
    ``in_single_quotes`` is set once the word is placed inside a single-quoted
    ``bash -c`` script, where a single-quoted replacement would end the script.
    """

    text: str
    raw: str
    word: _Word | None = None
    in_single_quotes: bool = False

    @property
    def expanded(self) -> bool:
        return _is_expanded(self.raw)


@dataclass(frozen=True, slots=True)
class _GrepStage:
    """One ``grep`` in a ``ps`` pipeline, read with grep's own options.

    Attributes:
        inverted: ``-v``/``--invert-match``, alone or in a cluster.
        patterns: Every pattern given on the command line.
        unreadable: Some pattern cannot be read here — built by expansion, or
            read from a file with ``-f``.
        own_line: This grep's own argv as ``ps`` prints it.
        flavour: The regex syntax the patterns are written in (BRE by default).
        fixed, ignore_case, word, whole_line: grep's matching modes.
    """

    inverted: bool
    patterns: tuple[_GrepPattern, ...]
    unreadable: bool
    own_line: str
    flavour: str
    fixed: bool
    ignore_case: bool
    word: bool
    whole_line: bool

    def _python_regex(self, pattern: _GrepPattern) -> str | None:
        """``pattern`` as a Python regex meaning what grep reads, or None if unsure."""
        if self.fixed:
            return re.escape(pattern.text)
        if self.flavour == _PERL:
            # PCRE and Python's engine part ways in too many corners to vouch for.
            return None
        translated = _posix_to_python(pattern.text, basic=self.flavour == _BASIC)
        return None if translated is None else _as_python_regex(translated)

    def _selects(self, regex: str, line: str) -> bool | None:
        """Whether ``regex`` selects ``line`` in this stage's modes; None if it won't compile."""
        if self.word:
            regex = rf"(?<!\w)(?:{regex})(?!\w)"
        compiled: re.Pattern[str] | None
        try:
            compiled = re.compile(regex, re.IGNORECASE if self.ignore_case else 0)
        except re.error as exc:
            log_and_continue(
                logger,
                exc,
                reason="a grep pattern Python cannot compile is never credited with selecting or dropping a line, so the probe is judged as if this stage did not filter",
            )
            compiled = None
        if compiled is None:
            return None
        found = compiled.fullmatch(line) if self.whole_line else compiled.search(line)
        return found is not None

    def matches(self, pattern: _GrepPattern, line: str) -> bool:
        """Whether this stage's ``pattern`` selects ``line``, in grep's own syntax.

        Used where a match is what leads to a DENY, so a pattern that cannot be
        translated with certainty falls back to the ERE reading, and one that
        will not compile to its literal text.
        """
        regex = self._python_regex(pattern)
        selected = None if regex is None else self._selects(regex, line)
        if selected is None:
            selected = self._selects(_as_python_regex(pattern.text), line)
        return pattern.text in line if selected is None else selected

    def drops_wherever_printed(self, pattern: _GrepPattern, line: str) -> bool:
        """Whether this exclusion drops ``line`` however ``ps`` prefixes it.

        ``line`` is the bare text, but ``ps`` prints user and pid columns in
        front of it for most formats. Only a match that survives ANY prefix
        counts: an unanchored search does, while ``^``/``$`` anchors and a
        ``-x`` whole-line match are judged against text ``ps`` never prints
        alone (PR #492 review: ``grep -v '^grep'`` looked like it dropped
        ``grep myjob`` and drops nothing in ``ps aux``). A pattern whose
        translation to Python is not certain, or that will not compile, is
        never credited: crediting it is what produces a false allow.
        """
        if self.whole_line or pattern.expanded:
            return False
        if not self.fixed and _ANCHORS.intersection(pattern.text):
            return False
        regex = self._python_regex(pattern)
        return regex is not None and self._selects(regex, line) is True

    def passes(self, line: str) -> bool | None:
        """Whether ``line`` gets through this stage; None when that cannot be read.

        A positive stage keeps a line a readable pattern selects. An inverted
        stage drops a line only when it certainly does on real ``ps`` output
        (see :meth:`drops_wherever_printed`), or when it excludes ``$$`` — the
        documented ``grep -v $$`` remedy. Any OTHER unreadable exclusion makes
        the answer unknown: it might name the line, and an expansion must
        never be what turns a probe into a deny.
        """
        if self.inverted:
            if any(_OWN_PID in p.raw for p in self.patterns):
                return False
            if any(self.drops_wherever_printed(p, line) for p in self.patterns):
                return False
            return None if self.unreadable else True
        if any(self.matches(p, line) for p in self.patterns if not p.expanded):
            return True
        if self.unreadable:
            return None
        return not self.patterns


def _grep_stage(invocation: _Invocation) -> _GrepStage:
    """Read one grep invocation: its patterns, its modes, and its own line."""
    explicit = [o for o in invocation.options if o.name in _GREP_EXPLICIT_PATTERN]
    from_file = _has_option(invocation, _GREP_PATTERN_FILE)
    patterns: list[_GrepPattern] = [
        _GrepPattern(o.value, o.raw_value, o.value_word)
        for o in explicit
        if o.value is not None and o.raw_value is not None
    ]
    if not explicit and not from_file and invocation.operand_words:
        patterns.append(
            _GrepPattern(
                invocation.operands[0], invocation.raw_operands[0], invocation.operand_words[0]
            )
        )
    return _GrepStage(
        inverted=any(_is_invert_option(option.name) for option in invocation.options),
        patterns=tuple(patterns),
        unreadable=from_file or any(p.expanded for p in patterns),
        own_line=" ".join([invocation.name, *invocation.arguments]),
        flavour=_regex_flavour(invocation),
        fixed=invocation.name == _FGREP or _has_option(invocation, _GREP_FIXED),
        ignore_case=_has_option(invocation, _GREP_IGNORE_CASE),
        word=_has_option(invocation, _GREP_WORD),
        whole_line=_has_option(invocation, _GREP_LINE),
    )


_BASIC: Final = "basic"
_EXTENDED: Final = "extended"
_PERL: Final = "perl"

#: grep's syntax-selecting options. The LAST one given wins, as in GNU grep.
_GREP_FLAVOURS: Final[dict[str, str]] = {
    "-G": _BASIC,
    "--basic-regexp": _BASIC,
    "-E": _EXTENDED,
    "--extended-regexp": _EXTENDED,
    "-P": _PERL,
    "--perl-regexp": _PERL,
}

_EGREP: Final = "egrep"

#: Characters BRE and ERE swap: an operator bare in ERE, only escaped in BRE.
_BRE_SWAPPED: Final[frozenset[str]] = frozenset("+?|(){}")

#: GNU word-edge escapes, which Python spells ``\b``.
_GNU_WORD_EDGES: Final[frozenset[str]] = frozenset("<>")

#: Escaped letters and digits Python reads exactly as GNU grep does. Any other
#: (``\d``, ``\0``, ``\Q``…) differs between them, so the pattern is unsure.
_SHARED_ESCAPES: Final[frozenset[str]] = frozenset("wWsSbB123456789")


def _regex_flavour(invocation: _Invocation) -> str:
    """Which regex syntax this grep reads its patterns in."""
    flavour = _EXTENDED if invocation.name == _EGREP else _BASIC
    for option in invocation.options:
        flavour = _GREP_FLAVOURS.get(option.name, flavour)
    return flavour


def _posix_to_python(pattern: str, *, basic: bool) -> str | None:
    """A POSIX ``grep`` pattern re-spelt for Python's engine, or None if unsure.

    BRE (plain ``grep``) reads ``+ ? | ( ) { }`` as LITERALS and only their
    backslashed forms as operators; ERE and Python read them the other way
    round, so a BRE pattern has the two swapped. ``\\<``/``\\>`` become
    ``\\b``. A bracket expression is copied only when Python reads it the same
    way: one holding a backslash or a nested ``[`` (``[[:alpha:]]``) is unsure.
    """
    result: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == _ESCAPE:
            if index + 1 >= len(pattern):
                return None
            escaped = pattern[index + 1]
            index += 2
            if escaped in _GNU_WORD_EDGES:
                result.append(r"\b")
            elif basic and escaped in _BRE_SWAPPED:
                result.append(escaped)
            elif escaped.isalnum() and escaped not in _SHARED_ESCAPES:
                return None
            else:
                result.append(f"{_ESCAPE}{escaped}")
            continue
        if char == "[":
            end = _bracket_end(pattern, index)
            if end is None:
                return None
            body = pattern[index : end + 1]
            if _ESCAPE in body or "[" in body[1:]:
                return None
            result.append(body)
            index = end + 1
            continue
        result.append(f"{_ESCAPE}{char}" if basic and char in _BRE_SWAPPED else char)
        index += 1
    return "".join(result)


def _bracket_end(pattern: str, start: int) -> int | None:
    """Index of the ``]`` closing the bracket expression opened at ``start``.

    A ``]`` straight after ``[`` or ``[^`` is a member, not the close.
    """
    index = start + 1
    if pattern[index : index + 1] == "^":
        index += 1
    if pattern[index : index + 1] == "]":
        index += 1
    end = pattern.find("]", index)
    return None if end < 0 else end


def _survives(line: str, stages: tuple[_GrepStage, ...]) -> bool | None:
    """Whether ``line`` gets through EVERY stage; None when some stage is unreadable."""
    fates = [stage.passes(line) for stage in stages]
    if False in fates:
        return False
    if None in fates:
        return None
    return True


@dataclass(frozen=True, slots=True)
class _GrepVerdict:
    """What a ``ps`` pipeline's grep stages amount to.

    Attributes:
        pattern: The pattern reported back: the first one at fault, else the
            first positive one.
        verdict: Whether a line of this pipeline's own reaches its end.
        targets: The patterns that let such a line through.
        external: Set when only the probing shell's line gets through, so the
            fault lies in text outside the grep stages (an ``echo`` fallback).
    """

    pattern: str | None
    verdict: ProbeVerdict
    targets: list[_GrepPattern]
    external: str | None


def _grep_verdict(stages: tuple[_GrepStage, ...], subject: str) -> _GrepVerdict:
    """Classify a ``ps`` pipeline's grep stages, and name the patterns at fault.

    The self-match is a line of this pipeline's own reaching the end of it.
    Only a NON-inverted stage can put one there: a pipeline whose only
    matching greps are inverted (issue #491) excludes lines, so its own lines
    appearing can only make it drop them, never report a false "found".

    Once a positive stage exists, EVERY line that could carry its pattern is
    run through every stage: each positive grep's own line, and the probing
    shell's ``bash -c '<command>'`` line, which holds the whole command. One
    of them getting through is a self-match. An exclusion is credited with
    dropping a line only when it does so on real ``ps`` output — so the
    classic unanchored ``grep -v grep`` still exempts, and ``grep -v '^grep'``
    does not.
    """
    positives = [s for s in stages if not s.inverted and (s.patterns or s.unreadable)]
    named = next((s.patterns[0].text for s in positives if s.patterns), None)
    lines = [(stage.own_line, True) for stage in positives]
    if positives:
        lines.append((subject, False))
    surviving: list[tuple[str, bool]] = []
    unresolved = False
    for line, own in lines:
        fate = _survives(line, stages)
        if fate is True:
            surviving.append((line, own))
        unresolved = unresolved or fate is None
    if surviving:
        targets = [
            pattern
            for stage in positives
            for pattern in stage.patterns
            if not pattern.expanded and any(stage.matches(pattern, line) for line, _ in surviving)
        ]
        first = targets[0].text if targets else named
        external = None
        if first is not None and not any(own for _, own in surviving):
            external = _located_match(first, subject)
        return _GrepVerdict(first, ProbeVerdict.SELF_MATCHING, targets, external)
    verdict = ProbeVerdict.UNRESOLVED if unresolved else ProbeVerdict.SAFE
    return _GrepVerdict(named, verdict, [], None)


#: Characters a double-quoted rewrite would let bash expand or end early.
_DOUBLE_QUOTE_UNSAFE: Final[frozenset[str]] = frozenset('"$`\\!')


def _requote(value: str) -> str | None:
    """``value`` quoted so bash passes it unchanged, or None if no plain quoting does."""
    if not _DOUBLE_QUOTE_UNSAFE.intersection(value):
        return f"{_DOUBLE_QUOTE}{value}{_DOUBLE_QUOTE}"
    if _SINGLE_QUOTE not in value:
        return f"{_SINGLE_QUOTE}{value}{_SINGLE_QUOTE}"
    return None


def _whole_command_rewrite(command: str, found: list[_Found]) -> str | None:
    """``command`` with every self-matching probe's pattern bracket-tricked in place.

    The WHOLE command is rewritten, because the whole command is what sits on
    the probing shell's line: a rewrite of the probe alone dropped a
    ``|| echo "no <name>"`` fallback, and keeping that fallback still
    self-matched (PR #492 review). Everything but the pattern words is kept
    byte for byte. The result is judged again, as a whole, by the same
    classifier, and dropped if it still self-matches — a fallback spelling the
    pattern, or a ``grep -F`` that reads the brackets literally — because no
    suggestion beats a wrong one.
    """
    targets: dict[int, _GrepPattern] = {}
    for item in found:
        if not item.probe.is_self_matching:
            continue
        if not item.targets:
            return None
        for target in item.targets:
            if target.word is None:
                return None
            targets[target.word.start] = target
    if not targets:
        return None
    pieces: list[str] = []
    cursor = 0
    for start in sorted(targets):
        target = targets[start]
        replacement = _bracketed_word(target)
        if target.word is None or replacement is None or start < cursor:
            return None
        pieces.extend([command[cursor:start], replacement])
        cursor = target.word.end
    pieces.append(command[cursor:])
    candidate = "".join(pieces)
    if any(item.probe.is_self_matching for item in _found_in(candidate)[1]):
        return None
    return candidate


def _bracketed_word(target: _GrepPattern) -> str | None:
    """The quoted, bracket-tricked word to put where ``target`` was, if one is safe."""
    tricked = bracket_trick(target.text)
    quoted = None if tricked is None else _requote(tricked)
    if quoted is None or (target.in_single_quotes and quoted.startswith(_SINGLE_QUOTE)):
        return None
    return quoted


def _build_kill(context: _ProbeContext) -> _Found | None:
    """Only ``kill -0`` probes. Any other signal ACTS, and is not this module's."""
    if _SIGNAL_ZERO not in context.invocation.flags:
        return None
    return _Found(
        ProcessProbe(
            kind=ProbeKind.KILL_PID,
            text=context.span_text,
            pattern=None,
            verdict=ProbeVerdict.SAFE,
            signals=False,
            wait_construct=context.construct,
        )
    )


def _pipeline_kills(downstream: tuple[_Invocation, ...]) -> bool:
    """Whether a later pipeline stage turns matched PIDs into signals."""
    return any(
        item.name in _KILLERS
        or (
            item.name == _XARGS and any(_basename(operand) in _KILLERS for operand in item.operands)
        )
        for item in downstream
    )


#: Dispatch by command name. A new probe shape adds a builder and a row here;
#: nothing branches on the name anywhere else in the module.
_PROBE_BUILDERS: Final[dict[str, _ProbeBuilder]] = {
    _PGREP: _build_pgrep,
    _PKILL: _build_pkill,
    _PS: _build_ps,
    _KILL: _build_kill,
}


# --------------------------------------------------------------------------
# Wrapper-pid waits
# --------------------------------------------------------------------------

_BACKGROUND: Final = "&"

#: The shell parameter holding the pid of the last BACKGROUNDED command —
#: which is the wrapper's, whenever a wrapper is what got backgrounded.
_LAST_BACKGROUND_PID: Final = "$!"

#: Commands that ask a question of a pid. ``wait`` blocks on it, ``kill -0``
#: and ``ps -p`` test it; all three answer about whichever process owns it.
_PID_WAIT_COMMANDS: Final[frozenset[str]] = frozenset({"kill", "wait", _PS})

#: ``NAME=$!`` — the capture that lets a pid outlive the next background job.
_PID_CAPTURE: Final[re.Pattern[str]] = re.compile(r'^(\w+)=(["\']?)\$!\2$')


@dataclass(frozen=True, slots=True)
class _WrapperPidSpec:
    """A wrapper that comes between ``$!`` and the job it was asked about.

    Attributes:
        value_flags: Flags whose following token is a value, not the command.
        positional_operands: Positional tokens consumed before the wrapped
            command starts — ``timeout``'s DURATION.
        detaching: Whether this wrapper's parent exits at once, so ``$!`` names
            a pid that is already dead rather than merely the wrong one.
        transparent_flags: Flags that make the wrapper WAIT for its child, so
            the pid tracks the job honestly and there is nothing to report.
        needs_a_shell: Whether this wrapper only stands in the way once it is
            handed a shell script. ``nohup`` execs in place when it is given a
            command, so its pid IS the job's; ``nohup sh -c '…'`` does not.
    """

    value_flags: frozenset[str] = frozenset()
    positional_operands: int = 0
    detaching: bool = False
    transparent_flags: frozenset[str] = frozenset()
    needs_a_shell: bool = False


#: The wrappers a ``$!`` can be about — exactly the shapes the field report
#: names, and no more. ``sudo``, ``nice`` and ``stdbuf`` are absent because
#: nothing reported a wait going wrong behind them; the entries here that also
#: usually exec in place earn an ADVISORY rather than a denial for that reason.
_WRAPPER_PID_SPECS: Final[dict[str, _WrapperPidSpec]] = {
    "setsid": _WrapperPidSpec(
        detaching=True,
        transparent_flags=frozenset({"-w", "--wait"}),
    ),
    "nohup": _WrapperPidSpec(needs_a_shell=True),
    "timeout": _WrapperPidSpec(
        value_flags=frozenset({"-s", "--signal", "-k", "--kill-after"}),
        positional_operands=1,
    ),
    # GNU `env` execs in place exactly as `nohup` does, so `env VAR=1 ./job`
    # leaves `$!` naming the job itself (Plan 00408 Task 3.1).
    "env": _WrapperPidSpec(value_flags=frozenset({"-u", "--unset"}), needs_a_shell=True),
}


@dataclass(frozen=True, slots=True)
class _WrapperChain:
    """What the wrappers in front of a backgrounded command amount to."""

    wrapper: str | None
    detaching: bool


@dataclass(frozen=True, slots=True)
class _BackgroundJob:
    """One ``… &``, and what its ``$!`` would actually name."""

    offset: int
    text: str
    chain: _WrapperChain


@dataclass(frozen=True, slots=True)
class _PidReference:
    """One mention of a backgrounded pid, and where it was mentioned.

    ``wrapper`` is carried alongside ``job`` rather than read back off it: a
    reference is only ever built once a wrapper has been found, so recording
    the name here keeps that guarantee in the type instead of leaving every
    reader to re-derive it from an optional field.
    """

    word: _Word
    reference: str
    job: _BackgroundJob
    wrapper: str
    head: str | None
    site: str


def _background_jobs(words: list[_Word], text: str) -> list[_BackgroundJob]:
    """Every backgrounded command, in order, with its wrapper chain resolved."""
    jobs: list[_BackgroundJob] = []
    for position, word in enumerate(words):
        if word.text != _BACKGROUND:
            continue
        start = _statement_start(words, position)
        if start >= position:
            continue
        jobs.append(
            _BackgroundJob(
                offset=word.start,
                text=text[words[start].start : word.start].strip(),
                chain=_wrapper_chain(words[start:position]),
            )
        )
    return jobs


def _statement_start(words: list[_Word], position: int) -> int:
    """Index of the first word of the simple command ending at ``position``.

    Walks back to whatever last put the shell in command position, so a
    pipeline yields its LAST stage — which is the process ``$!`` names.
    """
    index = position
    while index > 0 and words[index - 1].text not in _COMMAND_POSITION_MARKERS:
        index -= 1
    return index


def _wrapper_chain(words: list[_Word]) -> _WrapperChain:
    """Peel the wrappers off a backgrounded command and name the decisive one.

    ``setsid`` wins wherever it appears in the chain, because abandoning the
    pid outright is a worse fault than merely owning the wrong one. Otherwise
    the OUTERMOST wrapper is named: that is the process ``$!`` points at.
    """
    index = _skip_assignments(words, 0)
    label: str | None = None

    while index < len(words):
        name = _basename(words[index].text)
        spec = _WRAPPER_PID_SPECS.get(name)
        if spec is None:
            break
        index, transparent = _skip_wrapper_operands(words, index + 1, spec)
        if transparent:
            continue
        if spec.detaching:
            return _WrapperChain(wrapper=name, detaching=True)
        if spec.needs_a_shell:
            shell = _shell_script_head(words, index)
            if shell is None:
                continue
            return _WrapperChain(
                wrapper=label or f"{name} {shell} {_INTERPRETER_SCRIPT_FLAG}",
                detaching=False,
            )
        label = label or name

    return _WrapperChain(wrapper=label, detaching=False)


def _skip_assignments(words: list[_Word], index: int) -> int:
    """Step over the ``VAR=value`` prefix that precedes a command."""
    while index < len(words) and _ASSIGNMENT.match(words[index].text):
        index += 1
    return index


def _skip_wrapper_operands(
    words: list[_Word], index: int, spec: _WrapperPidSpec
) -> tuple[int, bool]:
    """Step over one wrapper's own flags and operands.

    Returns the index of the command it runs, and whether a flag was seen that
    makes the wrapper wait for that command rather than abandon it.
    """
    transparent = False
    positionals = spec.positional_operands

    while index < len(words):
        argument = words[index].text
        if argument == END_OF_OPTIONS:
            index += 1
            continue
        if argument.startswith(FLAG_PREFIX) and argument != LONE_DASH:
            transparent = transparent or argument in spec.transparent_flags
            index += 2 if argument in spec.value_flags else 1
            continue
        if _ASSIGNMENT.match(argument):
            index += 1
            continue
        if positionals > 0:
            index += 1
            positionals -= 1
            continue
        break

    return index, transparent


def _shell_script_head(words: list[_Word], index: int) -> str | None:
    """The interpreter name when ``words[index:]`` runs ``sh -c '<script>'``."""
    if index >= len(words):
        return None
    name = _basename(words[index].text)
    if name not in _INTERPRETERS:
        return None
    position = index + 1
    while position < len(words) and words[position].text.startswith(FLAG_PREFIX):
        following = words[position + 1] if position + 1 < len(words) else None
        parsed, consumed = _parse_option(words[position].text, following, _INTERPRETER_OPTIONS)
        if any(option.name in _INTERPRETER_SCRIPT_FLAGS for option in parsed):
            return name
        position += 2 if consumed else 1
    return None


def _wrapper_pid_waits(
    words: list[_Word], text: str, jobs: list[_BackgroundJob]
) -> Iterator[WrapperPidWait]:
    """Yield one wait per site that asks about a wrapper-owned pid."""
    references = _pid_references(words, text, jobs)
    if not references:
        return
    regions = _wait_regions(words, len(text))
    probed = [item for item in references if item.head in _PID_WAIT_COMMANDS]

    for item in sorted(
        [*probed, *_loop_keyed_references(words, text, references, probed)],
        key=lambda item: item.word.start,
    ):
        yield WrapperPidWait(
            wrapper=item.wrapper,
            detaching=item.job.chain.detaching,
            reference=item.reference,
            site=item.site,
            job=item.job.text,
            wait_construct=_construct_at(regions, item.word.start),
        )


def _pid_references(
    words: list[_Word], text: str, jobs: list[_BackgroundJob]
) -> list[_PidReference]:
    """Every mention of a backgrounded pid, whether spelt ``$!`` or captured.

    Walked in source order because a capture (``pid=$!``) binds the job that
    was backgrounded BEFORE it, and a later background job rebinds ``$!``
    without touching the variable.
    """
    captured: dict[str, _BackgroundJob] = {}
    found: list[_PidReference] = []

    for span in _spans(words):
        head = _span_head(span)
        site = text[span.start : _span_end(span)]
        for word in span.words:
            capture = _PID_CAPTURE.match(word.text)
            if capture is not None:
                job = _job_before(jobs, word.start)
                if job is not None:
                    captured[capture.group(1)] = job
                continue
            resolved = _resolve_reference(word.text, captured)
            if resolved is None:
                continue
            reference, job = resolved
            if job is None:
                job = _job_before(jobs, word.start)
            if job is None:
                continue
            wrapper = job.chain.wrapper
            if wrapper is None:
                continue
            found.append(
                _PidReference(
                    word=word,
                    reference=reference,
                    job=job,
                    wrapper=wrapper,
                    head=head,
                    site=site,
                )
            )

    return found


def _resolve_reference(
    word: str, captured: dict[str, _BackgroundJob]
) -> tuple[str, _BackgroundJob | None] | None:
    """The pid this word mentions: ``$!`` itself, or a variable holding one."""
    if _LAST_BACKGROUND_PID in word:
        return _LAST_BACKGROUND_PID, None
    for name, job in captured.items():
        if re.search(rf"\$\{{?{re.escape(name)}\}}?(?!\w)", word) is not None:
            return f"${name}", job
    return None


def _span_head(span: _Span) -> str | None:
    """The command name a span runs, ignoring its assignment prefix."""
    for word in span.words:
        if _ASSIGNMENT.match(word.text):
            continue
        return _basename(word.text)
    return None


def _job_before(jobs: list[_BackgroundJob], offset: int) -> _BackgroundJob | None:
    """The most recent background job started before ``offset``, if any."""
    return next((job for job in reversed(jobs) if job.offset < offset), None)


def _loop_keyed_references(
    words: list[_Word],
    text: str,
    references: list[_PidReference],
    probed: list[_PidReference],
) -> list[_PidReference]:
    """The loop conditions keyed on a wrapper pid that no probe already covers.

    ``while [ -d /proc/$! ]`` waits on the wrapper exactly as ``kill -0 $!``
    does, without naming a command this module recognises. Reported once per
    loop, and never when a probe inside the same condition was already
    reported — that would bill the same site twice.
    """
    claimed: list[_PidReference] = []
    for structure in _loop_structures(words):
        if not structure.condition:
            continue
        start = structure.condition[0].start
        end = structure.condition[-1].end
        if any(start <= item.word.start < end for item in probed):
            continue
        inside = next(
            (item for item in references if start <= item.word.start < end),
            None,
        )
        if inside is not None:
            site = f"{structure.keyword.text} {text[start:end]}"
            claimed.append(replace(inside, site=site))
    return claimed
