#!/usr/bin/env python3
"""Hot-path benchmark: the standard payloads through an in-process controller (Plan 00652).

The controller is built the way daemon start-up builds it (``_build_initialised_controller``
with the deferred start-up work held back), every PreToolUse and PostToolUse handler's
``matches()`` and ``handle()`` is timed, and each payload is sent through
``DaemonController.process_request`` after a few warm-up requests.

Times are CPU time: ``time.process_time`` around a request (every thread of this
process, so the bounded dispatch thread counts) and ``time.thread_time`` inside a
handler call (the thread that ran it). Wall time is reported beside them.

Subcommands:
    run    print the medians per payload, slowest handlers first (``--json`` for all of it)
    check  compare with ``CLAUDE/Performance/hot-path-budget.json``; exit 1 if a payload or a
           handler is over budget in every attempt

The project's verdict log is written under its own untracked directory, so run this on a
worktree or a throwaway project, never on a checkout whose daemon is serving: the check
refuses a project whose daemon pid file names a live process.

Profiling one payload: ``--profile OUT.pstats`` writes a cProfile of the measured
requests; for a flame graph run the script under ``py-spy record -o out.svg -- python ...``.
"""

from __future__ import annotations

import argparse
import cProfile
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_PAYLOAD_DIR: Final[Path] = REPO_ROOT / "scripts" / "perf" / "payloads"
DEFAULT_BUDGET_FILE: Final[Path] = REPO_ROOT / "CLAUDE" / "Performance" / "hot-path-budget.json"
PROJECT_PLACEHOLDER: Final[str] = "${PROJECT}"
CONFIG_RELATIVE: Final[Path] = Path(".claude") / "hooks-daemon.yaml"
TIMED_EVENTS: Final[frozenset[str]] = frozenset({"PreToolUse", "PostToolUse"})
TIMED_METHODS: Final[tuple[str, ...]] = ("matches", "handle")
MS_PER_SECOND: Final[float] = 1000.0
DEFAULT_ROUNDS: Final[int] = 20
DEFAULT_WARMUP: Final[int] = 3
TOP_HANDLERS_SHOWN: Final[int] = 5
PID_FILE_GLOB: Final[str] = "daemon-*.pid"
DESCRIPTION: Final[str] = (
    "Hot-path benchmark: the standard payloads through an in-process controller."
)


@dataclass(frozen=True)
class PayloadStats:
    """Medians for one payload, in milliseconds."""

    request_cpu_ms: float
    request_wall_ms: float
    handler_cpu_ms: dict[str, float]


@dataclass(frozen=True)
class Budget:
    """The stored hot-path budget (``hot-path-budget.json``)."""

    config: str
    rounds: int
    warmup: int
    attempts: int
    request_cpu_ms: dict[str, float]
    handler_cpu_ms: float
    handler_overrides: dict[str, dict[str, float]] = field(default_factory=dict)


def median(values: list[float]) -> float:
    """The median of ``values``.

    Raises:
        ValueError: If ``values`` is empty.
    """
    if not values:
        raise ValueError("median of no values")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def load_payloads(payload_dir: Path, project: Path) -> dict[str, dict[str, Any]]:
    """Every ``*.json`` request envelope in ``payload_dir``, with the project path filled in.

    Raises:
        ValueError: If the directory holds no payload.
    """
    payloads: dict[str, dict[str, Any]] = {}
    for path in sorted(payload_dir.glob("*.json")):
        text = path.read_text(encoding="utf-8").replace(PROJECT_PLACEHOLDER, str(project))
        payloads[path.stem] = json.loads(text)
    if not payloads:
        raise ValueError(f"no payloads in {payload_dir}")
    return payloads


def _positive_number(document: dict[str, Any], key: str) -> float:
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"budget key {key!r} must be a positive number, got {value!r}")
    return float(value)


def _number_map(document: dict[str, Any], key: str) -> dict[str, float]:
    raw = document.get(key)
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"budget key {key!r} must be a non-empty mapping")
    return {str(name): _positive_number(raw, name) for name in raw}


def load_budget(path: Path) -> Budget:
    """Read and validate the budget file.

    Raises:
        ValueError: If a key is missing or of the wrong type.
    """
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"{path} must hold a JSON object")
    config = document.get("config")
    if not isinstance(config, str) or not config:
        raise ValueError("budget key 'config' must name the config file to measure")
    overrides_raw = document.get("handler_overrides", {})
    if not isinstance(overrides_raw, dict):
        raise ValueError("budget key 'handler_overrides' must be a mapping")
    return Budget(
        config=config,
        rounds=int(_positive_number(document, "rounds")),
        warmup=int(_positive_number(document, "warmup")),
        attempts=int(_positive_number(document, "attempts")),
        request_cpu_ms=_number_map(document, "request_cpu_ms"),
        handler_cpu_ms=_positive_number(document, "handler_cpu_ms"),
        handler_overrides={
            str(payload): _number_map(overrides_raw, payload) for payload in overrides_raw
        },
    )


