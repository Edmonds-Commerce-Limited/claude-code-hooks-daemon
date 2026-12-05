#!/usr/bin/env python3
"""Measure the hooks daemon's start-up memory (Plan 00648 Task 1.1, GitHub #401).

Four measurements, each a subcommand, none of which touches a running daemon:

``daemon``      Start a SEPARATE daemon for a throwaway project root, sample its
                VmRSS / VmHWM / RssAnon / Pss / Uss at 5 s, 30 s and 120 s, then
                stop it. Prints JSON.
``importtime``  ``python -X importtime`` over the start-up import path; prints the
                heaviest cumulative imports.
``handlers``    In-process: RSS after the core imports, after handler discovery, and
                the tracemalloc cost of each handler module, plus the third-party
                modules loaded.
``peak``        In-process: RSS and VmHWM after each start-up stage, and with
                ``--trace`` the top tracemalloc allocation sites at the traced peak.
``gitscan``     In-process, read-only: the memory one whole-repository git
                file-state scan costs for a given repository.
``replay``      In-process: drive the controller through N synthetic hook events
                (Task 1.2), dumping tracemalloc snapshots after a warm-up and at
                the end, with the size of each candidate cache at the start and after
                each tenth of the events (eleven checkpoints).
``diff``        Top allocation sites by size growth between two snapshots.

Run it with the project venv's python and ``PYTHONPATH=<checkout>/src``. See
``CLAUDE/Plan/Completed/00648-daemon-memory-trim/BASELINE.md`` for the exact commands.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import pkgutil
import re
import shutil
import subprocess
import sys
import threading
import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path

SAMPLE_SECONDS: tuple[int, ...] = (5, 30, 120)
DAEMON_CLI_MODULE = "claude_code_hooks_daemon.daemon.cli"
HANDLERS_PACKAGE = "claude_code_hooks_daemon.handlers"
STARTUP_IMPORTS = (
    "import claude_code_hooks_daemon.daemon.cli;"
    "import claude_code_hooks_daemon.daemon.server;"
    "from claude_code_hooks_daemon.handlers.registry import HandlerRegistry;"
    "HandlerRegistry().discover()"
)
STATUS_FIELDS = ("VmRSS", "VmHWM", "RssAnon", "Threads")
COMMAND_TIMEOUT_SECONDS = 120
STOP_TIMEOUT_SECONDS = 60
TOP_N_IMPORTS = 20
TOP_N_ALLOCATIONS = 25
PEAK_POLL_SECONDS = 0.005
PEAK_GROWTH_FACTOR = 1.05


_IMPORT_ROW = re.compile(
    r"^import time:\s*(?P<self>\d+)\s*\|\s*(?P<cumulative>\d+)\s*\|(?P<name>.*)$", re.MULTILINE
)


@dataclass(frozen=True)
class ImportRow:
    """One line of ``-X importtime`` output."""

    self_us: int
    cumulative_us: int
    name: str


def kib_to_mib(kib: int) -> float:
    """Convert kibibytes to mebibytes."""
    return kib / 1024


def parse_status(text: str) -> dict[str, int]:
    """Read the memory fields of ``/proc/<pid>/status`` (values in kB, Threads a count)."""
    found: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key in STATUS_FIELDS and rest.split():
            found[key] = int(rest.split()[0])
    return found


def parse_smaps_rollup(text: str) -> dict[str, int]:
    """Pss and Uss (Private_Clean + Private_Dirty) in kB from ``smaps_rollup``."""
    fields: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key in ("Pss", "Private_Clean", "Private_Dirty") and rest.split():
            fields[key] = int(rest.split()[0])
    if "Pss" not in fields:
        return {}
    uss = fields.get("Private_Clean", 0) + fields.get("Private_Dirty", 0)
    return {"Pss": fields["Pss"], "Uss": uss}


def parse_importtime(text: str) -> list[ImportRow]:
    """Parse ``-X importtime`` stderr into rows, heaviest cumulative first."""
    rows: list[ImportRow] = []
    for match in _IMPORT_ROW.finditer(text):
        rows.append(ImportRow(int(match["self"]), int(match["cumulative"]), match["name"].strip()))
    return sorted(rows, key=lambda row: row.cumulative_us, reverse=True)


def read_proc(pid: int) -> dict[str, int]:
    """Memory figures of ``pid`` right now (kB), including Pss/Uss where readable."""
    base = Path("/proc") / str(pid)
    figures = parse_status((base / "status").read_text(encoding="utf-8"))
    try:
        rollup = (base / "smaps_rollup").read_text(encoding="utf-8")
    except OSError as exc:
        figures["smaps_rollup_error"] = exc.errno or -1
        return figures
    figures.update(parse_smaps_rollup(rollup))
    return figures


def current_status() -> dict[str, int]:
    """This process's own memory figures."""
    return read_proc(os.getpid())


