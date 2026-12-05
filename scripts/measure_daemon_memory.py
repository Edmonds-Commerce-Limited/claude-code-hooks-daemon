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

Run it with the project venv's python and ``PYTHONPATH=<checkout>/src``. See
``CLAUDE/Plan/00648-daemon-memory-trim/BASELINE.md`` for the exact commands.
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


def refuse_existing_root(root: Path) -> None:
    """Raise unless ``root`` is absent or an empty directory."""
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError(f"--root must be a new, empty directory, not {root}")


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
    args = parser.parse_args(argv)
    if args.mode == "gitscan":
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
