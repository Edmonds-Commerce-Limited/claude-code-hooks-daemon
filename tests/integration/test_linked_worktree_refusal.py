"""GitHub issue #597 - no daemon is provisioned or installed in a linked git worktree.

A linked worktree (made by ``git worktree add``) is one whose git directory
differs from the common directory every worktree of the repository shares. Its
hooks come from the main checkout's install, so every entry point that could
build a daemon refuses there, naming the main checkout, and the hook path's
advice never suggests provisioning one. A plain checkout and the main worktree
are unaffected.

Each script is fetched or deployed standalone, so the detection is carried
byte-identical between ``# BEGIN linked-worktree-guard`` and
``# END linked-worktree-guard`` in every one of them; this module pins that.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Final

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from tests.integration.test_init_sh_needs_provision import _fresh_clone, _link_tools

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
BASH: Final[str] = shutil.which("bash") or "/bin/bash"
GIT: Final[str] = shutil.which("git") or "git"

PROVISION_SH: Final[Path] = REPO_ROOT / "provision.sh"
INSTALL_SH: Final[Path] = REPO_ROOT / "install.sh"
UPGRADE_SH: Final[Path] = REPO_ROOT / "scripts" / "upgrade.sh"
INIT_SH: Final[Path] = REPO_ROOT / "init.sh"
SKILL_INSTALL_SH: Final[Path] = (
    REPO_ROOT
    / "src"
    / "claude_code_hooks_daemon"
    / "skills"
    / "hooks-daemon"
    / "scripts"
    / "install.sh"
)
DEPLOYED_SKILL_INSTALL_SH: Final[Path] = (
    REPO_ROOT / ".claude" / "skills" / "hooks-daemon" / "scripts" / "install.sh"
)
#: The CLI wrapper refuses every verb in a worktree (GitHub #1020).
WRAPPER: Final[Path] = REPO_ROOT / "bin" / "hooks-daemon"
CARRIERS: Final[tuple[Path, ...]] = (
    PROVISION_SH,
    INSTALL_SH,
    UPGRADE_SH,
    INIT_SH,
    SKILL_INSTALL_SH,
    DEPLOYED_SKILL_INSTALL_SH,
    WRAPPER,
)

BEGIN: Final[str] = "# BEGIN linked-worktree-guard"
END: Final[str] = "# END linked-worktree-guard"
REFUSED: Final[str] = "REFUSED:"
PROVISION_COMMAND: Final[str] = "bash .claude/provision.sh"
WORKTREE_HEADLINE: Final[str] = "linked git worktree"
UPGRADE_LOCK_NAME: Final[str] = "hooks-daemon-upgrade.lock"

_GIT_IDENTITY: Final[tuple[str, ...]] = (
    "-c",
    "user.name=Fixture",
    "-c",
    "user.email=fixture@example.invalid",
)


def _block(script: Path) -> str:
    text = script.read_text()
    start = text.index(BEGIN)
    end = text.index(END, start) + len(END)
    return text[start:end]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [GIT, *_GIT_IDENTITY, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        timeout=Timeout.REQUEST_DEFAULT,
    )


def _commit_all(repo: Path) -> None:
    _git(repo, "init", "--quiet", "--initial-branch=main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "fixture")


def _add_worktree(main: Path) -> Path:
    worktree = main.parent / "linked"
    _git(main, "worktree", "add", "--quiet", "-b", "linked", str(worktree))
    return worktree


def _repo_with_worktree(tmp_path: Path) -> tuple[Path, Path]:
    main = tmp_path / "main"
    (main / ".claude").mkdir(parents=True)
    (main / ".claude" / "settings.json").write_text("{}\n")
    (main / "README.md").write_text("fixture\n")
    _commit_all(main)
    return main, _add_worktree(main)


def _detect(directory: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    script = "\n".join(
        ["set -euo pipefail", _block(PROVISION_SH), '_hooks_daemon_linked_worktree_main "$1"']
    )
    return subprocess.run(
        [BASH, "-c", script, "detect", str(directory)],
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.REQUEST_DEFAULT,
        env={**os.environ, **(env or {})},
    )


def _hook_env(main: Path, worktree: Path) -> dict[str, str]:
    """What git exports to a hook run from ``worktree`` (GitHub #1040)."""
    return {
        "GIT_DIR": str(main / ".git" / "worktrees" / worktree.name),
        "GIT_WORK_TREE": str(worktree),
        "GIT_INDEX_FILE": str(main / ".git" / "worktrees" / worktree.name / "index"),
    }


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.REQUEST_DEFAULT,
        env={**os.environ, "HOME": str(cwd.parent)},
    )


