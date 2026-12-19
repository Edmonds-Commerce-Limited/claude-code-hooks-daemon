#!/usr/bin/env python3
"""Fail when a daemon start spends more CPU before binding its socket than the previous release did.

A slow start is what the owner saw first (Plan 00495): the status bar waits on the
daemon, and start CPU had grown from 1.0 s to 2.5 s over thirty releases with nothing
to say so. This check measures the same work ``cmd_start`` does before it binds the
socket (import the CLI, load the config, build and initialise the controller with the
non-essential steps deferred) in a fresh process on a throwaway project holding the
shipped example config.

The verdict is relative (GitHub #867): the PREVIOUS RELEASE is measured in the same
window as the candidate, interleaved (baseline, candidate, baseline, candidate, ...),
each with its own source on the path. The candidate passes when its median CPU is not
slower than the baseline's median by more than ``baseline_margin_seconds`` in
``CLAUDE/Performance/startup-budget.json``. The candidate's median is always reported
against the absolute ``cpu_seconds`` budget; while it is over and ``absolute_blocking``
is false that is a WARNING naming #867, and the 2 s absolute becomes blocking again when
#867 lands (v3.80.7), by flipping that one value.

CPU seconds, plus a load limit: CPU does not grow with the host's run queue, but it does
inflate under heavy contention, so the check refuses to measure when the one-minute load
average per core is above ``max_load_per_core`` and reports neither pass nor fail. A
failing round is measured again (``attempts`` rounds in all) and the check fails only
when every round fails, since a real slowdown shows in all of them and load noise does
not.

It runs as a release gate (CLAUDE/development/RELEASING.md, Step 8b), not in the
per-commit suite: a start-up measurement spends several CPU seconds per sample.

Usage:
    scripts/release/check_startup_budget.py [--budget-file PATH] [--python PATH]
        [--baseline-ref TAG] [--baseline-source DIR] [--max-load-per-core N]

``--python`` must be an interpreter that can import ``claude_code_hooks_daemon``
(default: the one running this script); each side's own ``src`` is put first on
``PYTHONPATH`` and the probe must import the package from there (else exit 2). The
baseline is the latest ``vX.Y.Z`` tag merged into HEAD, excluding a tag on HEAD's commit
and the tag of the ``pyproject.toml`` version, unless ``--baseline-ref`` names another
ref (exit 2 if the baseline is HEAD's own commit). Its source is a detached
``git worktree`` under ``untracked/``, removed afterwards (a failed removal is exit 2). ``--baseline-source`` names a directory holding ``src/`` and
``.claude/hooks-daemon.yaml.example`` instead (no git involved).

Exit codes:
    0 - candidate not slower than the baseline by more than the margin
    1 - slower in every round (or over a blocking absolute budget)
    2 - the measurement itself failed
    3 - the host is too loaded to measure; nothing was measured
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BUDGET_FILE = REPO_ROOT / "CLAUDE" / "Performance" / "startup-budget.json"
EXAMPLE_CONFIG_RELATIVE = Path(".claude") / "hooks-daemon.yaml.example"
SCRATCH_ROOT = REPO_ROOT / "untracked"
PROBE_TIMEOUT_SECONDS = 300
THROWAWAY_REMOTE = "https://example.invalid/throwaway.git"
RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_MEASUREMENT_FAILED = 2
EXIT_TOO_LOADED = 3

ABSOLUTE_ADVISORY_NOTE = "the 2 s absolute becomes blocking again when #867 lands (v3.80.7)"

# The work cmd_start does before the socket is bound. Total process CPU is printed, so
# interpreter start-up counts too.
_PROBE = """
import importlib, os, sys, time
from pathlib import Path
project = Path(sys.argv[1])
os.chdir(project)
cli = importlib.import_module("claude_code_hooks_daemon.daemon.cli")
print(importlib.import_module("claude_code_hooks_daemon").__file__)
config = cli.Config.find_and_load(project)
cli._build_initialised_controller(config, project, defer_nonessential_startup=True)
print(time.process_time())
"""


class MeasurementError(RuntimeError):
    """The start-up probe could not produce a CPU reading."""


@dataclass(frozen=True)
class Budget:
    """The recorded budget and how it is measured."""

    cpu_seconds: float
    samples: int
    attempts: int
    baseline_margin_seconds: float
    absolute_blocking: bool
    max_load_per_core: float


@dataclass(frozen=True)
class Verdict:
    """The outcome of one round of paired samples."""

    passed: bool
    candidate_median: float
    baseline_median: float
    margin_seconds: float
    budget_cpu: float
    over_absolute: bool
    candidate_samples: tuple[float, ...]
    baseline_samples: tuple[float, ...]


def load_budget(path: Path) -> Budget:
    """Read and validate the budget file.

    Raises:
        FileNotFoundError: the file does not exist.
        ValueError: a field is missing or out of range.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    for field in (
        "cpu_seconds",
        "samples",
        "attempts",
        "baseline_margin_seconds",
        "absolute_blocking",
        "max_load_per_core",
    ):
        if field not in data:
            raise ValueError(f"{path}: missing field {field!r}")
    for field in ("cpu_seconds", "samples", "attempts", "max_load_per_core"):
        if data[field] <= 0:
            raise ValueError(f"{path}: {field} must be positive, got {data[field]!r}")
    if data["baseline_margin_seconds"] < 0:
        raise ValueError(
            f"{path}: baseline_margin_seconds must not be negative, "
            f"got {data['baseline_margin_seconds']!r}"
        )
    if not isinstance(data["absolute_blocking"], bool):
        raise ValueError(
            f"{path}: absolute_blocking must be true or false, got {data['absolute_blocking']!r}"
        )
    return Budget(
        cpu_seconds=float(data["cpu_seconds"]),
        samples=int(data["samples"]),
        attempts=int(data["attempts"]),
        baseline_margin_seconds=float(data["baseline_margin_seconds"]),
        absolute_blocking=data["absolute_blocking"],
        max_load_per_core=float(data["max_load_per_core"]),
    )


