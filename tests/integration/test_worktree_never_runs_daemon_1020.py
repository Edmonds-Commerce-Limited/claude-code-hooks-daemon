"""GitHub #1020 - a linked worktree of the daemon's own repository never builds or starts a daemon.

A raw clone of the daemon's repository roots its daemon at itself (Plan 00488): with no
gitignored env file, ``_is_raw_self_install_clone`` holds and the hook path builds a venv
(``_venv_self_heal``) and starts a daemon there. A linked worktree of that repository
matches the same markers, so before this fix every worktree that ran a hook built a venv
and left a daemon's runtime files behind (#1006). The owner's rule: a git worktree never
has the daemon installed or running, and a clone placed inside one is refused too.

The venv driver here is a stub that records each call, so "built nothing" is observed,
not inferred. The main checkout, and a clone inside it (the release gate's scratch clone),
still reach the driver.
"""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from tests.integration.test_init_sh_needs_provision import _fresh_clone
from tests.integration.test_linked_worktree_refusal import (
    BASH,
    GIT,
    REFUSED,
    REPO_ROOT,
    WORKTREE_HEADLINE,
    _add_worktree,
    _commit_all,
    _git,
    _hook,
    _run,
)

DRIVER_LOG: Final[str] = "driver-calls.log"


def _self_install_clone(tmp_path: Path) -> Path:
    """A raw self-install clone of the daemon's repository, committed, with a stub driver."""
    project = _fresh_clone(tmp_path)
    package = project / "src" / "claude_code_hooks_daemon"
    package.mkdir(parents=True)
    (package / "version.py").write_text('__version__ = "3.80.13"\n')
    scripts = project / "scripts"
    (scripts / "install").mkdir(parents=True)
    (scripts / "install" / "mode_guard.sh").write_text(
        (REPO_ROOT / "scripts" / "install" / "mode_guard.sh").read_text()
    )
    (scripts / "lib").mkdir()
    (scripts / "lib" / "resolve_venv.sh").write_text(
        (REPO_ROOT / "scripts" / "lib" / "resolve_venv.sh").read_text()
    )
    (scripts / "bootstrap-self-install.sh").write_text("#!/bin/bash\n")
    log = tmp_path / DRIVER_LOG
    (scripts / "venv_bootstrap.sh").write_text(
        f'#!/bin/bash\nprintf "%s %s\\n" "$1" "$2" >> "{log}"\nprintf "state=started\\n"\n'
    )
    (project / "bin").mkdir()
    wrapper = project / "bin" / "hooks-daemon"
    wrapper.write_text((REPO_ROOT / "bin" / "hooks-daemon").read_text())
    wrapper.chmod(0o755)
    (project / "install.py").write_text("")
    (project / "pyproject.toml").write_text('[project]\nname = "claude-code-hooks-daemon"\n')
    _commit_all(project)
    return project


def _driver_calls(tmp_path: Path) -> str:
    log = tmp_path / DRIVER_LOG
    return log.read_text() if log.exists() else ""


@pytest.fixture
def main(tmp_path: Path) -> Path:
    """The main checkout of a raw self-install clone."""
    return _self_install_clone(tmp_path)


def test_the_main_checkout_reaches_the_venv_driver(main: Path, tmp_path: Path) -> None:
    """Control: the stub is reachable, so its silence below means something."""
    result = _hook(main, "session-start")
    assert result.returncode == 0, result.stderr
    assert str(main) in _driver_calls(tmp_path)


def test_the_main_checkout_spawns_no_git_for_the_worktree_check(main: Path, tmp_path: Path) -> None:
    """The dogfood main checkout is a raw self-install clone: its hot path stays spawn-free."""
    bin_dir = main.parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    calls = tmp_path / "git-calls.log"
    shim = bin_dir / "git"
    shim.write_text(f'#!/bin/bash\nprintf "%s\\n" "$*" >> "{calls}"\nexec {GIT} "$@"\n')
    shim.chmod(0o755)
    _hook(main, "session-start")
    logged = calls.read_text() if calls.exists() else ""
    assert "--git-common-dir" not in logged


def test_a_linked_worktree_builds_nothing_and_names_the_main_checkout(
    main: Path, tmp_path: Path
) -> None:
    worktree = _add_worktree(main)
    result = _hook(worktree, "session-start")
    assert result.returncode == 0, result.stderr
    assert _driver_calls(tmp_path) == ""
    assert WORKTREE_HEADLINE in result.stdout
    assert str(main.resolve()) in result.stdout
    assert not list(worktree.glob("untracked/*.sock*"))
    assert not list(worktree.glob("untracked/*launch.lock"))


def test_a_linked_worktree_status_line_builds_nothing(main: Path, tmp_path: Path) -> None:
    worktree = _add_worktree(main)
    result = _hook(worktree, "status-line")
    assert _driver_calls(tmp_path) == ""
    assert str(main.resolve()) in result.stdout


