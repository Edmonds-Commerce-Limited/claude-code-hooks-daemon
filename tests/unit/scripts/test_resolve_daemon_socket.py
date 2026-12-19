"""QA scripts find the daemon's socket through the daemon's own resolver.

``scripts/qa/resolve_daemon_socket.py`` prints ``paths.get_socket_path`` for a
project, so a socket bound in the runtime-directory fallback (a project path
over the AF_UNIX limit) is found exactly where the daemon bound it, and no
script keeps a second guess of its own.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.paths import get_socket_path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_HELPER = _REPO_ROOT / "scripts" / "qa" / "resolve_daemon_socket.py"
#: How long one helper run may take: an interpreter start and one import.
_HELPER_SECONDS = 30.0
#: Long enough that the natural socket path is over the AF_UNIX limit.
_DEEP_SEGMENT = "p" * 120


def _resolve(project: Path, **env: str) -> Path:
    child_env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"CLAUDE_HOOKS_SOCKET_PATH", "XDG_RUNTIME_DIR"}
    }
    child_env["PYTHONPATH"] = str(_REPO_ROOT / "src")
    child_env.update(env)
    result = subprocess.run(
        [sys.executable, str(_HELPER), str(project)],
        env=child_env,
        capture_output=True,
        text=True,
        check=True,
        timeout=_HELPER_SECONDS,
    )
    return Path(result.stdout.strip())


@pytest.fixture
def runtime_dir(tmp_path: Path) -> Path:
    """A private runtime directory, as the daemon requires before it binds there."""
    path = tmp_path / "run"
    path.mkdir(mode=0o700)
    return path


def test_an_overflowing_project_resolves_to_the_runtime_directory(
    tmp_path: Path, runtime_dir: Path
) -> None:
    project = tmp_path / _DEEP_SEGMENT / "project"
    project.mkdir(parents=True)

    socket = _resolve(project, XDG_RUNTIME_DIR=str(runtime_dir))

    assert socket.parent == runtime_dir
    assert socket.name.startswith("hooks-daemon-")
    assert socket.suffix == ".sock"


def test_the_answer_is_the_daemons_own_resolver(
    tmp_path: Path, runtime_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.delenv("CLAUDE_HOOKS_SOCKET_PATH", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))

    assert _resolve(project, XDG_RUNTIME_DIR=str(runtime_dir)) == get_socket_path(project)


def test_a_named_socket_override_is_honoured(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    named = tmp_path / "named.sock"

    assert _resolve(project, CLAUDE_HOOKS_SOCKET_PATH=str(named)) == named


def test_the_smoke_test_asks_the_resolver_instead_of_guessing() -> None:
    text = (_REPO_ROOT / "scripts" / "qa" / "run_smoke_test.sh").read_text(encoding="utf-8")

    assert "resolve_daemon_socket.py" in text
    assert "daemon-*.sock" not in text
