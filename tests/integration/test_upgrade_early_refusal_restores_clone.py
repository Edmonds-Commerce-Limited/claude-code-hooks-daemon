"""An early Layer 2 refusal puts the daemon clone back on the installed version.

Layer 1 (``scripts/upgrade.sh``) hard-resets the daemon clone onto the target
and only then runs Layer 2 (``scripts/upgrade_version.sh``). Layer 2's EXIT trap
rolled back only once ``UPGRADE_STARTED=true``, so a refusal in Steps 1-2 (the
project-structure check, the daemon-dir check, anything before the gate) left
the clone on the target with the venv of the installed version (issue #483).

These tests run the real Layer 2 against a fixture daemon clone that sits on
the target, with a project that has no git repository at all, so Step 1's
``validate_project_structure`` refuses. Both ways Layer 2 learns the installed
version are covered: the project's ``HOOKS-DAEMON.md`` on a direct call, and
the previous ref in Layer 1's handoff file. A linked-worktree project, which
Step 1 used to refuse, now gets past it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Final

from tests.load_scaling import scaled_seconds

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_LAYER2: Final[Path] = _REPO_ROOT / "scripts" / "upgrade_version.sh"
_GIT: Final[str] = shutil.which("git") or "/usr/bin/git"
_BASH: Final[str] = shutil.which("bash") or "/bin/bash"
_GIT_TIMEOUT_SECONDS: Final[int] = 60
#: Layer 2 stops in Step 1 or at the pre-deploy gate here; nothing builds a venv.
_LAYER2_TIMEOUT_SECONDS: Final[int] = 300
_INSTALLED: Final[str] = "v1.0.0"
_TARGET: Final[str] = "v1.1.0"
_REFUSAL: Final[str] = "No .git "
_STEP_2: Final[str] = "Step 2: Pre-upgrade checks"
_GIT_ENV: Final[dict[str, str]] = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, "-c", "user.name=t", "-c", "user.email=t@x.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=_GIT_ENV,
        timeout=scaled_seconds(_GIT_TIMEOUT_SECONDS),
    ).stdout.strip()


def _project(root: Path, *, git: str) -> Path:
    """``git``: ``none`` (no repository, Step 1 refuses) or ``worktree``."""
    project = root / "project"
    if git == "worktree":
        main = root / "project-main"
        main.mkdir()
        _git(main, "init", "-q", "-b", "main")
        _git(main, "commit", "-q", "--allow-empty", "-m", "seed")
        _git(main, "worktree", "add", "-q", "--detach", str(project))
        assert (project / ".git").is_file(), "fixture did not produce a .git FILE"
    (project / ".claude").mkdir(parents=True)
    return project


def _daemon_clone_on_target(root: Path, project: Path) -> Path:
    """A daemon clone with both tags, sitting on the target as Layer 1 leaves it."""
    source = root / "daemon-origin"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    _git(source, "commit", "-q", "--allow-empty", "-m", "installed")
    _git(source, "tag", _INSTALLED)
    _git(source, "commit", "-q", "--allow-empty", "-m", "target")
    _git(source, "tag", _TARGET)
    daemon = project / ".claude" / "hooks-daemon"
    _git(root, "clone", "-q", str(source), str(daemon))
    _git(daemon, "checkout", "-q", _TARGET)
    return daemon


def _env(root: Path) -> dict[str, str]:
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("HOOKS_DAEMON_", "UPGRADE_", "PYTHON"))
        and name not in {"CI", "BASH_ENV", "ENV"}
    }
    env["NO_COLOR"] = "1"
    env["HOME"] = str(root)
    return env


def _run(argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        env=env,
        timeout=scaled_seconds(_LAYER2_TIMEOUT_SECONDS),
    )


def _direct(project: Path, daemon: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _run([_BASH, str(_LAYER2), str(project), str(daemon), _TARGET], project, env)


def _as_layer1(
    root: Path, project: Path, daemon: Path, previous_ref: str, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Launch Layer 2 as a child of a shell that wrote a genuine handoff file.

    The trailing ``exit`` keeps bash from exec-ing Layer 2 in place, which would
    make its parent this test rather than the handoff's writer.
    """
    handoff_dir = root / "handoff"
    handoff_dir.mkdir(mode=0o700)
    launcher = (
        f"printf '%s %s\\n' \"$$\" '{previous_ref}' > '{handoff_dir}/handoff'\n"
        f"HOOKS_DAEMON_UPGRADE_HANDOFF='{handoff_dir}/handoff' "
        f"'{_BASH}' '{_LAYER2}' '{project}' '{daemon}' '{_TARGET}'\n"
        'rc=$?\nexit "$rc"\n'
    )
    return _run([_BASH, "-c", launcher], project, env)


def _head(daemon: Path) -> str:
    return _git(daemon, "rev-parse", "HEAD")


def _commit(daemon: Path, ref: str) -> str:
    return _git(daemon, "rev-parse", f"{ref}^{{commit}}")