def prepare_scratch_root(source: Path, root: Path) -> None:
    """Build a throwaway project root that carries ``source``'s daemon config.

    The config and the project plugin directories are copied so the throwaway
    daemon loads the same handler set as this checkout's. A git remote is added
    because the daemon refuses a project without ``origin``.
    """
    claude_dir = root / ".claude"
    (root / "untracked").mkdir(parents=True, exist_ok=True)
    claude_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / ".claude" / "hooks-daemon.yaml", claude_dir / "hooks-daemon.yaml")
    for name in ("hooks", "project-handlers"):
        origin = source / ".claude" / name
        if origin.is_dir() and not (claude_dir / name).exists():
            shutil.copytree(origin, claude_dir / name)
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=COMMAND_TIMEOUT_SECONDS)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://example.invalid/probe.git"],
        check=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )


def _cli(root: Path, verb: str, checkout: Path) -> subprocess.CompletedProcess[str]:
    """Run one daemon CLI verb against the throwaway ``root``."""
    env = dict(os.environ, PYTHONPATH=str(checkout / "src"))
    return subprocess.run(
        [sys.executable, "-m", DAEMON_CLI_MODULE, "--project-root", str(root), verb],
        capture_output=True,
        text=True,
        env=env,
        timeout=COMMAND_TIMEOUT_SECONDS,
        check=False,
    )


def refuse_existing_root(root: Path, flag: str = "--root") -> None:
    """Raise unless ``root`` is absent or an empty directory; ``flag`` names it in the error."""
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError(f"{flag} must be a new, empty directory, not {root}")


def _pid_from_start_output(output: str) -> int:
    """The daemon PID from ``Daemon started successfully (PID: N)``."""
    for line in output.splitlines():
        if "(PID:" in line:
            return int(line.split("(PID:")[1].split(")")[0])
    raise RuntimeError(f"no PID in start output: {output!r}")


def prepare_full_clone(checkout: Path, root: Path) -> None:
    """Make ``root`` a local clone of ``checkout``'s HEAD: a project of this repo's real size.

    The minimal root of :func:`prepare_scratch_root` has no plans, docs or
    branches, so it under-reports the work a daemon does for a real project.
    """
    subprocess.run(
        ["git", "clone", "-q", "--local", str(checkout), str(root)],
        check=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )
    (root / "untracked").mkdir(exist_ok=True)


def measure_daemon(checkout: Path, root: Path, full_clone: bool) -> dict[str, dict[str, int]]:
    """Start a daemon for ``root``, sample it at ``SAMPLE_SECONDS``, stop it.

    ``root`` must be a new, empty directory: a daemon is started and stopped for
    it, so pointing it at a real project would stop that project's daemon.
    """
    refuse_existing_root(root)
    if full_clone:
        prepare_full_clone(checkout, root)
    else:
        prepare_scratch_root(checkout, root)
    started = _cli(root, "start", checkout)
    if started.returncode != 0:
        raise RuntimeError(f"daemon did not start: {started.stderr}")
    samples: dict[str, dict[str, int]] = {}
    try:
        pid = _pid_from_start_output(started.stdout)
        begin = time.monotonic()
        for seconds in SAMPLE_SECONDS:
            time.sleep(max(0.0, begin + seconds - time.monotonic()))
            samples[f"{seconds}s"] = read_proc(pid)
    finally:
        stopped = _cli(root, "stop", checkout)
        if stopped.returncode != 0:
            print(f"WARNING: stop failed: {stopped.stderr}", file=sys.stderr)
    return samples


