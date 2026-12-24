"""The recursive-read evaluation runs against one deadline: past it the command is warned.

Exceeding it is an allow with an advisory (Plan 00664 2a: the guard never fails
closed), and a literal protected path still denies. It never runs past the hook's
own timeout. Synthetic fixtures only (see
``test_secret_file_guard_certain_roots``).

No verdict here depends on how fast the host is. The shared ``project`` fixture
sets every deadline far beyond any host's reach, so a pinned verdict is the
judgement's own; a test about a deadline being hit moves the clock (or passes the
deadline) itself. A "judged quickly" claim is proven by a cost no host speed
changes, the growth of the calls a judgement makes, with a load-scaled wall-clock
bound kept beside it only as a hang guard.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from typing import Any

import pytest
from tests.evaluation_deadlines import (
    JUMP_SECONDS,
    lengthen_deadlines,
    restore_production_deadlines,
)
from tests.load_scaling import scaled_cpu_seconds
from tests.not_judged import warning_for
from tests.scaling import SIZE_FACTOR, SUPERLINEAR_RATIO, counted_ratio, scaling_ratio
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _PROTECTED,
    _judge,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_scan_timeout_warns import (
    TOO_LONG_ADVISORY,
    judge_with_context,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import recursive_search
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.resolution_failure import UncertainReadRootError

_ = project

#: The production deadline, read before any fixture lengthens it.
_PRODUCTION_EVALUATION_DEADLINE = recursive_search.EVALUATION_DEADLINE_SECONDS

#: Well under the hook's own timeout: a judgement past it would be cut off by the relay.
#: A hang guard only, scaled for host load and tracing; the cost checks are the proof.
_HOOK_BUDGET_SECONDS = 5.0

#: The small size a growth check measures at; the large one is ``SIZE_FACTOR`` times it.
_GROWTH_SIZE = 250

#: A command builder, given how many times to repeat its growing part.
Builder = Callable[[int], str]


def _judged_within_the_hook_budget(command: str, root: Path) -> Decision:
    started = time.monotonic()
    decision, _reason = _judge(command, root)
    took = time.monotonic() - started
    assert took < scaled_cpu_seconds(_HOOK_BUDGET_SECONDS)
    return decision


def _calls(command: str, root: Path) -> int:
    """The Python and C calls one judgement of ``command`` makes: a cost the host cannot change."""
    calls = [0]

    def count(_frame: FrameType, event: str, _arg: object) -> None:
        if event in ("call", "c_call"):
            calls[0] += 1

    previous = sys.getprofile()
    sys.setprofile(count)
    try:
        _judge(command, root)
    finally:
        sys.setprofile(previous)
    return calls[0]


def _assert_calls_grow_linearly(build: Builder, root: Path, size: int = _GROWTH_SIZE) -> None:
    """``SIZE_FACTOR`` times the input costs about ``SIZE_FACTOR`` times the calls, not its square."""
    ratio = counted_ratio(lambda n: _calls(build(n), root), size)
    assert ratio <= SUPERLINEAR_RATIO, f"calls grew {ratio:.1f}x for {SIZE_FACTOR}x the input"


def _words(count: int) -> str:
    return " ".join(["a"] * count)


#: How many words a shell is handed in the many-words pins.
_MANY = 5_000

#: `"$@"` runs the handed words from the first one: inert words are no reader.
_NO_READER: list[Builder] = [
    lambda n: f"bash -c 'echo $1' _ {_words(n)}",
    lambda n: f"bash -c 'echo \"$@\"' _ {_words(n)}",
    lambda n: "bash -c 'echo \"$@\"' _ " + " ".join(f"f{k}" for k in range(n)),
]
_NO_READER_IDS = ["first-word", "every-word", "distinct-words"]


@pytest.mark.parametrize("build", _NO_READER, ids=_NO_READER_IDS)
def test_many_handed_words_with_no_reader_are_judged_quickly_and_allowed(
    project: Path, build: Builder
) -> None:
    assert _judged_within_the_hook_budget(build(_MANY), project) == Decision.ALLOW
    _assert_calls_grow_linearly(build, project)


_READER_AMONG_WORDS: list[Builder] = [
    lambda n: f"bash -c '\"$@\"' _ grep -R foo x {_words(n)}",
    lambda n: f"bash -c 'eval \"$1\"' _ 'grep -R foo x' {_words(n)}",
    lambda n: f"bash -c 'for w; do eval \"$w\"; done' _ {_words(n)} 'grep -R foo x'",
]
_READER_IDS = ["runs-every-word", "evals-the-first", "evals-each"]


@pytest.mark.parametrize("build", _READER_AMONG_WORDS, ids=_READER_IDS)
def test_a_reader_among_many_handed_words_is_denied_quickly(project: Path, build: Builder) -> None:
    assert _judged_within_the_hook_budget(build(_MANY), project) == Decision.DENY
    _assert_calls_grow_linearly(build, project)


@pytest.mark.parametrize(
    "command",
    [
        "bash -c 'shift; \"$@\"' _ a grep -R foo x",
        "bash -c '\"${@:2}\"' _ a grep -R foo x",
        "bash -c '$2 $3 $4 $5' _ a grep -R foo x",
    ],
)
def test_a_body_that_may_shift_its_handed_words_is_judged_from_every_position(
    project: Path, command: str
) -> None:
    assert _judged_within_the_hook_budget(command, project) == Decision.DENY


def test_a_body_handed_too_many_words_to_place_warns(project: Path) -> None:
    """GitHub #1075: no word names a protected file, so what the body reads is a doubt."""
    command = "bash -c 'shift; \"$@\"' _ " + _words(300)
    assert _judged_within_the_hook_budget(command, project) == Decision.ALLOW
    hook_input = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(project)}
    warning_for(SecretFileGuardHandler(), hook_input)


