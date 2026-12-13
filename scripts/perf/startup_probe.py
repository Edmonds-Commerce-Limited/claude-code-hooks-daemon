#!/usr/bin/env python3
"""Daemon start-up CPU, wall time and import breakdown for one source tree (Plan 00658 Task 1.5).

Each sample is a fresh process doing what ``cmd_start`` does before it binds the socket (the
probe of ``scripts/release/check_startup_budget.py``): import the CLI, load the config, build
and initialise the controller with non-essential steps deferred. Per sample: process CPU
(``time.process_time``) split into import, config load and controller build, wall time from
exec to the end of the build, the module count, and the 1-minute load average around it.

Two configs: the shipped ``hooks-daemon.yaml.example`` in a throwaway git project, and
``--repo-project`` (default: the checkout holding ``--src``) with its own config. One extra
run per config with ``-X importtime`` gives the import breakdown; importtime inflates what it
times, so its totals are reported apart from the CPU samples.

No daemon is started and no socket is touched. The probe asserts the package really came
from ``--src``, so a stale editable install cannot be measured by mistake.

Usage:
    python scripts/perf/startup_probe.py --json OUT.json [--src DIR] [--samples N]
        [--repo-project DIR] [--python PY]

``--python`` defaults to the interpreter running this script; no per-worktree venv is
assumed, since the tree is imported through ``PYTHONPATH``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
EXAMPLE_CONFIG: Final[Path] = Path(".claude") / "hooks-daemon.yaml.example"
DAEMON_PACKAGE: Final[str] = "claude_code_hooks_daemon"
IMPORTTIME_PREFIX: Final[str] = "import time:"
IMPORTTIME_HEADER: Final[str] = "self [us]"
PROBE_FIELDS: Final[int] = 5
PROBE_TIMEOUT_S: Final[float] = 120.0
DEFAULT_SAMPLES: Final[int] = 7
TOP_PACKAGES: Final[int] = 15
TOP_MODULES: Final[int] = 20
US_PER_MS: Final[float] = 1000.0
STDERR_TAIL: Final[int] = 2000
THROWAWAY_REMOTE: Final[str] = "https://example.invalid/throwaway.git"
SUMMARY_KEYS: Final[tuple[str, ...]] = (
    "cpu_s",
    "import_cpu_s",
    "config_cpu_s",
    "build_cpu_s",
    "wall_s",
    "modules",
)

PROBE: Final[str] = """
import importlib, os, sys, time
t0 = float(sys.argv[3])
from pathlib import Path
project = Path(sys.argv[1])
os.chdir(project)
cli = importlib.import_module("claude_code_hooks_daemon.daemon.cli")
import claude_code_hooks_daemon as pkg
if not pkg.__file__.startswith(sys.argv[2]):
    raise SystemExit(f"imported from the wrong tree: {pkg.__file__}")
t_import = time.process_time()
config = cli.Config.find_and_load(project)
t_config = time.process_time()
cli._build_initialised_controller(config, project, defer_nonessential_startup=True)
t_build = time.process_time()
print(t_import, t_config, t_build, time.time() - t0, len(sys.modules))
"""


@dataclass(frozen=True)
class ProbeSample:
    """One fresh process's start-up cost, CPU and wall in seconds."""

    import_cpu_s: float
    config_cpu_s: float
    build_cpu_s: float
    cpu_s: float
    wall_s: float
    modules: int


def parse_probe_output(stdout: str) -> ProbeSample:
    """The sample printed on the probe's last line (cumulative CPU marks, wall, modules).

    Raises:
        ValueError: If the last line does not hold the five numbers.
    """
    lines = stdout.strip().splitlines()
    fields = lines[-1].split() if lines else []
    if len(fields) != PROBE_FIELDS:
        raise ValueError(f"probe output has no result line: {stdout[-200:]!r}")
    t_import, t_config, t_build, wall = (float(x) for x in fields[:4])
    return ProbeSample(
        import_cpu_s=t_import,
        config_cpu_s=t_config - t_import,
        build_cpu_s=t_build - t_config,
        cpu_s=t_build,
        wall_s=wall,
        modules=int(fields[4]),
    )


def parse_importtime(stderr: str) -> dict[str, Any]:
    """Module count, totals and the slowest packages and modules from ``-X importtime``."""
    rows: list[tuple[int, int, str]] = []
    for line in stderr.splitlines():
        if not line.startswith(IMPORTTIME_PREFIX) or IMPORTTIME_HEADER in line:
            continue
        self_text, cum_text, module = (
            p.strip() for p in line[len(IMPORTTIME_PREFIX) :].split("|")
        )
        rows.append((int(self_text), int(cum_text), module))
    by_package: dict[str, int] = {}
    for self_us, _, name in rows:
        top = name.split(".")[0]
        by_package[top] = by_package.get(top, 0) + self_us
    ours = [row for row in rows if row[2].startswith(DAEMON_PACKAGE)]
    ranked_packages = sorted(by_package.items(), key=lambda kv: -kv[1])[:TOP_PACKAGES]
    ranked_modules = sorted(rows, key=lambda row: -row[0])[:TOP_MODULES]
    return {
        "modules_imported": len(rows),
        "daemon_modules": len(ours),
        "total_self_ms": sum(row[0] for row in rows) / US_PER_MS,
        "daemon_package_self_ms": sum(row[0] for row in ours) / US_PER_MS,
        "top_packages_self_ms": [
            {"package": name, "ms": us / US_PER_MS} for name, us in ranked_packages
        ],
        "top_modules_self_ms": [
            {"module": name, "self_ms": s / US_PER_MS, "cum_ms": c / US_PER_MS}
            for s, c, name in ranked_modules
        ],
    }