def measure_importtime(top: int) -> list[ImportRow]:
    """Run the start-up imports under ``-X importtime``; the heaviest ``top`` rows."""
    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-c", STARTUP_IMPORTS],
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
        check=False,
    )
    return parse_importtime(result.stderr)[:top]


def _stdlib_names() -> frozenset[str]:
    return frozenset(sys.stdlib_module_names)


def _third_party(modules: set[str]) -> list[str]:
    """Top-level names in ``modules`` that are neither stdlib nor this package."""
    own = {"claude_code_hooks_daemon"}
    stdlib = _stdlib_names()
    tops = {name.split(".")[0] for name in modules}
    return sorted(top for top in tops - stdlib - own if not top.startswith("_"))


def measure_handlers(top: int) -> dict[str, object]:
    """RSS before and after discovery, and the tracemalloc cost of each handler module."""
    importlib.import_module(DAEMON_CLI_MODULE)
    importlib.import_module("claude_code_hooks_daemon.daemon.server")
    core = current_status()
    core_modules = set(sys.modules)
    package = importlib.import_module(HANDLERS_PACKAGE)
    registry_module = importlib.import_module("claude_code_hooks_daemon.handlers.registry")
    modnames = [
        name
        for _importer, name, ispkg in pkgutil.walk_packages(
            package.__path__, f"{HANDLERS_PACKAGE}."
        )
        if not ispkg and not name.endswith("__init__") and "test" not in name
    ]
    registry_module.clear_discovery_cache()
    tracemalloc.start()
    per_module: list[tuple[str, int, list[str]]] = []
    for name in modnames:
        before = tracemalloc.get_traced_memory()[0]
        known = set(sys.modules)
        importlib.import_module(name)
        grown = tracemalloc.get_traced_memory()[0] - before
        newly = _third_party(set(sys.modules) - known)
        per_module.append((name, grown, newly))
    tracemalloc.stop()
    after = current_status()
    per_module.sort(key=lambda item: item[1], reverse=True)
    pulled_in = _third_party(set(sys.modules) - core_modules)
    return {
        "core": core,
        "after_discovery": after,
        "handler_modules": len(modnames),
        "top_handlers_bytes": [
            {"module": n.removeprefix(f"{HANDLERS_PACKAGE}."), "bytes": b, "new_third_party": t}
            for n, b, t in per_module[:top]
        ],
        "third_party_loaded_by_handlers": pulled_in,
        "third_party_loaded_by_core": _third_party(core_modules),
        "total_handler_bytes": sum(item[1] for item in per_module),
    }


