#!/usr/bin/env python3
"""Plan 00658 Task 1.5: daemon start-up CPU, wall time and import breakdown for one source tree.

Usage:
  startup_probe.py <src_dir> <out_json> [--samples N] [--repo-project DIR] [--python PY]

<src_dir> is the tree to measure (e.g. a `git archive` of main, its `src/`); it is put first on
PYTHONPATH and the probe asserts the package really came from there. Each sample is a fresh
process doing what `cmd_start` does before it binds the socket (the same probe as
scripts/release/check_startup_budget.py): import the CLI, load the config, build and initialise
the controller with non-essential steps deferred. Per sample: process CPU (`time.process_time`),
wall time from exec to the end of the controller build, and the 1-minute load average before and
after. Two configs: the shipped `hooks-daemon.yaml.example` in a throwaway git project, and
<repo-project> (default: the tree that holds <src_dir>) with its own `.claude/hooks-daemon.yaml`.

One extra run per config with `-X importtime` gives the import breakdown: module count, total
import time, the slowest modules by self time and the time per top-level package. Importtime
inflates the run it measures, so its totals are reported apart from the CPU samples.

No daemon is started and no socket is touched.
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
from pathlib import Path
from typing import Any

PROBE = """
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


def loadavg1() -> float:
    return os.getloadavg()[0]


def make_example_project(root: Path, example: Path) -> Path:
    project = root / "project"
    (project / ".claude").mkdir(parents=True)
    shutil.copy(example, project / ".claude" / "hooks-daemon.yaml")
    for command in (
        ["init", "-q"],
        ["remote", "add", "origin", "https://example.invalid/throwaway.git"],
    ):
        subprocess.run(["git", "-C", str(project), *command], check=True, capture_output=True)
    return project


def run_probe(python: str, src: Path, project: Path, importtime: bool) -> tuple[list[float], str]:
    env = dict(os.environ, PYTHONPATH=str(src))
    argv = [
        python,
        *(["-X", "importtime"] if importtime else []),
        "-c",
        PROBE,
        str(project),
        str(src),
        repr(time.time()),
    ]
    done = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=120, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"probe failed ({done.returncode}): {done.stderr[-2000:]}")
    return [float(x) for x in done.stdout.split()[-5:]], done.stderr


def parse_importtime(stderr: str) -> dict[str, Any]:
    rows: list[tuple[int, int, str]] = []
    for line in stderr.splitlines():
        if not line.startswith("import time:") or "self [us]" in line:
            continue
        self_us, cum_us, name = (part.strip() for part in line[len("import time:") :].split("|"))
        rows.append((int(self_us), int(cum_us), name))
    by_pkg: dict[str, int] = {}
    for self_us, _, name in rows:
        top = name.strip().split(".")[0]
        by_pkg[top] = by_pkg.get(top, 0) + self_us
    total = sum(r[0] for r in rows)
    ours = sum(r[0] for r in rows if r[2].strip().startswith("claude_code_hooks_daemon"))
    return {
        "modules_imported": len(rows),
        "daemon_modules": sum(
            1 for r in rows if r[2].strip().startswith("claude_code_hooks_daemon")
        ),
        "total_self_ms": total / 1000,
        "daemon_package_self_ms": ours / 1000,
        "top_packages_self_ms": [
            {"package": k, "ms": v / 1000}
            for k, v in sorted(by_pkg.items(), key=lambda kv: -kv[1])[:15]
        ],
        "top_modules_self_ms": [
            {"module": n.strip(), "self_ms": s / 1000, "cum_ms": c / 1000}
            for s, c, n in sorted(rows, key=lambda r: -r[0])[:20]
        ],
    }


def measure(python: str, src: Path, project: Path, samples: int) -> dict[str, Any]:
    run_probe(python, src, project, importtime=False)  # warm the page cache; not counted
    out: list[dict[str, float]] = []
    for _ in range(samples):
        before = loadavg1()
        (imp, cfg, build, wall, mods), _ = run_probe(python, src, project, importtime=False)
        out.append(
            {
                "cpu_s": build,
                "import_cpu_s": imp,
                "config_cpu_s": cfg - imp,
                "build_cpu_s": build - cfg,
                "wall_s": wall,
                "modules": mods,
                "load1_before": before,
                "load1_after": loadavg1(),
            }
        )
    _, stderr = run_probe(python, src, project, importtime=True)

    def med(key: str) -> float:
        return statistics.median(s[key] for s in out)

    return {
        "project": str(project),
        "samples": out,
        "median": {
            k: med(k)
            for k in ("cpu_s", "import_cpu_s", "config_cpu_s", "build_cpu_s", "wall_s", "modules")
        },
        "min_cpu_s": min(s["cpu_s"] for s in out),
        "max_cpu_s": max(s["cpu_s"] for s in out),
        "importtime": parse_importtime(stderr),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src_dir", type=Path)
    ap.add_argument("out_json", type=Path)
    ap.add_argument("--samples", type=int, default=7)
    ap.add_argument("--repo-project", type=Path, default=None)
    ap.add_argument("--python", default=sys.executable)
    args = ap.parse_args()
    src = args.src_dir.resolve()
    repo = (args.repo_project or src.parent).resolve()
    result: dict[str, Any] = {
        "src": str(src),
        "python": args.python,
        "nproc": os.cpu_count(),
        "loadavg_start": os.getloadavg(),
    }
    with tempfile.TemporaryDirectory(prefix="startup-probe-") as tmp:
        example = make_example_project(Path(tmp), repo / ".claude" / "hooks-daemon.yaml.example")
        result["example_config"] = measure(args.python, src, example, args.samples)
    result["repo_config"] = measure(args.python, src, repo, args.samples)
    result["loadavg_end"] = os.getloadavg()
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
    for name in ("example_config", "repo_config"):
        m = result[name]["median"]
        print(
            f"{name}: cpu {m['cpu_s']:.3f}s (import {m['import_cpu_s']:.3f}, config {m['config_cpu_s']:.3f}, build {m['build_cpu_s']:.3f}) wall {m['wall_s']:.3f}s modules {m['modules']:.0f}"
        )
    print("load", result["loadavg_start"], "->", result["loadavg_end"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
