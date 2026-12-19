"""``mkplan.bash`` with ``plan_workflow.storage: hybrid`` (Plan 00649, Task 2.1).

New plans and their journal entries land on the ``plans`` branch and are reached
through links in the plan directory; the number sequence spans both stores. With
storage ``tree`` the script behaves as it always did.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout

_REPO_ROOT = Path(__file__).resolve().parents[3]
_TEMPLATE = (
    _REPO_ROOT / "src" / "claude_code_hooks_daemon" / "install" / "templates" / "mkplan.bash"
)
_PLAN_ASSETS = _REPO_ROOT / "CLAUDE" / "Plan"
_COUNTER_KEY = "hooksdaemon.latestPlanNumber"
_SHELL_TIMEOUT = Timeout.QA_TEST_TIMEOUT * 4


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=_SHELL_TIMEOUT,
    )
    return result.stdout.strip()


def _make_repo(root: Path, storage: str) -> Path:
    plan_dir = root / "CLAUDE" / "Plan"
    plan_dir.mkdir(parents=True)
    script = plan_dir / "mkplan.bash"
    script.write_bytes(_TEMPLATE.read_bytes())
    script.chmod(0o755)
    for asset in _PLAN_ASSETS.glob("_*"):
        if asset.is_file():
            (plan_dir / asset.name).write_bytes(asset.read_bytes())
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir()
    config.write_text(f'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: {storage}\n')
    (root / ".gitignore").write_text("/untracked/\n")
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "config", "user.email", "mkplan-tester@test.invalid")
    _git(root, "config", "user.name", "Mkplan Tester")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")
    _git(root, "config", "--local", _COUNTER_KEY, "208")
    return root


@pytest.fixture
def cli(tmp_path: Path) -> Path:
    """A stand-in for ``bin/hooks-daemon`` that runs the code under test."""
    wrapper = tmp_path / "hooks-daemon-wrapper"
    wrapper.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" -m claude_code_hooks_daemon.daemon.cli "$@"\n'
    )
    wrapper.chmod(0o755)
    return wrapper


@pytest.fixture
def hybrid(tmp_path: Path) -> Path:
    return _make_repo(tmp_path / "hybrid", "hybrid")


def _env(cli: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["MKPLAN_HOOKS_DAEMON"] = str(cli)
    env["PYTHONPATH"] = str(_REPO_ROOT / "src")
    return env


def _mkplan(repo: Path, cli: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(repo / "CLAUDE" / "Plan" / "mkplan.bash"), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=repo,
        env=_env(cli),
        timeout=_SHELL_TIMEOUT,
    )


class TestHybridCreate:
    def test_new_plan_is_created_on_the_plans_branch(self, hybrid: Path, cli: Path) -> None:
        result = _mkplan(hybrid, cli, "new-thing")

        assert result.returncode == 0, result.stderr
        link = hybrid / "CLAUDE" / "Plan" / "00209-new-thing"
        assert result.stdout.strip() == str(link)
        assert link.is_symlink()
        assert (link / "PLAN.md").read_text().startswith("# Plan 00209")
        real = hybrid / "untracked" / "plan-meta" / "00209-new-thing"
        assert (real / "PLAN.md").is_file()
        assert any((real / "JOURNAL").rglob("*.md"))
        subject = _git(hybrid, "log", "-1", "--format=%s", "plans")
        assert subject == "Plan 00209: create new-thing"
        assert _git(hybrid, "config", "--local", _COUNTER_KEY) == "209"

    def test_a_block_mode_plan_qa_gate_accepts_the_new_plan(
        self, tmp_path: Path, cli: Path
    ) -> None:
        """The create commit carries its own index row and an archive exists (index-at-birth,
        structure-archive-dirs), so a project gating plan QA in block mode can make plans."""
        repo = _make_repo(tmp_path / "strict", "hybrid")
        config = repo / ".claude" / "hooks-daemon.yaml"
        config.write_text(config.read_text() + "  qa:\n    commit_gate_mode: block\n")

        result = _mkplan(repo, cli, "strict-thing")

        assert result.returncode == 0, result.stderr
        meta = repo / "untracked" / "plan-meta"
        committed = _git(meta, "show", "plans:README.md")
        assert "](00209-strict-thing/PLAN.md)" in committed
        assert _git(meta, "status", "--porcelain") == ""

    def test_code_branch_is_untouched(self, hybrid: Path, cli: Path) -> None:
        head = _git(hybrid, "rev-parse", "main")
        assert _mkplan(hybrid, cli, "new-thing").returncode == 0
        assert _git(hybrid, "rev-parse", "main") == head
        assert _git(hybrid, "status", "--porcelain") == ""
        assert "00209" not in _git(hybrid, "ls-files", "CLAUDE/Plan")

    def test_numbers_continue_across_runs(self, hybrid: Path, cli: Path) -> None:
        assert _mkplan(hybrid, cli, "one").returncode == 0
        second = _mkplan(hybrid, cli, "two")
        assert second.returncode == 0, second.stderr
        assert (hybrid / "CLAUDE" / "Plan" / "00210-two").is_symlink()

    def test_number_is_above_plans_only_on_the_meta_branch(self, hybrid: Path, cli: Path) -> None:
        assert _mkplan(hybrid, cli, "seed").returncode == 0
        far = hybrid / "untracked" / "plan-meta" / "00300-far-ahead"
        far.mkdir()
        (far / "PLAN.md").write_text("# Plan 00300: far ahead\n")
        _git(hybrid / "untracked" / "plan-meta", "add", "-A")
        _git(hybrid / "untracked" / "plan-meta", "commit", "--quiet", "-m", "far")

        result = _mkplan(hybrid, cli, "after-far")

        assert result.returncode == 0, result.stderr
        assert (hybrid / "CLAUDE" / "Plan" / "00301-after-far").is_symlink()

    def test_number_is_above_tree_plans_too(self, hybrid: Path, cli: Path) -> None:
        (hybrid / "CLAUDE" / "Plan" / "00250-old-tree-plan").mkdir()
        result = _mkplan(hybrid, cli, "after-tree")
        assert result.returncode == 0, result.stderr
        assert (hybrid / "CLAUDE" / "Plan" / "00251-after-tree").is_symlink()


class TestHybridJournal:
    def test_journal_entry_is_committed_on_the_plans_branch(self, hybrid: Path, cli: Path) -> None:
        assert _mkplan(hybrid, cli, "journalled").returncode == 0
        body = hybrid / "body.txt"
        body.write_text("Something happened.\n")
        before = int(_git(hybrid, "rev-list", "--count", "plans"))

        result = _mkplan(hybrid, cli, "--journal", "209", "finding", str(body))

        assert result.returncode == 0, result.stderr
        assert int(_git(hybrid, "rev-list", "--count", "plans")) == before + 1
        subject = _git(hybrid, "log", "-1", "--format=%s", "plans")
        assert subject == "Plan 00209 journal: finding"
        meta = hybrid / "untracked" / "plan-meta"
        assert _git(meta, "status", "--porcelain") == ""

    def test_journal_for_a_tree_plan_does_not_touch_the_plans_branch(
        self, hybrid: Path, cli: Path
    ) -> None:
        old = hybrid / "CLAUDE" / "Plan" / "00100-old"
        old.mkdir()
        (old / "PLAN.md").write_text("# Plan 00100: old\n")
        body = hybrid / "body.txt"
        body.write_text("Note.\n")
        assert _mkplan(hybrid, cli, "seed").returncode == 0
        head = _git(hybrid, "rev-parse", "plans")

        result = _mkplan(hybrid, cli, "--journal", "100", "action", str(body))

        assert result.returncode == 0, result.stderr
        assert _git(hybrid, "rev-parse", "plans") == head
        assert any((old / "JOURNAL").rglob("*.md"))

    def test_journal_reaches_a_plan_archived_on_the_plans_branch(
        self, hybrid: Path, cli: Path
    ) -> None:
        """An archived plan on ``plans`` has no link in the plan dir; it is still journalled."""
        assert _mkplan(hybrid, cli, "archived").returncode == 0
        meta = hybrid / "untracked" / "plan-meta"
        assert (meta / "Completed").is_dir()  # seeded with the branch
        _git(meta, "mv", "00209-archived", "Completed/00209-archived")
        _git(meta, "commit", "--quiet", "-m", "archive 00209")
        (hybrid / "CLAUDE" / "Plan" / "00209-archived").unlink()
        body = hybrid.parent / "archived-body.txt"
        body.write_text("Late note on an archived plan.\n")
        before = int(_git(hybrid, "rev-list", "--count", "plans"))

        result = _mkplan(hybrid, cli, "--journal", "209", "finding", str(body))

        assert result.returncode == 0, result.stderr
        written = Path(result.stdout.strip())
        assert written.is_relative_to(meta / "Completed" / "00209-archived" / "JOURNAL")
        assert int(_git(hybrid, "rev-list", "--count", "plans")) == before + 1
        assert _git(meta, "status", "--porcelain") == ""
        assert _git(hybrid, "status", "--porcelain") == ""


def _verb_wrapper(tmp_path: Path, verb: str, action: str) -> Path:
    """A CLI wrapper that runs ``action`` (shell) before delegating, when called with ``verb``."""
    wrapper = tmp_path / f"wrapper-{verb}"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'if [ "$2" = "{verb}" ]; then\n'
        f"{action}\n"
        "fi\n"
        f'exec "{sys.executable}" -m claude_code_hooks_daemon.daemon.cli "$@"\n'
    )
    wrapper.chmod(0o755)
    return wrapper


class TestHybridLockAndFailures:
    def test_early_lock_release_does_not_delete_a_later_runners_lock(
        self, hybrid: Path, tmp_path: Path
    ) -> None:
        """A lock another runner takes after our early release survives our exit."""
        common = Path(_git(hybrid, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        lock = common / "hooksdaemon-mkplan.lock"
        spy = _verb_wrapper(tmp_path, "commit", f'echo 999999 > "{lock}"')

        result = _mkplan(hybrid, spy, "new-thing")

        assert result.returncode == 0, result.stderr
        assert lock.is_file(), "another runner's lock was deleted by our EXIT trap"

    def test_commit_failure_dies_and_names_the_plan(self, hybrid: Path, tmp_path: Path) -> None:
        spy = _verb_wrapper(tmp_path, "commit", "exit 1")

        result = _mkplan(hybrid, spy, "new-thing")

        assert result.returncode != 0
        assert "could not commit the new plan" in result.stderr

    def test_commit_failure_names_the_command_that_commits_plan_and_row_together(
        self, hybrid: Path, tmp_path: Path, cli: Path
    ) -> None:
        """Review r1 nit: the row is already written, so a later plan must not sweep it up alone."""
        spy = _verb_wrapper(tmp_path, "commit", "exit 1")
        result = _mkplan(hybrid, spy, "new-thing")
        assert result.returncode != 0
        retry = next(line for line in result.stderr.splitlines() if "plans commit" in line)
        assert "00209-new-thing" in retry and "README.md" in retry

        meta = hybrid / "untracked" / "plan-meta"
        retried = subprocess.run(
            [
                str(cli),
                "plans",
                "commit",
                "-m",
                "Plan 00209: create new-thing",
                str(meta / "00209-new-thing"),
                str(meta / "README.md"),
                "--project-root",
                str(hybrid),
            ],
            cwd=hybrid,
            env=_env(cli),
            check=False,
            capture_output=True,
            text=True,
            timeout=_SHELL_TIMEOUT,
        )
        assert retried.returncode == 0, retried.stderr
        assert _git(meta, "status", "--porcelain") == ""

    def test_an_index_it_cannot_add_to_fails_before_a_number_is_taken(
        self, hybrid: Path, cli: Path
    ) -> None:
        """Review r2: refuse while nothing exists yet, not after the folder is made."""
        mounted = subprocess.run(
            [str(cli), "plans", "mount", "--quiet", "--project-root", str(hybrid)],
            cwd=hybrid,
            env=_env(cli),
            check=True,
            capture_output=True,
            text=True,
            timeout=_SHELL_TIMEOUT,
        )
        assert mounted.returncode == 0
        meta = hybrid / "untracked" / "plan-meta"
        index = meta / "README.md"
        table = "| Plan | Status | Description |\n| ---- | ------ | ----------- |\n"
        index.write_text(index.read_text() + table + "| 00002 | Not Started | early |\n")
        _git(meta, "commit", "-q", "--no-verify", "-am", "a v3.79.0 table row")
        counter = _git(hybrid, "config", "--local", "--default", "", "hooksdaemon.latestPlanNumber")

        result = _mkplan(hybrid, cli, "new-thing")

        assert result.returncode != 0
        assert "table" in result.stderr
        assert not (meta / "00209-new-thing").exists()
        assert _git(meta, "status", "--porcelain") == ""
        after = _git(hybrid, "config", "--local", "--default", "", "hooksdaemon.latestPlanNumber")
        assert after == counter

    def test_push_failure_only_warns(self, hybrid: Path, tmp_path: Path) -> None:
        spy = _verb_wrapper(tmp_path, "push", "exit 1")

        result = _mkplan(hybrid, spy, "new-thing")

        assert result.returncode == 0, result.stderr
        assert "not pushed" in result.stderr
        assert _git(hybrid, "log", "-1", "--format=%s", "plans") == "Plan 00209: create new-thing"


class TestTreeModeUnchanged:
    def test_tree_storage_creates_a_real_folder_and_no_branch(
        self, tmp_path: Path, cli: Path
    ) -> None:
        repo = _make_repo(tmp_path / "tree", "tree")

        result = _mkplan(repo, cli, "plain")

        assert result.returncode == 0, result.stderr
        folder = repo / "CLAUDE" / "Plan" / "00209-plain"
        assert folder.is_dir()
        assert not folder.is_symlink()
        assert _git(repo, "branch", "--list", "plans") == ""
        assert not (repo / "untracked" / "plan-meta").exists()
        assert "plans branch" not in result.stderr

    def test_a_tree_project_never_starts_the_cli(self, tmp_path: Path) -> None:
        marker = tmp_path / "cli-was-run"
        spy = tmp_path / "spy-cli"
        spy.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
        spy.chmod(0o755)
        repo = _make_repo(tmp_path / "tree", "tree")

        result = _mkplan(repo, spy, "plain")

        assert result.returncode == 0, result.stderr
        assert not marker.exists()

    def test_a_broken_cli_does_not_stop_a_tree_project(self, tmp_path: Path) -> None:
        broken = tmp_path / "broken-cli"
        broken.write_text("#!/bin/sh\nexit 1\n")
        broken.chmod(0o755)
        repo = _make_repo(tmp_path / "tree", "tree")

        result = _mkplan(repo, broken, "plain")

        assert result.returncode == 0, result.stderr
        assert (repo / "CLAUDE" / "Plan" / "00209-plain").is_dir()

    def test_a_broken_cli_stops_a_hybrid_project(self, tmp_path: Path) -> None:
        broken = tmp_path / "broken-cli"
        broken.write_text("#!/bin/sh\nexit 1\n")
        broken.chmod(0o755)
        repo = _make_repo(tmp_path / "hybrid", "hybrid")

        result = _mkplan(repo, broken, "plain")

        assert result.returncode != 0
        assert "plans branch" in result.stderr
        assert not (repo / "CLAUDE" / "Plan" / "00209-plain").exists()

    def test_no_daemon_cli_means_tree_behaviour_for_a_tree_project(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path / "nocli", "tree")
        env = dict(os.environ)
        env.pop("MKPLAN_HOOKS_DAEMON", None)

        result = subprocess.run(
            [str(repo / "CLAUDE" / "Plan" / "mkplan.bash"), "plain"],
            capture_output=True,
            text=True,
            check=False,
            cwd=repo,
            env=env,
            timeout=_SHELL_TIMEOUT,
        )

        assert result.returncode == 0, result.stderr
        assert (repo / "CLAUDE" / "Plan" / "00209-plain").is_dir()


def _other_seat(tmp_path: Path, cli: Path) -> tuple[Path, Path]:
    """A hybrid project whose first seat made plan 00209 and pushed ``plans``; then a fresh clone.

    Returns the fresh clone (config says hybrid, ``plans mount`` never run) and the first seat.
    """
    first = _make_repo(tmp_path / "first", "hybrid")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
    _git(first, "remote", "add", "origin", str(origin))
    _git(first, "push", "--quiet", "origin", "main")
    assert _mkplan(first, cli, "from-first-seat").returncode == 0
    _git(first, "push", "--quiet", "origin", "plans")
    second = tmp_path / "second"
    _git(tmp_path, "clone", "--quiet", str(origin), str(second))
    _git(second, "config", "user.email", "mkplan-tester@test.invalid")
    _git(second, "config", "user.name", "Mkplan Tester")
    return second, first


class TestUnmountedHybridCheckout:
    """A checkout whose config says hybrid but which never ran ``plans mount``."""

    def test_create_mounts_on_demand_and_numbers_past_the_other_seats_plan(
        self, tmp_path: Path, cli: Path
    ) -> None:
        second, _ = _other_seat(tmp_path, cli)
        assert not (second / "untracked" / "plan-meta").exists()

        result = _mkplan(second, cli, "from-second-seat")

        assert result.returncode == 0, result.stderr
        assert (second / "CLAUDE" / "Plan" / "00210-from-second-seat").is_symlink()
        assert (second / "CLAUDE" / "Plan" / "00209-from-first-seat").is_symlink()
        assert "Traceback" not in result.stderr

    def test_journal_for_a_plan_on_plans_mounts_on_demand(self, tmp_path: Path, cli: Path) -> None:
        second, _ = _other_seat(tmp_path, cli)
        body = tmp_path / "body.txt"
        body.write_text("A note from the second seat.\n")

        result = _mkplan(second, cli, "--journal", "209", "finding", str(body))

        assert result.returncode == 0, result.stderr
        written = Path(result.stdout.strip())
        assert written.is_relative_to(second / "untracked" / "plan-meta" / "00209-from-first-seat")
        assert _git(second / "untracked" / "plan-meta", "status", "--porcelain") == ""

    def test_hybrid_config_with_no_daemon_cli_refuses_instead_of_writing_into_the_tree(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path / "nocli", "hybrid")
        env = dict(os.environ)
        env.pop("MKPLAN_HOOKS_DAEMON", None)

        result = subprocess.run(
            [str(repo / "CLAUDE" / "Plan" / "mkplan.bash"), "plain"],
            capture_output=True,
            text=True,
            check=False,
            cwd=repo,
            env=env,
            timeout=_SHELL_TIMEOUT,
        )

        assert result.returncode != 0
        assert "hooks-daemon" in result.stderr
        assert not (repo / "CLAUDE" / "Plan" / "00209-plain").exists()
        assert _git(repo, "config", "--local", _COUNTER_KEY) == "208"


def _linked_worktree_with_config(main: Path, storage: str) -> Path:
    """A linked worktree whose branch carries a config saying ``storage`` (main's may differ)."""
    linked = main.parent / "linked"
    _git(main, "worktree", "add", "--quiet", "-b", "other-branch", str(linked))
    config = linked / ".claude" / "hooks-daemon.yaml"
    config.write_text(f'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: {storage}\n')
    _git(linked, "config", "user.email", "mkplan-tester@test.invalid")
    _git(linked, "config", "user.name", "Mkplan Tester")
    _git(linked, "commit", "--quiet", "-am", "older config")
    return linked


class TestOneConfigSource:
    """The main checkout's config decides the storage for every worktree of the clone."""

    def test_a_worktree_with_an_older_tree_config_still_creates_on_plans(
        self, tmp_path: Path, cli: Path
    ) -> None:
        main = _make_repo(tmp_path / "main", "hybrid")
        linked = _linked_worktree_with_config(main, "tree")

        result = _mkplan(linked, cli, "from-linked")

        assert result.returncode == 0, result.stderr
        link = linked / "CLAUDE" / "Plan" / "00209-from-linked"
        assert link.is_symlink()
        assert (main / "untracked" / "plan-meta" / "00209-from-linked" / "PLAN.md").is_file()
        assert _git(linked, "status", "--porcelain") == ""

    def test_an_older_worktree_numbers_past_origin_plans(self, tmp_path: Path, cli: Path) -> None:
        second, _ = _other_seat(tmp_path, cli)
        linked = _linked_worktree_with_config(second, "tree")

        result = _mkplan(linked, cli, "past-origin")

        assert result.returncode == 0, result.stderr
        assert (linked / "CLAUDE" / "Plan" / "00210-past-origin").is_symlink()

    def test_a_worktree_saying_hybrid_follows_a_main_that_says_tree(
        self, tmp_path: Path, cli: Path
    ) -> None:
        main = _make_repo(tmp_path / "main", "tree")
        linked = _linked_worktree_with_config(main, "hybrid")

        result = _mkplan(linked, cli, "stays-in-tree")

        assert result.returncode == 0, result.stderr
        assert (linked / "CLAUDE" / "Plan" / "00209-stays-in-tree").is_dir()
        assert not (linked / "CLAUDE" / "Plan" / "00209-stays-in-tree").is_symlink()
        assert not (main / "untracked" / "plan-meta").exists()


class TestJournalOfATreePlanNeedsNoCli:
    def test_hybrid_config_without_a_cli_journals_a_tree_plan(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path / "nocli", "hybrid")
        old = repo / "CLAUDE" / "Plan" / "00100-old"
        old.mkdir()
        (old / "PLAN.md").write_text("# Plan 00100: old\n")
        body = tmp_path / "body.txt"
        body.write_text("A note.\n")
        env = dict(os.environ)
        env.pop("MKPLAN_HOOKS_DAEMON", None)

        result = subprocess.run(
            [
                str(repo / "CLAUDE" / "Plan" / "mkplan.bash"),
                "--journal",
                "100",
                "action",
                str(body),
            ],
            capture_output=True,
            text=True,
            check=False,
            cwd=repo,
            env=env,
            timeout=_SHELL_TIMEOUT,
        )

        assert result.returncode == 0, result.stderr
        assert any((old / "JOURNAL").rglob("*.md"))

    def test_a_mount_on_demand_says_why(self, tmp_path: Path, cli: Path) -> None:
        second, _ = _other_seat(tmp_path, cli)
        body = tmp_path / "body.txt"
        body.write_text("A note.\n")

        result = _mkplan(second, cli, "--journal", "209", "finding", str(body))

        assert result.returncode == 0, result.stderr
        assert "not in this checkout" in result.stderr