class _PeakWatcher(threading.Thread):
    """Snapshot tracemalloc each time the traced total reaches a new high."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.stop_event = threading.Event()
        self.best_traced = 0
        self.snapshot: tracemalloc.Snapshot | None = None

    def run(self) -> None:
        while not self.stop_event.is_set():
            current = tracemalloc.get_traced_memory()[0]
            if current > self.best_traced * PEAK_GROWTH_FACTOR:
                self.best_traced = current
                self.snapshot = tracemalloc.take_snapshot()
            time.sleep(PEAK_POLL_SECONDS)


def measure_peak(project_root: Path, top: int, trace: bool) -> dict[str, object]:
    """Memory after each start-up stage, and (with ``trace``) the allocation sites at the peak.

    tracemalloc itself costs real memory, so the stage RSS figures are only
    honest with ``trace`` off; the allocation sites need it on.
    """
    cli = importlib.import_module(DAEMON_CLI_MODULE)
    config_module = importlib.import_module("claude_code_hooks_daemon.config.models")
    stages: dict[str, dict[str, int]] = {"after_imports": current_status()}
    watcher = _PeakWatcher()
    if trace:
        tracemalloc.start(8)
        watcher.start()
    config = config_module.Config.find_and_load(project_root)
    stages["after_config_load"] = current_status()
    controller = cli._build_initialised_controller(
        config, project_root, defer_nonessential_startup=True
    )
    stages["after_controller_initialised"] = current_status()
    for description, step in controller.take_deferred_startup():
        step()
        stages[f"after_deferred: {description}"] = current_status()
    watcher.stop_event.set()
    peak = 0
    snapshot = None
    if trace:
        watcher.join()
        peak = tracemalloc.get_traced_memory()[1]
        snapshot = watcher.snapshot
        tracemalloc.stop()
    sites: list[dict[str, object]] = []
    if snapshot is not None:
        for stat in snapshot.statistics("lineno")[:top]:
            frame = stat.traceback[0]
            sites.append({"site": f"{frame.filename}:{frame.lineno}", "bytes": stat.size})
    return {
        "stages": stages,
        "tracemalloc_peak_bytes": peak,
        "snapshot_traced_bytes": watcher.best_traced,
        "top_sites_at_peak": sites,
    }


def measure_gitscan(project_root: Path) -> dict[str, object]:
    """RSS and high-water mark of one whole-repository git file-state scan of ``project_root``.

    The scan holds every tracked, untracked and ignored path as a string, so its
    cost grows with the project, not with the handler count. Read-only.
    """
    from claude_code_hooks_daemon.utils.git_file_states import scan_git_file_states

    before = current_status()
    started = time.monotonic()
    states = scan_git_file_states(project_root, timeout=COMMAND_TIMEOUT_SECONDS)
    seconds = time.monotonic() - started
    after = current_status()
    if states is None:
        raise RuntimeError(f"git could not scan {project_root}")
    return {
        "seconds": round(seconds, 2),
        "before": before,
        "after": after,
        "tracked": len(states.tracked),
        "ignored_untracked": len(states.ignored_untracked),
        "all_paths": len(states.tracked | states.visible | states.ignored_untracked),
    }


REPLAY_SESSION_ID = "replay0session"
REPLAY_WARMUP_EVENTS = 50
REPLAY_CHECKPOINTS = 10
REPLAY_EVENT_KINDS = 10
AGENT_FIRST_KIND = 7  # the cycle position where an agent's first call, and its transcript, appear
REPLAY_FILES_PER_SESSION = 40
REPLAY_REQUESTS_PER_EVENT = 2
REPLAY_AGENT_REQUESTS = 3
REPLAY_MODEL = "claude-replay-model"
REPLAY_SNAPSHOT_FRAMES = 1
# Module-level containers the plan names as growth candidates: (module, attribute).
CANDIDATE_CONTAINERS: tuple[tuple[str, str], ...] = (
    ("claude_code_hooks_daemon.daemon.validation", "_REPO_DETECTION_CACHE"),
    ("claude_code_hooks_daemon.utils.config_cache", "_CACHE"),
    ("claude_code_hooks_daemon.utils.spend_ledger", "_caches"),
    ("claude_code_hooks_daemon.utils.shell_snapshot", "_cache"),
    ("claude_code_hooks_daemon.utils.path_exclusion", "_TOKEN_CACHE"),
    ("claude_code_hooks_daemon.handlers.registry", "_DISCOVERY_CACHE"),
)


REPLAY_TURN_TEXT = "STOPPING BECAUSE: replayed turn complete."


def transcript_record(request_index: int, output_tokens: int, with_text: bool = False) -> str:
    """One assistant transcript line for API request ``request_index`` (a new request id).

    ``with_text`` adds the closing text block a real, flushed turn carries; without it
    the line is a text-less entry, which a Stop treats as an unflushed turn.
    """
    usage = {
        "input_tokens": 3,
        "cache_read_input_tokens": 20_000 + request_index,
        "cache_creation_input_tokens": 400,
        "output_tokens": output_tokens,
    }
    message: dict[str, object] = {
        "id": f"msg_{request_index}",
        "model": REPLAY_MODEL,
        "usage": usage,
    }
    if with_text:
        message["role"] = "assistant"
        message["content"] = [{"type": "text", "text": REPLAY_TURN_TEXT}]
    return json.dumps(
        {"type": "assistant", "requestId": f"req_{request_index}", "message": message}
    )


def append_requests(path: Path, first_index: int, count: int, with_text: bool = False) -> None:
    """Append ``count`` new requests to ``path``, the way a live transcript grows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for offset in range(count):
            line = transcript_record(first_index + offset, 10 + offset, with_text)
            handle.write(line + "\n")


