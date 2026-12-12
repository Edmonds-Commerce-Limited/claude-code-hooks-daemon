"""Benchmark the secret guard judging recursive searches (cold then warm)."""
import os, sys, time, statistics, tempfile, shutil
from pathlib import Path
from unittest.mock import patch

from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as gm
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

sys.path.insert(0, os.getcwd())
from tests.indexed_project import index_project

def pct(v, p):
    v = sorted(v); return v[min(len(v) - 1, int(len(v) * p))]

def run(root: Path, label: str, n: int) -> None:
    os.chdir(root)
    protected_file_index.reset_index_cache(); link_index.reset_link_indexes()
    with patch.object(gm, "resolve_project_root", return_value=str(root)), \
         patch.object(sfm, "resolve_project_root", return_value=str(root)), \
         patch.object(path_exclusion, "resolve_project_root", return_value=str(root)):
        h = SecretFileGuardHandler()
        index_project(root, h._patterns())
        link_index.prewarm(str(root)); t=time.perf_counter(); link_index.wait_for_link_index(120)
        build = time.perf_counter() - t
        for cmd in ("find .", "grep -r x .", "find . -type f -exec cat {} +", "find -L . -type f -exec cat {} +", "grep -R x ."):
            inp = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(root)}
            ts = []
            for _ in range(n):
                t = time.perf_counter(); h.matches(inp); ts.append((time.perf_counter() - t) * 1000)
            print(f"{label} dirs={link_index._indexes[str(root)].directory_count_for_tests()} build={build*1000:.0f}ms {cmd!r}: first={ts[0]:.1f} warm p50={statistics.median(ts[1:]):.1f} p95={pct(ts[1:],0.95):.1f}")

if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), sys.argv[2], int(sys.argv[3]))