def evaluate(baseline: list[float], candidate: list[float], budget: Budget) -> Verdict:
    """Judge one round: the candidate's median against the baseline's median and the budget."""
    if not baseline or not candidate:
        raise ValueError("no samples to evaluate")
    baseline_median = statistics.median(baseline)
    candidate_median = statistics.median(candidate)
    over_absolute = candidate_median > budget.cpu_seconds
    relative_ok = candidate_median - baseline_median <= budget.baseline_margin_seconds
    return Verdict(
        passed=relative_ok and not (over_absolute and budget.absolute_blocking),
        candidate_median=candidate_median,
        baseline_median=baseline_median,
        margin_seconds=budget.baseline_margin_seconds,
        budget_cpu=budget.cpu_seconds,
        over_absolute=over_absolute,
        candidate_samples=tuple(candidate),
        baseline_samples=tuple(baseline),
    )


def check(
    budget: Budget,
    measure_baseline: Callable[[], float],
    measure_candidate: Callable[[], float],
) -> Verdict:
    """Run up to ``budget.attempts`` interleaved rounds; pass on the first passing round."""
    verdict: Verdict | None = None
    for _ in range(budget.attempts):
        baseline: list[float] = []
        candidate: list[float] = []
        for _ in range(budget.samples):
            baseline.append(measure_baseline())
            candidate.append(measure_candidate())
        verdict = evaluate(baseline, candidate, budget)
        if verdict.passed:
            break
    assert verdict is not None  # attempts is validated positive
    return verdict


def load_per_core(
    getloadavg: Callable[[], tuple[float, float, float]] = os.getloadavg,
    cpu_count: Callable[[], int | None] = os.cpu_count,
) -> float:
    """The one-minute load average divided by the number of CPUs."""
    cores = cpu_count()
    if not cores:
        raise MeasurementError("cannot read the CPU count, so the host load cannot be judged")
    return getloadavg()[0] / cores


def latest_release_tag(tags: list[str]) -> str:
    """The highest ``vX.Y.Z`` tag in ``tags`` (numeric, so v3.80.10 beats v3.9.0)."""
    releases = [
        (tuple(int(n) for n in match.groups()), tag)
        for tag in tags
        if (match := RELEASE_TAG.match(tag))
    ]
    if not releases:
        raise MeasurementError("no release tag (vX.Y.Z) found to use as the baseline")
    return max(releases)[1]


def too_loaded_message(load: float, limit: float) -> str:
    """The refusal printed when the host is too loaded to measure."""
    return (
        f"startup-budget: the host is too loaded to measure: load per core is {load:.2f}, "
        f"above the limit of {limit:g}. Nothing was measured; this is neither a "
        "pass nor a fail. Run it again when the host is quiet."
    )