def _assert_refused(result: subprocess.CompletedProcess[str], main: Path) -> None:
    assert result.returncode != 0, result.stdout + result.stderr
    assert REFUSED in result.stderr, result.stderr
    assert str(main.resolve()) in result.stderr, result.stderr


class TestTheGuardIsOneBlock:
    def test_every_carrier_holds_the_same_block(self) -> None:
        expected = _block(PROVISION_SH)
        for carrier in CARRIERS:
            assert _block(carrier) == expected, carrier

    def test_the_deployed_provision_copy_is_the_same_file(self) -> None:
        deployed = REPO_ROOT / ".claude" / "provision.sh"
        assert deployed.read_text() == PROVISION_SH.read_text()


class TestDetection:
    def test_a_linked_worktree_names_the_main_checkout(self, tmp_path: Path) -> None:
        main, worktree = _repo_with_worktree(tmp_path)
        result = _detect(worktree)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(main.resolve())

    def test_a_subdirectory_of_a_linked_worktree_is_inside_it(self, tmp_path: Path) -> None:
        main, worktree = _repo_with_worktree(tmp_path)
        result = _detect(worktree / ".claude")
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(main.resolve())

    def test_the_main_worktree_is_not_linked(self, tmp_path: Path) -> None:
        main, _worktree = _repo_with_worktree(tmp_path)
        assert _detect(main).returncode == 1

    def test_a_plain_checkout_is_not_linked(self, tmp_path: Path) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        (plain / "README.md").write_text("fixture\n")
        _commit_all(plain)
        assert _detect(plain).returncode == 1

    def test_a_directory_outside_any_repository_is_not_linked(self, tmp_path: Path) -> None:
        loose = tmp_path / "loose"
        loose.mkdir()
        assert _detect(loose).returncode == 1

    def test_a_hook_s_exported_git_dir_never_makes_the_main_checkout_linked(
        self, tmp_path: Path
    ) -> None:
        """#1040, a regression of the #1020 fix: a pre-push hook in a worktree calls main's wrapper."""
        main, worktree = _repo_with_worktree(tmp_path)
        result = _detect(main, _hook_env(main, worktree))
        assert result.returncode == 1, result.stdout + result.stderr

    def test_a_real_pre_push_hook_in_a_worktree_reads_main_as_not_linked(
        self, tmp_path: Path
    ) -> None:
        """#1040 with the environment git itself gives a hook, not a hand-built one."""
        main, worktree = _repo_with_worktree(tmp_path)
        bare = tmp_path / "remote.git"
        _git(tmp_path, "init", "--quiet", "--bare", str(bare))
        _git(main, "remote", "add", "origin", str(bare))
        seen = tmp_path / "seen"
        hook = main / ".git" / "hooks" / "pre-push"
        hook.write_text(
            "\n".join(
                [
                    "#!" + BASH,
                    "set -uo pipefail",
                    _block(PROVISION_SH),
                    f'_hooks_daemon_linked_worktree_main "{main}" > /dev/null',
                    f'echo "main=$?" > "{seen}"',
                    f'_hooks_daemon_linked_worktree_main "{worktree}" > /dev/null',
                    f'echo "worktree=$?" >> "{seen}"',
                    "",
                ]
            )
        )
        hook.chmod(0o755)
        _git(worktree, "push", "--quiet", "origin", "linked")
        assert seen.read_text().split() == ["main=1", "worktree=0"]

    def test_a_hook_s_exported_git_dir_still_finds_the_worktree_linked(
        self, tmp_path: Path
    ) -> None:
        main, worktree = _repo_with_worktree(tmp_path)
        result = _detect(worktree, _hook_env(main, worktree))
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(main.resolve())

    def test_a_hook_s_exported_git_dir_never_makes_a_plain_checkout_linked(
        self, tmp_path: Path
    ) -> None:
        main, worktree = _repo_with_worktree(tmp_path / "other")
        plain = tmp_path / "plain"
        plain.mkdir()
        (plain / "README.md").write_text("fixture\n")
        _commit_all(plain)
        assert _detect(plain, _hook_env(main, worktree)).returncode == 1