def check_budget(
    results: dict[str, PayloadStats], budget: Budget, *, factor: float = 1.0
) -> list[str]:
    """Every payload request and handler call over its budget, as readable lines.

    Args:
        results: Medians per payload.
        budget: The stored budget.
        factor: Multiplier on every bound (a tracer such as coverage slows Python down).

    Raises:
        ValueError: If ``factor`` is not positive.
    """
    if factor <= 0:
        raise ValueError(f"factor must be positive, got {factor}")
    violations: list[str] = []
    for payload, limit in sorted(budget.request_cpu_ms.items()):
        stats = results.get(payload)
        if stats is None:
            violations.append(f"{payload}: not measured")
            continue
        if stats.request_cpu_ms > limit * factor:
            violations.append(
                f"{payload}: request {stats.request_cpu_ms:.2f} ms CPU > {limit * factor:.2f} ms"
            )
        overrides = budget.handler_overrides.get(payload, {})
        for handler, spent in sorted(stats.handler_cpu_ms.items()):
            handler_limit = overrides.get(handler, budget.handler_cpu_ms) * factor
            if spent > handler_limit:
                violations.append(
                    f"{payload}: handler {handler} {spent:.2f} ms CPU > {handler_limit:.2f} ms"
                )
    return violations


def _pid_alive(pid: int) -> bool:
    """Whether a process with this pid exists (one owned by another user counts)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _live_daemon_pid(untracked: Path) -> int | None:
    """The pid of a running daemon recorded under ``untracked``, if any."""
    for pid_file in untracked.glob(PID_FILE_GLOB):
        text = pid_file.read_text(encoding="utf-8").strip()
        if text.isdigit() and _pid_alive(int(text)):
            return int(text)
    return None


def build_controller(project: Path) -> Any:
    """A controller over ``project``, built the way daemon start-up builds it.

    Returns ``Any`` because the daemon package is imported lazily, after ``sys.path``
    names this checkout's ``src``.

    Raises:
        RuntimeError: If a live daemon serves this project (its verdict log would be shared).
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.core.data_layer import reset_data_layer
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.daemon.cli import _build_initialised_controller

    config_path = project / CONFIG_RELATIVE
    reset_data_layer()
    ProjectContext.reset()
    ProjectContext.initialize(config_path)
    pid = _live_daemon_pid(ProjectContext.daemon_untracked_dir())
    if pid is not None:
        ProjectContext.reset()
        raise RuntimeError(
            f"a daemon (pid {pid}) serves {project}; benchmark a worktree or a copy instead"
        )
    controller = _build_initialised_controller(
        Config.load(config_path), project, defer_nonessential_startup=True
    )
    controller.take_deferred_startup()
    return controller


def release_project() -> None:
    """Forget the project context and data layer ``build_controller`` set up."""
    from claude_code_hooks_daemon.core.data_layer import reset_data_layer
    from claude_code_hooks_daemon.core.project_context import ProjectContext

    ProjectContext.reset()
    reset_data_layer()


class HandlerTimer:
    """Per-request CPU time of every timed handler, by handler name."""

    def __init__(self) -> None:
        self.spent: dict[str, float] = {}

    def wrap(self, method: Callable[..., Any]) -> Callable[..., Any]:
        """``method`` timed into ``spent`` under its instance's handler name."""

        def timed(handler: Any, *args: Any, **kwargs: Any) -> Any:
            start = time.thread_time()
            try:
                return method(handler, *args, **kwargs)
            finally:
                elapsed = (time.thread_time() - start) * MS_PER_SECOND
                self.spent[handler.name] = self.spent.get(handler.name, 0.0) + elapsed

        return timed

    @contextmanager
    def installed(self, controller: Any) -> Iterator[None]:
        """Time every PreToolUse and PostToolUse handler class while the block runs."""
        classes: set[type] = set()
        for event, handlers in controller.get_router().get_all_handlers().items():
            if event in TIMED_EVENTS:
                classes.update(type(handler) for handler in handlers)
        saved: list[tuple[type, str, Any, bool]] = []
        originals = {(cls, name): getattr(cls, name) for cls in classes for name in TIMED_METHODS}
        for (cls, name), original in originals.items():
            saved.append((cls, name, original, name in cls.__dict__))
            setattr(cls, name, self.wrap(original))
        try:
            yield
        finally:
            for cls, name, original, owned in saved:
                if owned:
                    setattr(cls, name, original)
                else:
                    delattr(cls, name)


