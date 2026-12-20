#!/usr/bin/env python3
"""EVIDENCE ONLY (Plan 00658 Task 1.9): does glibc arena growth explain the live daemon's heap?

Not product code. It produces the numbers in ``subagent-reports/261213-task-1.9-arena.md``.
It reuses ``tracemalloc_drive.py`` (the Task 1.3 harness) for the load, the environment and
the snapshot handling, and ``scripts/perf/percall_bench.py`` for start, stop and the PID and
start-tick checks. Run it as ``python -P`` with
``PYTHONPATH=<checkout>/scripts/perf:<this directory>`` so ``scripts/perf`` wins over this
directory's older ``percall_bench.py`` copy.

What it adds to the Task 1.3 drive:
    * ``--malloc-arena-max N`` sets ``MALLOC_ARENA_MAX`` for the daemon under test only;
    * after every phase, an idle period (``--phase-idle``) sampled every ``--sample-every``
      seconds, so the SessionStart/UserPromptSubmit background sweeps can run and finish;
    * each sample records ``status``, ``smaps_rollup``, the OS thread names, and a
      ``/proc/<pid>/smaps`` summary that counts glibc thread-arena heaps (64 MiB aligned
      anonymous reservations) and their resident size;
    * traced runs copy every profiler snapshot as it appears; ``analyse`` turns them into a
      traced-total series, so the largest sampled total stands in for the peak.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

import percall_bench as pb
import tracemalloc_drive as td
from perf_common import default_hostname, host_suffix

ARENA_HEAP = 64 * 1024 * 1024
KIB = 1024


def _smaps_regions(pid: int) -> list[dict[str, Any]]:
    regions: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (
        Path(f"/proc/{pid}/smaps").read_text(encoding="ascii", errors="replace").splitlines()
    ):
        head = line.split()
        if "-" in head[0] and len(head) >= 5 and ":" in head[3]:
            lo, hi = (int(x, 16) for x in head[0].split("-"))
            current = {
                "lo": lo,
                "hi": hi,
                "perms": head[1],
                "inode": head[4],
                "path": " ".join(head[5:]),
                "rss_kib": 0,
            }
            regions.append(current)
        elif current is not None and head[0] == "Rss:":
            current["rss_kib"] = int(head[1])
    return regions


def maps_summary(pid: int) -> dict[str, Any]:
    """Anonymous mappings and glibc thread-arena heaps, from ``/proc/<pid>/smaps``."""
    regions = _smaps_regions(pid)
    anon = [r for r in regions if r["inode"] == "0" and not r["path"]]
    heaps = []
    for i, r in enumerate(anon):
        if r["lo"] % ARENA_HEAP or "rw" not in r["perms"]:
            continue
        end, rss = r["hi"], r["rss_kib"]
        nxt = anon[i + 1] if i + 1 < len(anon) else None
        if nxt is not None and nxt["lo"] == end and nxt["perms"].startswith("---"):
            end = nxt["hi"]
        if end - r["lo"] == ARENA_HEAP:
            heaps.append({"rw_kib": (r["hi"] - r["lo"]) // KIB, "rss_kib": rss})
    brk = [r for r in regions if r["path"] == "[heap]"]
    return {
        "anon_maps": len(anon),
        "anon_rss_kib": sum(r["rss_kib"] for r in anon),
        "arena_heaps": len(heaps),
        "arena_rw_kib": sum(h["rw_kib"] for h in heaps),
        "arena_rss_kib": sum(h["rss_kib"] for h in heaps),
        "arena_heap_detail": sorted(heaps, key=lambda h: -h["rss_kib"]),
        "brk_heap_rss_kib": sum(r["rss_kib"] for r in brk),
    }


def thread_names(pid: int) -> list[str]:
    names = []
    for task in sorted(Path(f"/proc/{pid}/task").iterdir()):
        try:
            names.append((task / "comm").read_text(encoding="ascii").strip())
        except OSError as exc:
            names.append(f"<gone: {exc.errno}>")
    return names


def sample(pid: int) -> dict[str, Any]:
    return td._proc(pid) | {
        "t": time.time(),
        "maps": maps_summary(pid),
        "threads": thread_names(pid),
    }


class LaneLoad(td.Load):
    """One lane of a concurrent load: the Task 1.3 load with its own sessions and transcripts."""

    def __init__(self, project: Path, out: Path, events_dir: Path, lane: int) -> None:
        lane_out = out / f"lane-{lane}"
        lane_out.mkdir(parents=True, exist_ok=True)
        super().__init__(project, lane_out, events_dir)
        self.lane = lane

    def _base(self, s: int, event: str) -> dict[str, Any]:
        return super()._base(s, event) | {"session_id": td._session(s + 100 * (self.lane + 1))}


def _run_lanes(lanes: list[td.Load], calls: int, hard_stop: float) -> int:
    """Each lane makes ``calls // len(lanes)`` calls on its own thread; returns calls made."""
    per = calls // len(lanes)
    before = sum(lane.n for lane in lanes)

    def work(lane: td.Load) -> None:
        for _ in range(per):
            if time.time() >= hard_stop:
                return
            lane.call()

    threads = [threading.Thread(target=work, args=(lane,)) for lane in lanes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sum(lane.n for lane in lanes) - before


class SnapCopier:
    """Copies each new profiler snapshot before the profiler's own pruning removes it."""

    def __init__(self, snap_dir: Path, dest: Path) -> None:
        self.snap_dir, self.dest, self.seen = snap_dir, dest, set()
        dest.mkdir(parents=True, exist_ok=True)

    def poll(self) -> None:
        if not self.snap_dir.is_dir():
            return
        for snap in sorted(self.snap_dir.glob("*.snap")):
            if snap.name in self.seen or time.time() - snap.stat().st_mtime < 2:
                continue
            shutil.copy2(snap, self.dest / snap.name)
            self.seen.add(snap.name)


def _idle(
    args: argparse.Namespace,
    daemon: pb.StartedDaemon,
    seconds: float,
    copier: SnapCopier | None,
    label: str,
) -> list[dict[str, Any]]:
    out = []
    end = min(time.time() + seconds, args.hard_stop)
    while True:
        if not pb.is_same_process(daemon):
            raise RuntimeError("daemon under test is gone")
        if copier is not None:
            copier.poll()
        s = sample(daemon.pid)
        s["label"] = label
        out.append(s)
        print(
            json.dumps(
                {
                    "label": label,
                    "rss": s["status"]["VmRSS"],
                    "anon": s["status"]["RssAnon"],
                    "threads": len(s["threads"]),
                    "arenas": s["maps"]["arena_heaps"],
                    "arena_rss": s["maps"]["arena_rss_kib"],
                }
            ),
            flush=True,
        )
        if time.time() + args.sample_every > end:
            break
        time.sleep(args.sample_every)
    return out


def drive(args: argparse.Namespace) -> int:
    project, out = args.project.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    args.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    events_dir = args.runtime_dir / f"events{host_suffix(default_hostname())}"
    td._configure_env(args, project, events_dir)
    os.environ.pop("MALLOC_ARENA_MAX", None)
    if args.malloc_arena_max:
        os.environ["MALLOC_ARENA_MAX"] = str(args.malloc_arena_max)
    pb.refuse_existing_daemon(project, pb.daemon_sockets(project, os.environ, default_hostname()))
    snap_dir = project / "untracked" / "tracemalloc"
    if snap_dir.is_dir():
        shutil.rmtree(snap_dir)
    copier = None if args.no_trace else SnapCopier(snap_dir, out / "series")
    if args.concurrency > 1:
        lanes: list[td.Load] = [
            LaneLoad(project, out, events_dir, k) for k in range(args.concurrency)
        ]
    else:
        lanes = [td.Load(project, out, events_dir)]
    res: dict[str, Any] = {
        "argv": sys.argv,
        "trace": not args.no_trace,
        "malloc_arena_max": args.malloc_arena_max,
        "concurrency": len(lanes),
        "phases": [],
    }
    signal.signal(signal.SIGTERM, td._terminate)
    daemon, res["start_wall_s"] = pb.start_daemon(args.python, project)
    res["pid"], res["start_ticks"] = daemon.pid, daemon.start_ticks
    env = Path(f"/proc/{daemon.pid}/environ").read_bytes().split(b"\0")
    res["daemon_malloc_env"] = [e.decode() for e in env if e.startswith(b"MALLOC_")]
    try:
        pb.wait_for_socket(str(events_dir / "pre-tool-use.sock"))
        res["samples"] = _idle(args, daemon, args.idle_wait, copier, "fresh")
        plan = [(x.split(":")[0], int(x.split(":")[1])) for x in args.phases.split(",")]
        for label, calls in plan:
            t0 = time.time()
            done = _run_lanes(lanes, calls, args.hard_stop)
            res["phases"].append(
                {
                    "label": label,
                    "calls": done,
                    "total_calls": sum(x.n for x in lanes),
                    "drive_s": time.time() - t0,
                    "after_drive": sample(daemon.pid),
                }
            )
            res["samples"] += _idle(args, daemon, args.phase_idle, copier, label)
            res["verdicts"] = [x.verdicts for x in lanes]
            res["wall_s_by_kind"] = [x.wall_s for x in lanes]
            res["deny_control"] = {
                "ok": sum(x.deny_ok for x in lanes),
                "total": sum(x.deny_total for x in lanes),
            }
            (out / "drive.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    finally:
        if copier is not None:
            copier.poll()
        res["stop"] = pb.stop_daemon(args.python, project, daemon)
        (out / "drive.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print("STOP:", res["stop"], flush=True)
    return 0 if res["stop"]["gone"] else 1


def analyse(args: argparse.Namespace) -> int:
    out = args.out.resolve()
    series = []
    for snap in sorted((out / "series").glob("*.snap")):
        loaded = td._load(snap)
        stats = loaded.statistics("filename")
        series.append(
            {
                "snap": snap.name,
                "mtime": snap.stat().st_mtime,
                "traced_bytes": sum(s.size for s in stats),
            }
        )
    report = {
        "series": series,
        "max_traced_bytes": max((s["traced_bytes"] for s in series), default=None),
    }
    (out / "series.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "n": len(series),
                "max": report["max_traced_bytes"],
                "first": series[0] if series else None,
                "last": series[-1] if series else None,
            }
        )
    )
    return 0


def summary(args: argparse.Namespace) -> int:
    """One line per label: the first and last sample, and the largest seen."""
    res = json.loads((args.out.resolve() / "drive.json").read_text(encoding="utf-8"))
    by_label: dict[str, list[dict[str, Any]]] = {}
    for s in res.get("samples", []):
        by_label.setdefault(s["label"], []).append(s)
    for label, samples in by_label.items():
        for tag, s in (("first", samples[0]), ("last", samples[-1])):
            st, m = s["status"], s["maps"]
            print(
                json.dumps(
                    {
                        "label": label,
                        "at": tag,
                        "rss": st["VmRSS"],
                        "anon": st["RssAnon"],
                        "hwm": st["VmHWM"],
                        "threads": st["Threads"],
                        "anon_maps": m["anon_maps"],
                        "arenas": m["arena_heaps"],
                        "arena_rss": m["arena_rss_kib"],
                        "brk": m["brk_heap_rss_kib"],
                    }
                )
            )
        print(
            json.dumps(
                {
                    "label": label,
                    "max_threads": max(s["status"]["Threads"] for s in samples),
                    "max_rss": max(s["status"]["VmRSS"] for s in samples),
                }
            )
        )
    for p in res.get("phases", []):
        st = p["after_drive"]["status"] if "after_drive" in p else {}
        print(
            json.dumps(
                {
                    "phase": p["label"],
                    "calls": p["calls"],
                    "drive_s": round(p["drive_s"], 1),
                    "after_drive_rss": st.get("VmRSS"),
                    "threads": st.get("Threads"),
                }
            )
        )
    print(
        json.dumps(
            {
                "deny_control": res.get("deny_control"),
                "stop": res.get("stop"),
                "malloc_env": res.get("daemon_malloc_env"),
            }
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Plan 00658 Task 1.9 arena evidence")
    sub = parser.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("drive")
    d.add_argument("project", type=Path)
    d.add_argument("out", type=Path)
    d.add_argument("--runtime-dir", type=Path, required=True)
    d.add_argument("--python", default=sys.executable)
    d.add_argument("--phases", default="warm:300,mid:300,end:300", help="label:calls,...")
    d.add_argument("--frames", type=int, default=0)
    d.add_argument("--interval", type=float, default=30.0)
    d.add_argument("--no-trace", action="store_true")
    d.add_argument("--malloc-arena-max", type=int, default=0)
    d.add_argument("--concurrency", type=int, default=1, help="client threads per phase")
    d.add_argument("--idle-wait", type=float, default=60.0, help="s idle after the socket")
    d.add_argument("--phase-idle", type=float, default=600.0, help="s idle after each phase")
    d.add_argument("--sample-every", type=float, default=20.0)
    d.add_argument("--hard-stop", type=float, required=True, help="epoch s; end the run after")
    a = sub.add_parser("analyse")
    a.add_argument("out", type=Path)
    s = sub.add_parser("summary")
    s.add_argument("out", type=Path)
    args = parser.parse_args()
    return {"drive": drive, "analyse": analyse, "summary": summary}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