def gate(
    budget: Budget,
    *,
    measure_baseline: Callable[[], float],
    measure_candidate: Callable[[], float],
    baseline_label: str,
) -> tuple[int, str]:
    """Measure, compare and report. The load check is ``main``'s, made before this runs."""
    try:
        verdict = check(budget, measure_baseline, measure_candidate)
    except (MeasurementError, subprocess.TimeoutExpired) as exc:
        return EXIT_MEASUREMENT_FAILED, f"startup-budget: MEASUREMENT FAILED: {exc}"
    candidate_readings = ", ".join(f"{s:.2f}" for s in verdict.candidate_samples)
    baseline_readings = ", ".join(f"{s:.2f}" for s in verdict.baseline_samples)
    lines = [
        f"startup-budget: {'PASS' if verdict.passed else 'FAIL'}: candidate median "
        f"{verdict.candidate_median:.2f} s CPU against baseline {baseline_label} median "
        f"{verdict.baseline_median:.2f} s CPU (allowed margin {verdict.margin_seconds:g} s; "
        f"candidate {candidate_readings}; baseline {baseline_readings})"
    ]
    absolute = (
        f"startup-budget: absolute: candidate median {verdict.candidate_median:.2f} s CPU "
        f"against the {verdict.budget_cpu:g} s budget"
    )
    lines.append(
        f"{absolute} (blocking)"
        if budget.absolute_blocking
        else f"{absolute}; {ABSOLUTE_ADVISORY_NOTE}"
    )
    if verdict.over_absolute:
        lines.append(
            f"startup-budget: WARNING: the candidate is over the {verdict.budget_cpu:g} s "
            "absolute budget; see #867"
            + ("" if budget.absolute_blocking else " (advisory, not blocking)")
        )
    return (EXIT_PASS if verdict.passed else EXIT_FAIL), "\n".join(lines)


def make_project(root: Path, example_config: Path) -> Path:
    """Create the throwaway client project: a git repo holding the example config."""
    project = root / "project"
    (project / ".claude").mkdir(parents=True)
    shutil.copy(example_config, project / ".claude" / "hooks-daemon.yaml")
    for command in (["init", "-q"], ["remote", "add", "origin", THROWAWAY_REMOTE]):
        subprocess.run(["git", "-C", str(project), *command], check=True, capture_output=True)
    return project


def _lies_under(path: Path, root: Path) -> bool:
    """Whether ``path`` is ``root`` or beneath it, comparing ``parts`` once.

    Not ``Path.is_relative_to``, which walks ``parents`` at O(depth^2) from Python 3.12
    (semgrep rule pathlib-quadratic-containment). The daemon's own helper is not
    imported: this script never loads the package it measures.
    """
    root_parts = root.parts
    return path.parts[: len(root_parts)] == root_parts


def measure_start_cpu(python: str, project: Path, source: Path) -> float:
    """CPU seconds one fresh process spends on the daemon's pre-bind start-up work.

    ``source`` is the checkout whose ``src`` is put first on ``PYTHONPATH``; the probe
    reports where it imported the package from, and that must be under it, so a source
    that lacks the package cannot silently measure some other install.

    Raises:
        MeasurementError: the probe failed or imported the package from elsewhere.
    """
    env = {**os.environ}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(source / "src"), env.get("PYTHONPATH")]))
    result = subprocess.run(
        [python, "-c", _PROBE, str(project)],
        capture_output=True,
        text=True,
        timeout=PROBE_TIMEOUT_SECONDS,
        check=False,
        env=env,
    )
    if result.returncode != 0:
        raise MeasurementError(f"probe exited {result.returncode}: {result.stderr.strip()}")
    lines = result.stdout.strip().splitlines()
    try:
        imported_from, cpu = lines[-2], float(lines[-1])
    except (ValueError, IndexError) as exc:
        raise MeasurementError(
            f"probe printed no source and CPU reading: {result.stdout!r}"
        ) from exc
    expected = (source / "src").resolve()
    if not _lies_under(Path(imported_from).resolve(), expected):
        raise MeasurementError(
            f"the probe imported claude_code_hooks_daemon from {imported_from}, not from "
            f"{expected}; the source is missing the package, so this would measure another install"
        )
    return cpu


def _git(*args: str, repo: Path = REPO_ROOT) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise MeasurementError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _commit_of(repo: Path, ref: str) -> str:
    return _git("rev-parse", "--verify", f"{ref}^{{commit}}", repo=repo).strip()


def select_baseline_tag(repo: Path = REPO_ROOT) -> str:
    """The latest release tag merged into HEAD that is not the candidate itself.

    Tags on other lines are not merged into HEAD, so a hotfix line never picks a newer
    line. A tag on HEAD's own commit, or named for the version in ``pyproject.toml``, is
    the candidate's, so it is never the baseline (a resumed or retried release has it).

    Raises:
        MeasurementError: no tag qualifies.
    """
    head = _commit_of(repo, "HEAD")
    version = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    tags = [
        tag
        for tag in _git("tag", "--merged", "HEAD", repo=repo).split()
        if tag != f"v{version}" and _commit_of(repo, tag) != head
    ]
    return latest_release_tag(tags)


def resolve_baseline_ref(repo: Path, explicit: str | None) -> str:
    """The baseline ref: ``explicit`` or the selected tag; never HEAD's own commit.

    Raises:
        MeasurementError: the ref is the candidate's commit, or none can be chosen.
    """
    ref = explicit or select_baseline_tag(repo)
    if _commit_of(repo, ref) == _commit_of(repo, "HEAD"):
        raise MeasurementError(f"baseline {ref} is the candidate's own commit; nothing to compare")
    return ref