def summarise_samples(samples: list[ProbeSample]) -> dict[str, Any]:
    """Medians of every field and the CPU range.

    Raises:
        ValueError: If there are no samples.
    """
    if not samples:
        raise ValueError("no samples to summarise")
    rows = [asdict(sample) for sample in samples]
    cpu = [sample.cpu_s for sample in samples]
    return {
        "median": {key: statistics.median(row[key] for row in rows) for key in SUMMARY_KEYS},
        "min_cpu_s": min(cpu),
        "max_cpu_s": max(cpu),
    }


def make_example_project(root: Path, example: Path) -> Path:
    """A throwaway git project carrying the shipped example config."""
    project = root / "project"
    (project / ".claude").mkdir(parents=True)
    shutil.copy(example, project / ".claude" / "hooks-daemon.yaml")
    for command in (["init", "-q"], ["remote", "add", "origin", THROWAWAY_REMOTE]):
        subprocess.run(  # nosec B603 B607 - fixed argv, no shell
            ["git", "-C", str(project), *command],
            check=True,
            capture_output=True,
            timeout=PROBE_TIMEOUT_S,
        )
    return project


def run_probe(python: str, src: Path, project: Path, *, importtime: bool) -> tuple[str, str]:
    """One fresh probe process; returns its stdout and stderr.

    Raises:
        RuntimeError: If the probe exits non-zero.
    """
    env = dict(os.environ, PYTHONPATH=str(src))
    flags = ["-X", "importtime"] if importtime else []
    argv = [python, *flags, "-c", PROBE, str(project), str(src), repr(time.time())]
    done = subprocess.run(  # nosec B603 - argv list, no shell
        argv, capture_output=True, text=True, env=env, timeout=PROBE_TIMEOUT_S, check=False
    )
    if done.returncode != 0:
        raise RuntimeError(f"probe failed ({done.returncode}): {done.stderr[-STDERR_TAIL:]}")
    return done.stdout, done.stderr


def measure(python: str, src: Path, project: Path, samples: int) -> dict[str, Any]:
    """``samples`` probes after one uncounted warm-up, plus one importtime run."""
    run_probe(python, src, project, importtime=False)
    rows: list[dict[str, Any]] = []
    parsed: list[ProbeSample] = []
    for _ in range(samples):
        before = os.getloadavg()[0]
        stdout, _ = run_probe(python, src, project, importtime=False)
        sample = parse_probe_output(stdout)
        parsed.append(sample)
        rows.append({**asdict(sample), "load1_before": before, "load1_after": os.getloadavg()[0]})
    _, stderr = run_probe(python, src, project, importtime=True)
    return {
        "project": str(project),
        "samples": rows,
        **summarise_samples(parsed),
        "importtime": parse_importtime(stderr),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Daemon start-up CPU and import breakdown.")
    parser.add_argument("--json", type=Path, required=True, help="JSON file to write")
    parser.add_argument("--src", type=Path, default=REPO_ROOT / "src")
    parser.add_argument("--samples", type=int, default=DEFAULT_SAMPLES)
    parser.add_argument("--repo-project", type=Path, default=None)
    parser.add_argument("--python", default=sys.executable)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _parser().parse_args(argv)
    if args.samples <= 0:
        raise SystemExit("--samples must be positive")
    src = args.src.resolve()
    repo = (args.repo_project or src.parent).resolve()
    result: dict[str, Any] = {
        "src": str(src),
        "python": args.python,
        "nproc": os.cpu_count(),
        "loadavg_start": os.getloadavg(),
    }
    with tempfile.TemporaryDirectory(prefix="startup-probe-") as tmp:
        example = make_example_project(Path(tmp), repo / EXAMPLE_CONFIG)
        result["example_config"] = measure(args.python, src, example, args.samples)
    result["repo_config"] = measure(args.python, src, repo, args.samples)
    result["loadavg_end"] = os.getloadavg()
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for name in ("example_config", "repo_config"):
        m = result[name]["median"]
        print(
            f"{name}: cpu {m['cpu_s']:.3f}s (import {m['import_cpu_s']:.3f}, config "
            f"{m['config_cpu_s']:.3f}, build {m['build_cpu_s']:.3f}) wall {m['wall_s']:.3f}s "
            f"modules {m['modules']:.0f}"
        )
    print("load", result["loadavg_start"], "->", result["loadavg_end"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
