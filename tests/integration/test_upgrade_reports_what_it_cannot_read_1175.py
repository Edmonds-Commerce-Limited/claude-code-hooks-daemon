"""The upgrade reports a git or config it cannot read, and never takes it for an answer (#1175)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.integration.test_rollback_sh_worktree_daemon_dir import _bash, _worktree_daemon
from tests.integration.test_upgrade_early_refusal_restores_clone import (
    _daemon_clone_on_target,
    _direct,
    _env,
    _project,
)
from tests.integration.test_upgrade_sh_unattended import _build, _git

_BROKEN = "daemon: [not closed\n"


def _without_yaml(tmp_path: Path) -> dict[str, str]:
    """A Python that has no PyYAML, as on many client machines."""
    python = tmp_path / "python3-bare"
    python.write_text(f'#!/bin/bash\nexec "{sys.executable}" -S -E "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    return {"HOOKS_DAEMON_PYTHON": str(python)}


@pytest.mark.parametrize(("flags", "status"), [((), 1), (("--unattended",), 5)])
def test_a_config_that_cannot_be_read_stops_the_upgrade(
    tmp_path: Path, flags: tuple[str, ...], status: int
) -> None:
    fixture = _build(tmp_path)
    (fixture.project / ".claude" / "hooks-daemon.yaml").write_text(_BROKEN, encoding="utf-8")
    _git(fixture.project, "add", ".claude/hooks-daemon.yaml")
    _git(fixture.project, "commit", "-q", "-m", "config")
    head = fixture.head()

    result = fixture.run(*flags, "v1.1.0")

    assert result.returncode == status, result.stdout + result.stderr
    assert "could not be read" in result.stderr
    assert "while parsing a flow sequence" in result.stderr, "the cause is shown"
    assert fixture.head() == head
    assert not fixture.flags_out.exists()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "daemon:\n",
        "daemon:\n  self_install_mode: false\n",
        "daemon:\n  log_level: INFO  # self_install_mode: true\n",
    ],
)
@pytest.mark.parametrize("bare", [True, False])
def test_a_client_upgrades_with_and_without_a_yaml_module(
    tmp_path: Path, text: str, bare: bool
) -> None:
    fixture = _build(tmp_path)
    (fixture.project / ".claude" / "hooks-daemon.yaml").write_text(text, encoding="utf-8")

    result = fixture.run("v1.1.0", extra_env=_without_yaml(tmp_path) if bare else {})

    assert result.returncode == 0, result.stdout + result.stderr
    assert fixture.flags_out.exists()


@pytest.mark.parametrize(
    "line",
    [
        "self_install_mode: true",
        "self_install_mode: True  # here",
        "self_install_mode: yes",
        "self_install_mode: 'true'",
        '"self_install_mode": "true"',
        "{log_level: INFO, self_install_mode: true}",
    ],
)
def test_a_python_without_yaml_still_refuses_the_daemons_own_repository(
    tmp_path: Path, line: str
) -> None:
    fixture = _build(tmp_path)
    config = fixture.project / ".claude" / "hooks-daemon.yaml"
    config.write_text(f"daemon:\n  {line}\n", encoding="utf-8")

    result = fixture.run("v1.1.0", extra_env=_without_yaml(tmp_path))

    assert result.returncode == 1, result.stdout + result.stderr
    assert "self-install mode" in result.stderr
    assert not fixture.flags_out.exists()


def test_a_snapshot_without_a_readable_commit_is_refused(tmp_path: Path) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    (daemon / ".git").write_text("gitdir: /nowhere/at/all\n", encoding="utf-8")

    result = _bash(f"create_state_snapshot '{project}' '{daemon}' normal", project)

    assert result.returncode == 1, result.stdout + result.stderr
    # The words differ between git versions.
    assert "fatal: " in result.stderr, "git's own message is shown"
    assert not (daemon / "untracked").exists()


def test_an_upgrade_that_could_not_be_rolled_back_does_not_start(tmp_path: Path) -> None:
    project = _project(tmp_path, git="worktree")
    daemon = _daemon_clone_on_target(tmp_path, project)
    # A HEAD on a branch without a commit: git reads the repository, but has no commit to name.
    _git(daemon, "symbolic-ref", "HEAD", "refs/heads/unborn")

    result = _direct(project, daemon, _env(tmp_path))

    assert result.returncode == 1, result.stdout
    assert "could not be rolled back" in result.stdout
    assert "Needed a single revision" in result.stdout, "git's own message is shown"
    assert "Step 3" not in result.stdout


def _saved(project: Path, daemon: Path) -> str:
    """The id of a snapshot that was made."""
    result = _bash(f"create_state_snapshot '{project}' '{daemon}' normal", project)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip().splitlines()[-1]


@pytest.mark.parametrize("blocked", ["untracked", "untracked/upgrade-snapshots"])
def test_a_snapshot_that_cannot_be_written_is_none(tmp_path: Path, blocked: str) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    file = daemon / blocked
    file.parent.mkdir(exist_ok=True)
    file.write_text("a file, where a folder belongs\n", encoding="utf-8")

    result = _bash(
        f"if ! create_state_snapshot '{project}' '{daemon}' normal; then exit 7; fi", project
    )

    assert result.returncode == 7, result.stdout + result.stderr
    assert "State snapshot created" not in result.stdout + result.stderr
    assert "ot a directory" in result.stderr, "the cause is shown"
    assert file.read_text(encoding="utf-8") == "a file, where a folder belongs\n"


@pytest.mark.parametrize("failing", ["cat", "cp"])
def test_a_snapshot_that_is_not_complete_is_taken_away(tmp_path: Path, failing: str) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    (project / ".claude" / "init.sh").write_text("x\n", encoding="utf-8")
    no_space = f"{failing}() {{ echo 'No space left on device' >&2; return 1; }}"

    result = _bash(
        f"{no_space}\nif ! create_state_snapshot '{project}' '{daemon}' normal; then exit 7; fi",
        project,
    )

    assert result.returncode == 7, result.stdout + result.stderr
    assert "No space left on device" in result.stderr
    assert list((daemon / "untracked" / "upgrade-snapshots").iterdir()) == []


def test_a_commit_that_is_gone_is_no_place_to_return_to(tmp_path: Path) -> None:
    project = _project(tmp_path, git="worktree")
    daemon = _daemon_clone_on_target(tmp_path, project)
    _git(daemon, "checkout", "-q", "--detach")
    (daemon / ".git" / "HEAD").write_text("1" * 40 + "\n", encoding="utf-8")

    result = _direct(project, daemon, _env(tmp_path))
    snapshot = _bash(f"create_state_snapshot '{project}' '{daemon}' normal", project)

    assert result.returncode == 1, result.stdout
    assert "could not be rolled back" in result.stdout
    assert "Step 3" not in result.stdout
    assert snapshot.returncode == 1, snapshot.stdout + snapshot.stderr


def test_hook_scripts_below_a_name_with_a_space_are_saved_and_put_back(tmp_path: Path) -> None:
    base = tmp_path / "a b"
    base.mkdir()
    project, daemon = _worktree_daemon(base)
    hook = project / ".claude" / "hooks" / "pre-tool-use"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("old\n", encoding="utf-8")
    snapshot = _saved(project, daemon)
    hook.write_text("new\n", encoding="utf-8")

    result = _bash(f"restore_state_snapshot '{project}' '{daemon}' {snapshot} normal", project)

    assert result.returncode == 0, result.stdout + result.stderr
    assert hook.read_text(encoding="utf-8") == "old\n"


_HALF_LISTED = """find() {
    case "$1" in
        */hooks) command find "$@"; echo 'Permission denied' >&2; return 1 ;;
        *) command find "$@" ;;
    esac
}"""


@pytest.mark.parametrize("step", ["create", "restore"])
def test_hook_scripts_that_cannot_be_listed_are_not_taken_for_all(
    tmp_path: Path, step: str
) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    hook = project / ".claude" / "hooks" / "pre-tool-use"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("old\n", encoding="utf-8")
    call = f"create_state_snapshot '{project}' '{daemon}' normal"
    if step == "restore":
        call = f"restore_state_snapshot '{project}' '{daemon}' {_saved(project, daemon)} normal"

    result = _bash(f"{_HALF_LISTED}\nif ! {call}; then exit 7; fi", project)

    assert result.returncode == 7, result.stdout + result.stderr
    assert "Could not list the hook scripts" in result.stdout + result.stderr
    if step == "create":
        assert list((daemon / "untracked" / "upgrade-snapshots").iterdir()) == []


@pytest.mark.parametrize("name", ["hooks-daemon.yaml", "settings.json"])
def test_a_config_that_cannot_be_put_back_is_reported(tmp_path: Path, name: str) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    config = project / ".claude" / name
    config.write_text("{}\n", encoding="utf-8")
    snapshot = _saved(project, daemon)
    failing = f'cp() {{ case "$*" in *{name}*) echo \'No space left\' >&2; return 1 ;; esac; command cp "$@"; }}'

    result = _bash(
        f"{failing}\nif ! restore_state_snapshot '{project}' '{daemon}' {snapshot} normal; then exit 7; fi",
        project,
    )

    assert result.returncode == 7, result.stdout + result.stderr
    assert f"Could not restore {name}" in result.stdout + result.stderr


def test_a_clone_git_refuses_is_reported_in_gits_words(tmp_path: Path) -> None:
    project = _project(tmp_path, git="worktree")
    daemon = _daemon_clone_on_target(tmp_path, project)
    # Refused as a clone of another owner is, which a test cannot make without root.
    _git(daemon, "config", "core.repositoryformatversion", "99")

    result = _direct(project, daemon, _env(tmp_path))

    assert result.returncode == 1, result.stdout
    assert "found 99" in result.stdout, "git's own message is shown"
    assert "git could not read the daemon directory" in result.stdout


def test_a_damaged_clone_is_not_taken_for_a_plain_folder(tmp_path: Path) -> None:
    project = _project(tmp_path, git="worktree")
    daemon = _daemon_clone_on_target(tmp_path, project)
    (daemon / ".git" / "HEAD").unlink()

    result = _direct(project, daemon, _env(tmp_path))

    assert result.returncode == 1, result.stdout
    assert "holds a .git that git does not accept" in result.stdout, result.stdout
    assert "not a git repository" in result.stdout, "git's own message is shown"


def test_the_first_layer_says_the_same(tmp_path: Path) -> None:
    fixture = _build(tmp_path)
    (fixture.project / ".claude" / "hooks-daemon" / ".git" / "HEAD").unlink()
    damaged = fixture.run("v1.1.0")
    assert damaged.returncode == 1, damaged.stdout + damaged.stderr
    assert "holds a .git that git does not accept" in damaged.stderr
    assert not fixture.flags_out.exists()


def test_the_cleanup_of_old_snapshots_removes_nothing_beside_them(tmp_path: Path) -> None:
    """A path with a space was split, and each part of it handed to the removal."""
    base = tmp_path / "my project"
    base.mkdir()
    project, daemon = _worktree_daemon(base)
    # What the parts of the split path name: beside the project, and below the present folder.
    beside = tmp_path / "my"
    below = project / Path(*(daemon / "untracked").relative_to(tmp_path).parts)
    below = project / str(below.relative_to(project)).removeprefix("my ")
    for folder in (beside, below):
        folder.mkdir(parents=True)
        (folder / "work.txt").write_text("work\n", encoding="utf-8")
    snapshots = daemon / "untracked" / "upgrade-snapshots"
    names = [f"2026010{day}_000000" for day in range(1, 6)]
    for name in names:
        (snapshots / name).mkdir(parents=True)

    listed = _bash(f"list_snapshots '{daemon}'", project)
    result = _bash(f"cleanup_old_snapshots '{daemon}' 3", project)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (beside / "work.txt").exists()
    assert (below / "work.txt").exists()
    assert sorted(entry.name for entry in snapshots.iterdir()) == names[2:]
    assert all(name in listed.stdout for name in names), listed.stdout + listed.stderr