_CDPATH_CHAINS: list[tuple[Builder, int]] = [
    (lambda n: f"CDPATH=a {_CD} s; " * n + "cat *", 100),
    (lambda n: f"CDPATH=a {_CD} s; " * n + "cat *", 500),
    (lambda n: "CDPATH=a; " + f"{_CD} s; " * n + "cat *", 200),
]


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    ("build", "size"), _CDPATH_CHAINS, ids=["prefixed-100", "prefixed-500", "assigned-200"]
)
def test_long_cdpath_chains_are_judged_quickly_and_denied(
    project: Path, build: Builder, size: int
) -> None:
    """GitHub #958, the owner's rule: "secret guard dont fail close, fall back to
    warning. remember the threat model - this is not about containing a malicous
    model, its about heping models not to do stupid stuff accidently or
    misguidedly".

    With a link to a protected file in the project the complete link scan finds it and
    the chain is denied. With only a protected file (no link) the one stop is the
    directories a chained move could land in passing their cap, a budget stop, and the
    command holds no literal protected path: allowed, with an advisory saying so."""
    started = time.monotonic()
    decision, said = judge_with_context(build(size), project)
    assert time.monotonic() - started < scaled_cpu_seconds(_HOOK_BUDGET_SECONDS)
    if (project / "x" / "sub" / _PROTECTED).is_file():
        assert decision == Decision.ALLOW, said
        assert "passed their cap" in said, said
    else:
        assert decision == Decision.DENY, said
    _assert_calls_grow_linearly(build, project, size=25)


#: The characters that open quotes, substitutions, groups and escapes.
_OPENERS = "\"'$({\\"
#: About 100 KB of them in the hang-guard run; the growth check uses smaller sizes.
_ADVERSARIAL_LENGTH = 100_000