def replay_event(index: int, root: Path, transcript: Path) -> dict[str, object]:
    """Request ``index`` of the synthetic session: a cycle of ten kinds of hook call.

    Paths and commands vary with ``index`` the way a real session's do, so a
    cache keyed by them shows its growth. Agent ids are new each cycle.
    """
    kind = index % REPLAY_EVENT_KINDS
    base: dict[str, object] = {
        "session_id": REPLAY_SESSION_ID,
        "transcript_path": str(transcript),
        "cwd": str(root),
    }
    source = str(root / "src" / f"module_{index % REPLAY_FILES_PER_SESSION}.py")
    unique = str(root / "src" / f"new_{index}.py")
    agent = f"a{index // REPLAY_EVENT_KINDS:07d}"
    tools: dict[int, tuple[str, str, dict[str, object]]] = {
        0: ("PreToolUse", "Bash", {"command": f"git status && echo {index}"}),
        1: ("PostToolUse", "Bash", {"command": f"git status && echo {index}"}),
        2: ("PreToolUse", "Read", {"file_path": source}),
        3: ("PostToolUse", "Read", {"file_path": source}),
        4: ("PreToolUse", "Edit", {"file_path": unique, "old_string": "a", "new_string": "b"}),
        5: ("PostToolUse", "Edit", {"file_path": unique, "old_string": "a", "new_string": "b"}),
        7: ("PreToolUse", "Bash", {"command": f"ls {source}"}),
    }
    if kind in tools:
        event, tool, tool_input = tools[kind]
        hook_input = {**base, "tool_name": tool, "tool_input": tool_input}
        if kind == 7:
            hook_input.update(agent_id=agent, agent_type="general-purpose")
        return {"event": event, "hook_input": hook_input}
    if kind == 8:
        agent_path = transcript.parent / REPLAY_SESSION_ID / "subagents" / f"agent-{agent}.jsonl"
        return {
            "event": "SubagentStop",
            "hook_input": {
                **base,
                "agent_id": agent,
                "agent_type": "general-purpose",
                "agent_transcript_path": str(agent_path),
            },
        }
    if kind == 9:
        return {"event": "Stop", "hook_input": {**base, "stop_hook_active": False}}
    return {
        "event": "Status",
        "hook_input": {**base, "model": {"id": REPLAY_MODEL, "display_name": "Replay"}},
    }


def candidate_sizes() -> dict[str, int]:
    """Entry counts of the plan's growth candidates, read from the live modules."""
    sizes: dict[str, int] = {}
    for module_name, attribute in CANDIDATE_CONTAINERS:
        container = getattr(importlib.import_module(module_name), attribute)
        sizes[f"{module_name.rsplit('.', 1)[1]}.{attribute}"] = len(container)
    validator = importlib.import_module("claude_code_hooks_daemon.config.validator")
    sizes["validator.ConfigValidator._handler_cache"] = len(
        validator.ConfigValidator._handler_cache
    )
    ledger = importlib.import_module("claude_code_hooks_daemon.utils.spend_ledger")
    caches = list(ledger._caches.values())
    sizes["transcript_spend.entries_resident"] = sum(cache.resident() for cache in caches)
    sizes["transcript_spend.seen_request_ids"] = sum(
        len(entry.seen_ids) for cache in caches for entry in cache._entries.values()
    )
    return sizes