def test_a_step_1_refusal_on_a_direct_call_restores_the_installed_release(tmp_path: Path) -> None:
    project = _project(tmp_path, git="none")
    daemon = _daemon_clone_on_target(tmp_path, project)
    (project / ".claude" / "HOOKS-DAEMON.md").write_text(
        f"> Generated on 2026-09-24 ({_INSTALLED}) by `generate-docs`\n", encoding="utf-8"
    )
    result = _direct(project, daemon, _env(tmp_path))
    assert result.returncode == 1, result.stdout
    assert _REFUSAL in result.stdout, result.stdout
    assert _head(daemon) == _commit(daemon, _INSTALLED), (
        "the refusal left the daemon clone on the target:\n" + result.stdout
    )


def test_a_step_1_refusal_under_layer1_restores_the_handed_over_ref(tmp_path: Path) -> None:
    project = _project(tmp_path, git="none")
    daemon = _daemon_clone_on_target(tmp_path, project)
    previous = _commit(daemon, _INSTALLED)
    result = _as_layer1(tmp_path, project, daemon, previous, _env(tmp_path))
    assert result.returncode == 1, result.stdout
    assert _REFUSAL in result.stdout, result.stdout
    assert "Ignoring the upgrade handoff" not in result.stdout, result.stdout
    assert _head(daemon) == previous, (
        "the refusal left the daemon clone on the target:\n" + result.stdout
    )


def test_an_unknown_installed_version_leaves_the_clone_and_says_so(tmp_path: Path) -> None:
    """No venv stamp, no HOOKS-DAEMON.md, no handoff: nothing to restore to."""
    project = _project(tmp_path, git="none")
    daemon = _daemon_clone_on_target(tmp_path, project)
    result = _direct(project, daemon, _env(tmp_path))
    assert result.returncode == 1, result.stdout
    assert "cannot be told" in result.stdout, result.stdout
    assert _head(daemon) == _commit(daemon, _TARGET), result.stdout


def test_a_second_pass_never_restores(tmp_path: Path) -> None:
    """A second pass follows a completed deploy: the target is what is installed."""
    project = _project(tmp_path, git="none")
    daemon = _daemon_clone_on_target(tmp_path, project)
    (project / ".claude" / "HOOKS-DAEMON.md").write_text(
        f"> Generated on 2026-09-24 ({_INSTALLED}) by `generate-docs`\n", encoding="utf-8"
    )
    env = {**_env(tmp_path), "HOOKS_DAEMON_UPGRADE_SECOND_PASS": "1"}
    result = _direct(project, daemon, env)
    assert result.returncode == 1, result.stdout
    assert _head(daemon) == _commit(daemon, _TARGET), result.stdout


def _tagged_project_repo(root: Path) -> Path:
    """A project that is itself a repository with both tags, on the target, edited."""
    project = root / "project"
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    (project / "tracked.txt").write_text("installed\n", encoding="utf-8")
    _git(project, "add", "tracked.txt")
    _git(project, "commit", "-q", "-m", "installed")
    _git(project, "tag", _INSTALLED)
    (project / "tracked.txt").write_text("target\n", encoding="utf-8")
    _git(project, "commit", "-q", "-am", "target")
    _git(project, "tag", _TARGET)
    (project / ".claude" / "hooks-daemon").mkdir(parents=True)
    (project / ".claude" / "HOOKS-DAEMON.md").write_text(
        f"> Generated on 2026-09-24 ({_INSTALLED}) by `generate-docs`\n", encoding="utf-8"
    )
    (project / "tracked.txt").write_text("uncommitted edit\n", encoding="utf-8")
    return project


def _assert_project_untouched(project: Path, result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 1, result.stdout
    assert _head(project) == _commit(project, _TARGET), (
        "Layer 2 reset the project's own repository:\n" + result.stdout
    )
    assert (project / "tracked.txt").read_text(encoding="utf-8") == "uncommitted edit\n"


def test_a_self_install_refusal_never_resets_the_developers_repository(tmp_path: Path) -> None:
    """The daemon's dev-repo layout: `.claude/hooks-daemon` is a plain directory."""
    project = _tagged_project_repo(tmp_path)
    (project / "src" / "claude_code_hooks_daemon").mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    result = _direct(project, project / ".claude" / "hooks-daemon", _env(tmp_path))
    assert "SELF-INSTALL MODE DETECTED" in result.stdout, result.stdout
    _assert_project_untouched(project, result)


def test_a_daemon_dir_inside_the_project_repository_is_never_reset(tmp_path: Path) -> None:
    project = _tagged_project_repo(tmp_path)
    result = _direct(project, project / ".claude" / "hooks-daemon", _env(tmp_path))
    assert "not the root of its own git repository" in result.stdout, result.stdout
    _assert_project_untouched(project, result)


def test_a_linked_worktree_project_gets_past_step_1(tmp_path: Path) -> None:
    project = _project(tmp_path, git="worktree")
    daemon = _daemon_clone_on_target(tmp_path, project)
    result = _direct(project, daemon, _env(tmp_path))
    assert _REFUSAL not in result.stdout, result.stdout
    assert _STEP_2 in result.stdout, result.stdout