def _adversarial(length: int) -> str:
    return (_OPENERS * (length // len(_OPENERS) + 1))[:length]


_ADVERSARIAL: list[Builder] = [
    _adversarial,
    lambda n: f"echo {_adversarial(n)} | bash",
    lambda n: f"bash -c {_adversarial(n)}",
    lambda n: f"bash <<< {_adversarial(n)}",
    lambda n: f"diff <({_adversarial(n)}) o",
    lambda n: f"{_CD} {_adversarial(n)} && grep -R foo .",
]
_ADVERSARIAL_IDS = ["bare", "piped", "bash-c", "here-string", "process-sub", "moved"]


@pytest.mark.parametrize("build", _ADVERSARIAL, ids=_ADVERSARIAL_IDS)
def test_adversarial_length_input_is_judged_within_the_hook_budget(
    project: Path, monkeypatch: pytest.MonkeyPatch, build: Builder
) -> None:
    # Run to its end, the judgement's cost grows with the input, never with its square.
    _assert_calls_grow_linearly(build, project, size=1_250)
    # A hang guard with no verdict asserted: at full length the production deadlines
    # end the judgement, allowed or denied, well inside the hook's own timeout.
    restore_production_deadlines(monkeypatch)
    _judged_within_the_hook_budget(build(_ADVERSARIAL_LENGTH), project)


#: Shapes that made one parse step retry from every position: a whitespace run before
#: the segment's end, one root per ANSI-C word, a group per word read back to its head.
_SUPERLINEAR_SHAPES: list[tuple[Builder, int]] = [
    (lambda n: "grep -R x a" + " " * n + "a", 50_000),
    (lambda n: "grep -R foo " + " ".join(f"$'a{k}'" for k in range(n)), 12_500),
    (lambda n: "source " + "<(a) " * n, 20_000),
    (lambda n: "{ " * n + "grep -R foo src", 50_000),
    (lambda n: "f(){ " * n + "grep -R foo src", 20_000),
]
_SUPERLINEAR_IDS = ["whitespace-run", "ansi-c-words", "process-subs", "groups", "functions"]


def _search(command: str) -> None:
    try:
        recursive_search.search_reads(command, "/")
    except UncertainReadRootError:
        # A root it cannot place is a deny: the cost under test is how long that takes.
        pass


@pytest.mark.perf_sweep
@pytest.mark.parametrize(("build", "size"), _SUPERLINEAR_SHAPES, ids=_SUPERLINEAR_IDS)
def test_no_parse_step_retries_from_every_position(build: Builder, size: int) -> None:
    # A hang guard with no verdict asserted: at full size the production deadline ends
    # the search, placed or not, well inside the hook's own timeout.
    started = time.monotonic()
    _search(build(size))
    assert time.monotonic() - started < scaled_cpu_seconds(_HOOK_BUDGET_SECONDS)


#: The shapes whose search, run to its end, is also linear. Not ANSI-C words: one root
#: per word, run past the deadline, costs about 38x the CPU for 8x the words (6,250
#: against 781), so only the evaluation deadline bounds it, as the hang guard pins.
_LINEAR_TO_THE_END = [
    shape
    for shape, name in zip(_SUPERLINEAR_SHAPES, _SUPERLINEAR_IDS, strict=True)
    if name != "ansi-c-words"
]


@pytest.mark.parametrize(
    ("build", "size"),
    _LINEAR_TO_THE_END,
    ids=[name for name in _SUPERLINEAR_IDS if name != "ansi-c-words"],
)
def test_no_parse_step_retries_from_every_position_when_run_to_the_end(
    monkeypatch: pytest.MonkeyPatch, build: Builder, size: int
) -> None:
    # Never stopped by the half-second deadline, so what is measured is the parse itself
    # and not how soon a slow host reaches the deadline. A retry from every position is
    # quadratic inside one C call (a regex), which a call count cannot see, so growth is
    # measured in this thread's CPU time, which other processes on the host do not inflate.
    lengthen_deadlines(monkeypatch)
    small = size // (2 * SIZE_FACTOR)
    ratio = scaling_ratio(lambda n: _search(build(n)), small, build(SIZE_FACTOR * small))
    assert ratio <= SUPERLINEAR_RATIO, f"cost grew {ratio:.1f}x for {SIZE_FACTOR}x the input"


#: Each step that can spend the evaluation's time, and an everyday command that reaches it.
_SLOW_STEPS: list[tuple[Any, str, str]] = [
    (recursive_search, "search_reads", "grep -R foo src"),
    (recursive_search, "protected_reach", "grep -R foo src"),
    (recursive_search, "reached_through_links", "grep -R foo a"),
    (sfm, "effective_cwds", f"{_CD} src && grep -R foo ."),
    (sfm, "find_protected_mention_detail", "grep -R foo src"),
]


@pytest.mark.parametrize(
    ("owner", "name", "command"), _SLOW_STEPS, ids=[step[1] for step in _SLOW_STEPS]
)
def test_an_evaluation_that_runs_past_the_deadline_warns_wherever_the_time_went(
    project: Path, monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW
    real_clock = time.monotonic
    skew = [0.0]
    calls = [0]
    original: Callable[..., Any] = getattr(owner, name)

    def slow(*args: Any, **kwargs: Any) -> Any:
        found = original(*args, **kwargs)
        calls[0] += 1
        # Past every deadline, the fixture's generous ones included.
        skew[0] += JUMP_SECONDS
        return found

    monkeypatch.setattr(time, "monotonic", lambda: real_clock() + skew[0])
    monkeypatch.setattr(owner, name, slow)
    decision, said = judge_with_context(command, project)
    assert decision == Decision.ALLOW
    assert TOO_LONG_ADVISORY in said
    assert calls[0] > 0


#: A nested shell body the evaluation walks into, reaching nothing protected.
_HANDED_BODY = "bash -c 'grep -R foo src'"


def test_passing_the_deadline_warns(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _judge(_HANDED_BODY, project)[0] == Decision.ALLOW
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    decision, said = judge_with_context(_HANDED_BODY, project)
    assert decision == Decision.ALLOW
    assert TOO_LONG_ADVISORY in said


def test_passing_the_deadline_warns_on_a_plain_read_too(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    decision, said = judge_with_context("grep -R foo src", project)
    assert decision == Decision.ALLOW
    assert TOO_LONG_ADVISORY in said


def test_passing_the_deadline_still_denies_a_literal_protected_path(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    assert judge_with_context(f"grep -R foo src; cat {_PROTECTED}", project)[0] == Decision.DENY


def test_the_production_deadline_is_half_a_second_and_passing_it_warns(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _PRODUCTION_EVALUATION_DEADLINE == 0.5
    # Only this deadline is set back to production: the others stay out of reach.
    monkeypatch.setattr(
        recursive_search, "EVALUATION_DEADLINE_SECONDS", _PRODUCTION_EVALUATION_DEADLINE
    )
    readings = iter(range(1_000_000))
    # A clock that moves on 0.3 s at every reading: the third reading is past 0.5 s.
    monkeypatch.setattr(time, "monotonic", lambda: next(readings) * 0.3)
    decision, said = judge_with_context("grep -R foo src/", project)
    assert decision == Decision.ALLOW
    assert TOO_LONG_ADVISORY in said