def test_a_clone_inside_a_linked_worktree_builds_nothing(main: Path, tmp_path: Path) -> None:
    worktree = _add_worktree(main)
    nested = worktree / "untracked" / "scratch" / "clone"
    nested.parent.mkdir(parents=True)
    subprocess.run([GIT, "clone", "--quiet", str(main), str(nested)], check=True)
    result = _hook(nested, "session-start")
    assert result.returncode == 0, result.stderr
    assert _driver_calls(tmp_path) == ""
    assert WORKTREE_HEADLINE in result.stdout
    assert str(main.resolve()) in result.stdout


@pytest.fixture
def events_dir() -> Iterator[Path]:
    """A short events directory: a socket path under pytest's tmp_path is too long."""
    with tempfile.TemporaryDirectory(prefix="ev", dir="/tmp") as found:
        yield Path(found)


def _leftover_relay(checkout: Path, tmp_path: Path, events: Path) -> Path:
    """An older daemon's relay left in ``checkout``: a socket and a relay that leaves a mark.

    The forwarder is this repository's own generated one, relay block included.
    """
    hooks = checkout / ".claude" / "hooks"
    (hooks / "notification").write_text(
        (REPO_ROOT / ".claude" / "hooks" / "notification").read_text()
    )
    (hooks / "notification").chmod(0o755)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(events / "notification.sock"))
    server.close()
    mark = tmp_path / "relayed.mark"
    relay = checkout / "untracked" / "bin" / "hooks-relay"
    relay.parent.mkdir(parents=True)
    relay.write_text(f'#!/bin/bash\necho relayed > "{mark}"\nprintf "{{}}\\n"\n')
    relay.chmod(0o755)
    return mark


def _notify(checkout: Path, events: Path) -> None:
    subprocess.run(
        [BASH, str(checkout / ".claude" / "hooks" / "notification")],
        input="{}",
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.REQUEST_DEFAULT,
        cwd=checkout,
        env={**os.environ, "HOOKS_DAEMON_EVENTS_DIR": str(events)},
    )


def test_the_main_checkout_still_relays_to_its_daemon(
    main: Path, tmp_path: Path, events_dir: Path
) -> None:
    """Control: the leftover relay is reachable, so its silence below means something."""
    mark = _leftover_relay(main, tmp_path, events_dir)
    _notify(main, events_dir)
    assert mark.exists()


def test_a_worktree_never_relays_to_a_leftover_daemon(
    main: Path, tmp_path: Path, events_dir: Path
) -> None:
    worktree = _add_worktree(main)
    mark = _leftover_relay(worktree, tmp_path, events_dir)
    _notify(worktree, events_dir)
    assert not mark.exists()


#: The wrapper's "cannot serve from here" code. The git pre-push hook passes a
#: launcher's exit 5 on to the main checkout's launcher; any other code skips its check.
CANNOT_SERVE_HERE: Final[int] = 5


def _wrapper(checkout: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the checkout's own ``bin/hooks-daemon`` with ``args``."""
    return _run([str(checkout / "bin" / "hooks-daemon"), *args], checkout)


def test_the_main_checkout_wrapper_repair_reaches_the_driver(main: Path, tmp_path: Path) -> None:
    """Control: repair with no venv builds one through the clone's own driver."""
    _wrapper(main, "repair")
    assert str(main) in _driver_calls(tmp_path)


@pytest.mark.parametrize("verb", ["repair", "restart", "status"])
def test_the_wrapper_refuses_in_a_linked_worktree(main: Path, tmp_path: Path, verb: str) -> None:
    worktree = _add_worktree(main)
    result = _wrapper(worktree, verb)
    assert result.returncode == CANNOT_SERVE_HERE
    assert REFUSED in result.stderr, result.stderr
    assert str(main.resolve()) in result.stderr
    assert _driver_calls(tmp_path) == ""


def test_the_wrapper_refuses_in_a_clone_inside_a_linked_worktree(
    main: Path, tmp_path: Path
) -> None:
    worktree = _add_worktree(main)
    nested = worktree / "untracked" / "scratch" / "clone"
    nested.parent.mkdir(parents=True)
    subprocess.run([GIT, "clone", "--quiet", str(main), str(nested)], check=True)
    result = _wrapper(nested, "repair")
    assert result.returncode == CANNOT_SERVE_HERE
    assert REFUSED in result.stderr, result.stderr
    assert str(main.resolve()) in result.stderr
    assert _driver_calls(tmp_path) == ""


def test_a_clone_inside_the_main_checkout_still_reaches_the_driver(
    main: Path, tmp_path: Path
) -> None:
    """The release gate's scratch clone (RELEASING.md Step 12.0) is not a worktree."""
    nested = main / "untracked" / "scratch" / "clone"
    nested.parent.mkdir(parents=True)
    _git(main, "clone", "--quiet", str(main), str(nested))
    result = _hook(nested, "session-start")
    assert result.returncode == 0, result.stderr
    assert str(nested) in _driver_calls(tmp_path)
