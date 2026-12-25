"""The skill scripts, run in a linked worktree, name the checkout that has the daemon (GitHub #953).

The worktree has the tracked config and not the ignored daemon, so the scripts said the daemon
was broken and advised a reinstall while the install was fine.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout

_ROOT = Path(__file__).resolve().parents[2]
_SKILL = _ROOT / "src" / "claude_code_hooks_daemon" / "skills" / "hooks-daemon" / "scripts"
_NAMES = ["health-check.sh", "daemon-cli.sh", "init-handlers.sh"]


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@test.invalid", *args],
        check=True,
        capture_output=True,
        timeout=Timeout.REQUEST_LONG,
    )


@pytest.fixture
def main(tmp_path: Path) -> Path:
    """A client checkout with a tracked config and an ignored daemon."""
    root = tmp_path / "main"
    (root / ".claude").mkdir(parents=True)
    (root / ".claude" / "hooks-daemon.yaml").write_text("daemon: {}\n", encoding="utf-8")
    (root / ".gitignore").write_text(".claude/hooks-daemon/\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "seed")
    _git(root, "worktree", "add", "-q", str(tmp_path / "linked"), "-b", "side")
    return root


def _install(root: Path) -> None:
    library = root / ".claude" / "hooks-daemon" / "scripts" / "lib" / "resolve_venv.sh"
    library.parent.mkdir(parents=True)
    library.write_text("#!/bin/bash\n", encoding="utf-8")


def _run(where: Path, name: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_SKILL / name), "--already-bootstrapped", "status"],
        cwd=where,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(where)},
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_LONG,
        check=False,
    )


@pytest.mark.parametrize("name", _NAMES)
def test_the_checkout_that_has_the_daemon_is_named(main: Path, name: str) -> None:
    _install(main)
    result = _run(main.parent / "linked", name)
    assert result.returncode == 5
    assert "linked git worktree" in result.stderr
    assert f"run it from {main.resolve()}" in result.stderr
    assert "Reinstall" not in result.stderr


@pytest.mark.parametrize("name", _NAMES)
def test_without_a_daemon_anywhere_a_reinstall_is_advised(main: Path, name: str) -> None:
    result = _run(main.parent / "linked", name)
    assert result.returncode == 5
    assert "Reinstall" in result.stderr


@pytest.mark.parametrize("name", _NAMES)
def test_a_broken_main_checkout_is_reported_as_before(main: Path, name: str) -> None:
    result = _run(main, name)
    assert result.returncode == 5
    assert "Reinstall" in result.stderr