def replay_checkpoint(done: int, elapsed_seconds: float) -> dict[str, object]:
    """Memory, candidate sizes and elapsed time after ``done`` replayed events."""
    return {
        "events": done,
        "elapsed_seconds": round(elapsed_seconds, 1),
        "status": current_status(),
        "candidates": candidate_sizes(),
    }


def measure_replay(
    root: Path,
    events: int,
    snapshot_dir: Path,
    trace: bool = True,
    complete_turns: bool = False,
) -> dict[str, object]:
    """Replay ``events`` synthetic hook calls through an in-process daemon controller.

    A warm-up of ``REPLAY_WARMUP_EVENTS`` runs first (lazy imports and one-off
    caches are not growth); ``before.snap`` is taken after it and ``after.snap``
    at the end. ``root`` must be a new, empty directory.

    ``trace=False`` runs without tracemalloc (which itself holds memory per live
    allocation, so it inflates RSS) and writes no snapshots. ``complete_turns``
    gives the main transcript's requests a closing text block, as a flushed turn
    has; without it each Stop sees an unflushed tail and polls for three seconds.
    """
    import gc

    refuse_existing_root(root)
    refuse_existing_root(snapshot_dir, "--snapshot-dir")
    prepare_scratch_root(Path(__file__).resolve().parents[1], root)
    cli = importlib.import_module(DAEMON_CLI_MODULE)
    config = importlib.import_module("claude_code_hooks_daemon.config.models").Config
    controller = cli._build_initialised_controller(
        config.find_and_load(root), root, defer_nonessential_startup=True
    )
    for _description, step in controller.take_deferred_startup():
        step()
    transcript = root / "untracked" / "replay" / "projects" / f"{REPLAY_SESSION_ID}.jsonl"
    request_counter = 0
    failures = 0
    seconds_by_kind: dict[str, float] = {}

    def run(first: int, count: int) -> None:
        nonlocal request_counter, failures
        for index in range(first, first + count):
            append_requests(transcript, request_counter, REPLAY_REQUESTS_PER_EVENT, complete_turns)
            if index % REPLAY_EVENT_KINDS == AGENT_FIRST_KIND:
                agent = f"a{index // REPLAY_EVENT_KINDS:07d}"
                agent_file = transcript.parent / REPLAY_SESSION_ID / "subagents"
                append_requests(
                    agent_file / f"agent-{agent}.jsonl",
                    request_counter + 1_000_000,
                    REPLAY_AGENT_REQUESTS,
                )
            request_counter += REPLAY_REQUESTS_PER_EVENT
            request = replay_event(index, root, transcript)
            started = time.monotonic()
            response = controller.process_request(request)
            label = f"{request['event']}:{index % REPLAY_EVENT_KINDS}"
            seconds_by_kind[label] = seconds_by_kind.get(label, 0.0) + time.monotonic() - started
            if "error" in response:
                failures += 1

    snapshot_dir.mkdir(parents=True, exist_ok=True)
    if trace:
        tracemalloc.start(REPLAY_SNAPSHOT_FRAMES)
    run(0, REPLAY_WARMUP_EVENTS)
    gc.collect()
    if trace:
        tracemalloc.take_snapshot().dump(str(snapshot_dir / "before.snap"))
    begin = time.monotonic()
    checkpoints = [replay_checkpoint(0, 0.0)]
    step = max(1, events // REPLAY_CHECKPOINTS)
    done = 0
    while done < events:
        batch = min(step, events - done)
        run(REPLAY_WARMUP_EVENTS + done, batch)
        done += batch
        gc.collect()
        checkpoints.append(replay_checkpoint(done, time.monotonic() - begin))
    traced_now, traced_peak = tracemalloc.get_traced_memory()
    if trace:
        tracemalloc.take_snapshot().dump(str(snapshot_dir / "after.snap"))
        tracemalloc.stop()
    return {
        "events": events,
        "error_responses": failures,
        "traced_bytes_at_end": traced_now,
        "traced_peak_bytes": traced_peak,
        "transcript_bytes": transcript.stat().st_size,
        "seconds_by_event_kind": {k: round(v, 1) for k, v in sorted(seconds_by_kind.items())},
        "checkpoints": checkpoints,
    }


def diff_snapshots(before: Path, after: Path, top: int) -> list[dict[str, object]]:
    """The ``top`` allocation sites by size growth between two saved snapshots."""
    old = tracemalloc.Snapshot.load(str(before))
    new = tracemalloc.Snapshot.load(str(after))
    rows: list[dict[str, object]] = []
    for stat in new.compare_to(old, "lineno")[:top]:
        frame = stat.traceback[0]
        rows.append(
            {
                "site": f"{frame.filename}:{frame.lineno}",
                "size_diff": stat.size_diff,
                "size": stat.size,
                "count_diff": stat.count_diff,
            }
        )
    return rows


def _print(data: object) -> None:
    print(json.dumps(data, indent=2, default=lambda row: row.__dict__))


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    daemon = sub.add_parser("daemon", help="start a separate daemon and sample it")
    daemon.add_argument("--checkout", type=Path, required=True)
    daemon.add_argument("--root", type=Path, required=True, help="throwaway project root")
    daemon.add_argument(
        "--full-clone",
        action="store_true",
        help="use a local clone of the checkout as the project (real project size)",
    )
    imports = sub.add_parser("importtime", help="python -X importtime over the start-up path")
    imports.add_argument("--top", type=int, default=TOP_N_IMPORTS)
    handlers = sub.add_parser("handlers", help="per-handler-module memory cost")
    handlers.add_argument("--top", type=int, default=TOP_N_ALLOCATIONS)
    peak = sub.add_parser("peak", help="stage memory and allocation sites at the peak")
    peak.add_argument("--root", type=Path, required=True, help="prepared throwaway project root")
    peak.add_argument("--top", type=int, default=TOP_N_ALLOCATIONS)
    peak.add_argument("--trace", action="store_true", help="run under tracemalloc (adds overhead)")
    gitscan = sub.add_parser("gitscan", help="memory of one whole-repository git file-state scan")
    gitscan.add_argument("--root", type=Path, required=True, help="a git repository (read-only)")
    replay = sub.add_parser(
        "replay", help="replay N synthetic hook events, snapshotting allocations"
    )
    replay.add_argument("--root", type=Path, required=True, help="new, empty throwaway root")
    replay.add_argument("--events", type=int, required=True)
    replay.add_argument(
        "--snapshot-dir", type=Path, required=True, help="new, empty snapshot directory"
    )
    replay.add_argument(
        "--no-trace", action="store_true", help="run without tracemalloc (no snapshots written)"
    )
    replay.add_argument(
        "--complete-turns",
        action="store_true",
        help="give the main transcript's requests a closing text block (a flushed turn)",
    )
    diff = sub.add_parser("diff", help="top allocation-site growth between two snapshots")
    diff.add_argument("--before", type=Path, required=True)
    diff.add_argument("--after", type=Path, required=True)
    diff.add_argument("--top", type=int, default=TOP_N_ALLOCATIONS)
    args = parser.parse_args(argv)
    if args.mode == "replay":
        _print(
            measure_replay(
                args.root, args.events, args.snapshot_dir, not args.no_trace, args.complete_turns
            )
        )
    elif args.mode == "diff":
        _print(diff_snapshots(args.before, args.after, args.top))
    elif args.mode == "gitscan":
        _print(measure_gitscan(args.root))
    elif args.mode == "daemon":
        _print(measure_daemon(args.checkout, args.root, args.full_clone))
    elif args.mode == "importtime":
        _print(measure_importtime(args.top))
    elif args.mode == "handlers":
        _print(measure_handlers(args.top))
    else:
        _print(measure_peak(args.root, args.top, args.trace))
    return 0


if __name__ == "__main__":
    sys.exit(main())