def measure_payload(
    controller: Any, timer: HandlerTimer, payload: dict[str, Any], *, rounds: int, warmup: int
) -> PayloadStats:
    """Median request and handler CPU time of ``rounds`` requests after ``warmup``."""
    for _ in range(warmup):
        controller.process_request(json.loads(json.dumps(payload)))
    cpu: list[float] = []
    wall: list[float] = []
    per_handler: dict[str, list[float]] = {}
    for _ in range(rounds):
        request = json.loads(json.dumps(payload))
        timer.spent = {}
        cpu_start = time.process_time()
        wall_start = time.perf_counter()
        controller.process_request(request)
        wall.append((time.perf_counter() - wall_start) * MS_PER_SECOND)
        cpu.append((time.process_time() - cpu_start) * MS_PER_SECOND)
        for name, spent in timer.spent.items():
            per_handler.setdefault(name, []).append(spent)
    return PayloadStats(
        request_cpu_ms=median(cpu),
        request_wall_ms=median(wall),
        handler_cpu_ms={
            name: median(values + [0.0] * (rounds - len(values)))
            for name, values in per_handler.items()
        },
    )


def run_benchmark(
    project: Path,
    payloads: dict[str, dict[str, Any]],
    *,
    rounds: int,
    warmup: int,
    profile: Path | None = None,
) -> dict[str, PayloadStats]:
    """Medians for every payload against one controller over ``project``."""
    controller = build_controller(project)
    timer = HandlerTimer()
    profiler = cProfile.Profile() if profile is not None else None
    results: dict[str, PayloadStats] = {}
    try:
        with timer.installed(controller):
            if profiler is not None:
                profiler.enable()
            for name, payload in payloads.items():
                results[name] = measure_payload(
                    controller, timer, payload, rounds=rounds, warmup=warmup
                )
            if profiler is not None:
                profiler.disable()
    finally:
        release_project()
    if profiler is not None and profile is not None:
        profiler.dump_stats(str(profile))
    return results


def check_with_retry(
    project: Path, payloads: dict[str, dict[str, Any]], budget: Budget, *, factor: float = 1.0
) -> list[str]:
    """The budget violations left after up to ``budget.attempts`` rounds; empty passes."""
    violations: list[str] = []
    for _ in range(budget.attempts):
        results = run_benchmark(project, payloads, rounds=budget.rounds, warmup=budget.warmup)
        violations = check_budget(results, budget, factor=factor)
        if not violations:
            return []
    return violations


def _report(results: dict[str, PayloadStats]) -> str:
    lines = [f"{'payload':<10} {'cpu p50':>9} {'wall p50':>9}  slowest handlers (CPU ms)"]
    for name, stats in results.items():
        top = sorted(stats.handler_cpu_ms.items(), key=lambda item: item[1], reverse=True)
        shown = "; ".join(f"{h} {ms:.2f}" for h, ms in top[:TOP_HANDLERS_SHOWN])
        lines.append(
            f"{name:<10} {stats.request_cpu_ms:>9.2f} {stats.request_wall_ms:>9.2f}  {shown}"
        )
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("command", choices=("run", "check"))
    parser.add_argument("--project", type=Path, default=REPO_ROOT)
    parser.add_argument("--payloads", type=Path, default=DEFAULT_PAYLOAD_DIR)
    parser.add_argument("--only", nargs="*", default=None, help="payload names to run")
    parser.add_argument("--rounds", type=int, default=DEFAULT_ROUNDS)
    parser.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    parser.add_argument("--budget-file", type=Path, default=DEFAULT_BUDGET_FILE)
    parser.add_argument("--json", type=Path, default=None, help="write every median here")
    parser.add_argument("--profile", type=Path, default=None, help="write a cProfile here")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _parser().parse_args(argv)
    # Handlers log as they would in the daemon (the cost is real); only the output is dropped.
    logging.basicConfig(handlers=[logging.NullHandler()], level=logging.INFO, force=True)
    project = args.project.resolve()
    payloads = load_payloads(args.payloads, project)
    if args.only:
        unknown = sorted(set(args.only) - set(payloads))
        if unknown:
            raise SystemExit(f"unknown payloads: {', '.join(unknown)}")
        payloads = {name: payloads[name] for name in args.only}
    if args.command == "check":
        violations = check_with_retry(project, payloads, load_budget(args.budget_file))
        print("\n".join(violations) if violations else "PASS: inside the hot-path budget")
        return 1 if violations else 0
    results = run_benchmark(
        project, payloads, rounds=args.rounds, warmup=args.warmup, profile=args.profile
    )
    print(_report(results))
    if args.json is not None:
        args.json.write_text(
            json.dumps({name: vars(stats) for name, stats in results.items()}, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(REPO_ROOT / "src"))
    sys.exit(main())