class TestEntryPointsRefuse:
    def test_provision_refuses_and_builds_nothing(self, tmp_path: Path) -> None:
        main = tmp_path / "main"
        claude = main / ".claude"
        claude.mkdir(parents=True)
        shutil.copy2(PROVISION_SH, claude / "provision.sh")
        shutil.copy2(INIT_SH, claude / "init.sh")
        (claude / "hooks-daemon.yaml").write_text('daemon:\n  expected_version: "3.68.0"\n')
        _commit_all(main)
        worktree = _add_worktree(main)

        result = _run([BASH, str(worktree / ".claude" / "provision.sh")], worktree)

        _assert_refused(result, main)
        assert not (worktree / ".claude" / "hooks-daemon").exists()

    def test_provision_in_the_background_refuses_too(self, tmp_path: Path) -> None:
        main = tmp_path / "main"
        claude = main / ".claude"
        claude.mkdir(parents=True)
        shutil.copy2(PROVISION_SH, claude / "provision.sh")
        shutil.copy2(INIT_SH, claude / "init.sh")
        _commit_all(main)
        worktree = _add_worktree(main)

        result = _run([BASH, str(worktree / ".claude" / "provision.sh"), "--background"], worktree)

        _assert_refused(result, main)
        assert not (worktree / ".claude" / "hooks-daemon").exists()

    def test_install_refuses_before_cloning(self, tmp_path: Path) -> None:
        main, worktree = _repo_with_worktree(tmp_path)

        result = _run([BASH, str(INSTALL_SH)], worktree)

        _assert_refused(result, main)
        assert not (worktree / ".claude" / "hooks-daemon").exists()

    @pytest.mark.parametrize("skill_script", [SKILL_INSTALL_SH, DEPLOYED_SKILL_INSTALL_SH])
    def test_the_install_skill_refuses_before_fetching(
        self, tmp_path: Path, skill_script: Path
    ) -> None:
        main, worktree = _repo_with_worktree(tmp_path)

        result = _run([BASH, str(skill_script)], worktree)

        _assert_refused(result, main)
        assert not (worktree / ".claude" / "hooks-daemon").exists()

    def test_upgrade_refuses_before_taking_the_lock(self, tmp_path: Path) -> None:
        main, worktree = _repo_with_worktree(tmp_path)

        result = _run([BASH, str(UPGRADE_SH), "--project-root", str(worktree)], tmp_path)

        _assert_refused(result, main)
        assert not (main / ".git" / UPGRADE_LOCK_NAME).exists()
        assert not (worktree / ".claude" / "hooks-daemon").exists()


def _hook(project: Path, event: str) -> subprocess.CompletedProcess[str]:
    bin_dir = project.parent / "bin"
    _link_tools(bin_dir, jq=True, python3=True)
    if not (bin_dir / "git").exists():
        (bin_dir / "git").symlink_to(GIT)
    body = {
        "cwd": str(project),
        "hook_event_name": event,
        "synthetic_source": "test-probe",
        "probe_as": "main",
    }
    return subprocess.run(
        [BASH, str(project / ".claude" / "hooks" / event)],
        input=json.dumps(body),
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.REQUEST_DEFAULT,
        cwd=project,
        env={"PATH": str(bin_dir), "HOME": str(project.parent)},
    )


class TestHookAdviceInAWorktree:
    @pytest.fixture
    def checkouts(self, tmp_path: Path) -> tuple[Path, Path]:
        main = _fresh_clone(tmp_path)
        _commit_all(main)
        return main, _add_worktree(main)

    def test_session_start_names_the_main_checkout_not_provision(
        self, checkouts: tuple[Path, Path]
    ) -> None:
        main, worktree = checkouts
        result = _hook(worktree, "session-start")
        assert result.returncode == 0, result.stderr
        assert PROVISION_COMMAND not in result.stdout
        assert WORKTREE_HEADLINE in result.stdout
        assert str(main.resolve()) in result.stdout
        assert not (worktree / ".claude" / "hooks-daemon" / "untracked" / "venv").exists()

    def test_the_status_line_names_the_main_checkout_not_provision(
        self, checkouts: tuple[Path, Path]
    ) -> None:
        main, worktree = checkouts
        result = _hook(worktree, "status-line")
        assert PROVISION_COMMAND not in result.stdout
        assert str(main.resolve()) in result.stdout

    def test_the_main_checkout_still_gets_the_provision_advice(
        self, checkouts: tuple[Path, Path]
    ) -> None:
        main, _worktree = checkouts
        result = _hook(main, "session-start")
        assert result.returncode == 0, result.stderr
        assert PROVISION_COMMAND in result.stdout
        assert WORKTREE_HEADLINE not in result.stdout
