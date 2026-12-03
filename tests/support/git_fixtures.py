"""Shared ``git`` invocation helper for tests that build a scratch repository.

RV4-n4: three test files (``test_git_facts.py``, ``test_goal_injection.py``,
``test_recovery_cron_advisor.py``) each carried their OWN copy of this exact
function. One helper -- reused, not re-derived.
"""

import subprocess
import time
from pathlib import Path
from typing import Final

from tests.load_scaling import scaled_seconds

#: Idle-host budget for a git command that only BUILDS a test fixture. The
#: production git-context timeout (5 s) bounds the daemon's own hook-path git
#: calls and must not be borrowed by setup, which is not what is under test
#: (ledger 00466 N95). Assertions about the product's timing keep the product constant.
GIT_SETUP_BASE_SECONDS: Final[float] = 30.0


def git_setup_timeout(
    *,
    load_averages: tuple[float, float, float] | None = None,
    cpu_count: int | None = None,
) -> float:
    """Load-scaled time budget for a fixture's setup ``git`` subprocess."""
    return scaled_seconds(GIT_SETUP_BASE_SECONDS, load_averages=load_averages, cpu_count=cpu_count)


def run_git(root: Path, *args: str) -> None:
    """Run a real ``git`` command against ``root``; raises on a non-zero exit."""
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        timeout=git_setup_timeout(),
    )


def commit_content(root: Path, message: str) -> None:
    """Commit a new file whose bytes are unique to this commit, so it carries real content.

    An empty commit is lossless to delete (Plan 00622), so a fixture standing for
    work the default lacks must change a file.
    """
    count = sum(1 for _ in root.glob("content-*.txt"))
    path = root / f"content-{count}.txt"
    path.write_text(f"{message}\n", encoding="utf-8")
    run_git(root, "add", path.name)
    run_git(root, "commit", "-m", message)


def age_branch_reflog(repo: Path, name: str, *, hours: int = 48) -> None:
    """Rewrite every timestamp of a local branch's reflog to ``hours`` ago.

    A branch made at the default tip is "just created" open work until its reflog is
    older than ``branches.unstarted_grace_hours``; a fixture standing for a merged,
    abandoned branch ages it with this.
    """
    common = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()
    path = Path(common) / "logs" / "refs" / "heads" / name
    then = int(time.time()) - hours * 3600
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        head, _, rest = line.partition("\t")
        fields = head.split(" ")
        fields[-2] = str(then)
        lines.append(f"{' '.join(fields)}\t{rest}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