def _remove_baseline(checkout: Path | None, parent: Path | None, repo: Path) -> list[str]:
    """Remove the baseline worktree (never forced) and its directory; return what failed."""
    problems: list[str] = []
    if checkout is not None and checkout.exists():
        try:
            _git("worktree", "remove", str(checkout), repo=repo)
        except MeasurementError as exc:
            problems.append(f"could not remove the baseline worktree {checkout}: {exc}")
    if parent is not None and parent.exists():
        try:
            parent.rmdir()
        except OSError as exc:
            problems.append(f"could not remove the baseline directory {parent}: {exc}")
    return problems


@contextlib.contextmanager
def baseline_checkout(
    ref: str, *, repo: Path = REPO_ROOT, scratch_root: Path = SCRATCH_ROOT
) -> Iterator[Path]:
    """A detached worktree of ``ref`` under ``scratch_root``, removed (not forced) afterwards.

    A failure to remove it never replaces the caller's own exception: it is added to
    that exception as a note. After a clean body it raises, naming the leftover path.

    Raises:
        MeasurementError: the worktree could not be added, or could not be removed.
    """
    parent: Path | None = None
    checkout: Path | None = None
    try:
        scratch_root.mkdir(exist_ok=True)
        parent = Path(tempfile.mkdtemp(prefix="startup-baseline-", dir=scratch_root))
        checkout = parent / "checkout"
        _git("worktree", "add", "--detach", str(checkout), ref, repo=repo)
        yield checkout
    except BaseException as body_error:
        for problem in _remove_baseline(checkout, parent, repo):
            body_error.add_note(problem)
        raise
    problems = _remove_baseline(checkout, parent, repo)
    if problems:
        raise MeasurementError("; ".join(problems))


def _measure(python: str, project: Path, source: Path) -> Callable[[], float]:
    return lambda: measure_start_cpu(python, project, source)


def main(argv: list[str] | None = None) -> int:
    """Measure, compare, print the verdict; return the exit code."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--budget-file", type=Path, default=DEFAULT_BUDGET_FILE)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--baseline-ref", help="baseline git ref (default: latest vX.Y.Z tag)")
    parser.add_argument("--baseline-source", type=Path, help="directory holding the baseline src/")
    parser.add_argument("--max-load-per-core", type=float, help="override the budget's load limit")
    args = parser.parse_args(argv)

    try:
        budget = load_budget(args.budget_file)
    except (OSError, ValueError, TypeError) as exc:
        print(
            f"startup-budget: MEASUREMENT FAILED: bad budget file {args.budget_file}: {exc}",
            file=sys.stderr,
        )
        return EXIT_MEASUREMENT_FAILED
    max_load = (
        args.max_load_per_core if args.max_load_per_core is not None else budget.max_load_per_core
    )
    if max_load <= 0:
        parser.error("--max-load-per-core must be positive")
    try:
        load = load_per_core()
    except MeasurementError as exc:
        print(f"startup-budget: MEASUREMENT FAILED: {exc}", file=sys.stderr)
        return EXIT_MEASUREMENT_FAILED
    if load > max_load:  # refuse before provisioning anything
        print(too_loaded_message(load, max_load), file=sys.stderr)
        return EXIT_TOO_LOADED

    # The try encloses the ExitStack: the baseline checkout is removed when the
    # stack exits, and a removal failure raised there is a measurement failure too.
    try:
        with contextlib.ExitStack() as stack:
            if args.baseline_source is not None:
                baseline_source, label = args.baseline_source, str(args.baseline_source)
            else:
                label = resolve_baseline_ref(REPO_ROOT, args.baseline_ref)
                baseline_source = stack.enter_context(baseline_checkout(label))
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="startup-budget-")))
            baseline_project = make_project(
                tmp / "baseline", baseline_source / EXAMPLE_CONFIG_RELATIVE
            )
            candidate_project = make_project(tmp / "candidate", REPO_ROOT / EXAMPLE_CONFIG_RELATIVE)
            measure_baseline = _measure(args.python, baseline_project, baseline_source)
            measure_candidate = _measure(args.python, candidate_project, REPO_ROOT)
            measure_baseline()  # warm the file cache; not counted
            measure_candidate()
            code, text = gate(
                budget,
                measure_baseline=measure_baseline,
                measure_candidate=measure_candidate,
                baseline_label=label,
            )
    except (
        MeasurementError,
        subprocess.TimeoutExpired,
        subprocess.CalledProcessError,
        OSError,
    ) as exc:
        print(f"startup-budget: MEASUREMENT FAILED: {exc}", file=sys.stderr)
        return EXIT_MEASUREMENT_FAILED
    print(text, file=sys.stderr if code == EXIT_MEASUREMENT_FAILED else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
