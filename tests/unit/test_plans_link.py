"""The code-commit link to the plans branch (Plan 00649, Task 2.4).

A ``commit-msg`` hook stamps two trailers on every code commit in hybrid
storage: ``Plan-Commit`` (the local plans tip) and, on a branch named
``plan-NNNNN-*``, ``Plan-Number``. ``plan-state`` reads them back. Real git in
scratch repositories; DESIGN.md "Link mechanism" and trials T2b to T2h.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon import plans_link, plans_meta
from claude_code_hooks_daemon.config.models import PlanWorkflowConfig
from claude_code_hooks_daemon.plans_link import (
    PlanState,
    plan_state,
    publish_stamped_plans,
    stamp_message,
)
from claude_code_hooks_daemon.plans_meta import PlansError, PlansMeta, commit_plans, mount
from tests.support.git_fixtures import git_setup_timeout

_IDENTITY = ("user.email", "plans-tester@test.invalid"), ("user.name", "Plans Tester")


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=git_setup_timeout(),
    )


def _project(root: Path, storage: str = "hybrid") -> PlansMeta:
    root.mkdir(parents=True)
    _git(root, "init", "--quiet", "-b", "main")
    for key, value in _IDENTITY:
        _git(root, "config", key, value)
    (root / ".gitignore").write_text("/untracked/\n")
    (root / "code.txt").write_text("v1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")
    return PlansMeta.from_config(root, PlanWorkflowConfig.model_validate({"storage": storage}))


def _plan(meta: PlansMeta, folder: str, status: str = "Not Started") -> Path:
    plan = meta.worktree / folder
    plan.mkdir(exist_ok=True)
    path = plan / "PLAN.md"
    path.write_text(f"# Plan {folder[:5]}: x\n\n**Status**: {status}\n")
    plans_meta.add_index_row(meta, folder)
    commit_plans(meta, [path, meta.worktree / plans_meta.INDEX_NAME], f"plan {folder}")
    return path


@pytest.fixture
def meta(tmp_path: Path) -> PlansMeta:
    result = _project(tmp_path / "proj")
    mount(result)
    return result


def _trailers(message: str) -> dict[str, str]:
    lines = message.strip().splitlines()
    return {
        key.strip(): value.strip()
        for key, _, value in (line.partition(":") for line in lines if ": " in line)
    }


def _plans_tip(meta: PlansMeta) -> str:
    return _git(meta.project_root, "rev-parse", "plans").stdout.strip()


class TestStamp:
    def test_stamps_the_plans_tip(self, meta: PlansMeta, tmp_path: Path) -> None:
        message = tmp_path / "msg"
        message.write_text("Change the code\n")
        stamp_message(meta, message)
        assert _trailers(message.read_text())["Plan-Commit"] == _plans_tip(meta)
        assert "Plan-Number" not in message.read_text()

    def test_a_plan_branch_also_gets_its_plan_number(self, meta: PlansMeta, tmp_path: Path) -> None:
        _git(meta.project_root, "checkout", "--quiet", "-b", "plan-00702-widget")
        message = tmp_path / "msg"
        message.write_text("Build the widget\n")
        stamp_message(meta, message)
        assert _trailers(message.read_text())["Plan-Number"] == "00702"

    def test_restamping_keeps_the_first_stamp(self, meta: PlansMeta, tmp_path: Path) -> None:
        """A reword or amend reruns the hook; the link it made first must survive."""
        message = tmp_path / "msg"
        message.write_text("Change\n")
        stamp_message(meta, message)
        first = _plans_tip(meta)
        _plan(meta, "00700-later")
        stamp_message(meta, message)
        text = message.read_text()
        assert text.count("Plan-Commit:") == 1
        assert _trailers(text)["Plan-Commit"] == first

    @pytest.mark.parametrize(
        "aborted",
        [
            "",
            "\n\n",
            "# Please enter the commit message.\n#\n# On branch main\n",
            "\n# ------------------------ >8 ------------------------\n"
            "# Do not modify or remove the line above.\ndiff --git a/x b/x\n+added\n",
        ],
        ids=["empty", "blank", "comments-only", "verbose-diff-below-scissors"],
    )
    def test_an_aborted_message_is_left_empty(
        self, meta: PlansMeta, tmp_path: Path, aborted: str
    ) -> None:
        """git aborts an empty message only AFTER commit-msg; a trailer would commit it."""
        message = tmp_path / "msg"
        message.write_text(aborted)
        stamp_message(meta, message)
        assert message.read_text() == aborted

    def test_existing_trailers_stay_in_one_block(self, meta: PlansMeta, tmp_path: Path) -> None:
        message = tmp_path / "msg"
        message.write_text("Change\n\nCo-Authored-By: Someone <s@test.invalid>\n")
        stamp_message(meta, message)
        block = message.read_text().strip().split("\n\n")[-1]
        assert "Co-Authored-By:" in block
        assert "Plan-Commit:" in block

    def test_uncommitted_plan_work_warns_and_still_stamps(
        self, meta: PlansMeta, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = _plan(meta, "00703-wip")
        _git(meta.project_root, "checkout", "--quiet", "-b", "plan-00703-wip")
        path.write_text(path.read_text() + "\nedited, not committed\n")
        message = tmp_path / "msg"
        message.write_text("Change\n")
        stamp_message(meta, message)
        assert "plans commit" in capsys.readouterr().err
        assert _trailers(message.read_text())["Plan-Commit"] == _plans_tip(meta)

    def test_tree_storage_leaves_the_message_alone(self, tmp_path: Path) -> None:
        tree_meta = _project(tmp_path / "tree", storage="tree")
        message = tmp_path / "msg"
        message.write_text("Change\n")
        stamp_message(tree_meta, message)
        assert message.read_text() == "Change\n"

    def test_a_merge_message_is_stamped_too(self, meta: PlansMeta, tmp_path: Path) -> None:
        message = tmp_path / "msg"
        message.write_text("Merge branch 'x'\n\n# Conflicts:\n#\tcode.txt\n")
        stamp_message(meta, message)
        assert "Plan-Commit:" in message.read_text()


class TestHook:
    def test_mount_installs_a_commit_msg_hook_that_stamps(self, meta: PlansMeta) -> None:
        hook = meta.project_root / ".git" / "hooks" / "commit-msg"
        assert hook.is_file()
        assert "plans stamp" in hook.read_text()

    def test_the_hook_chains_an_existing_commit_msg_hook(self, tmp_path: Path) -> None:
        project = _project(tmp_path / "chained")
        existing = project.project_root / ".git" / "hooks" / "commit-msg"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_text("#!/bin/sh\nexit 0\n")
        mount(project)
        chained = existing.parent / "commit-msg.local"
        assert chained.read_text() == "#!/bin/sh\nexit 0\n"
        assert "plans stamp" in existing.read_text()


def _launcher(meta: PlansMeta) -> None:
    """A ``bin/hooks-daemon`` in the project that runs the code under test.

    The hook's CLI reads storage from the project's config file, not from the
    in-memory ``PlansMeta`` the other tests use, so the file is written too.
    """
    config = meta.project_root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(exist_ok=True)
    config.write_text('version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: hybrid\n')
    launcher = meta.project_root / "bin" / "hooks-daemon"
    launcher.parent.mkdir(exist_ok=True)
    # git runs the hook in the scratch repository, so the package under test is
    # named by an absolute path: a relative PYTHONPATH (or an editable install of
    # another checkout) would run some other copy of the daemon.
    source = Path(plans_meta.__file__).resolve().parents[1]
    launcher.write_text(
        f'#!/bin/sh\nPYTHONPATH="{source}" exec "{sys.executable}" '
        '-m claude_code_hooks_daemon.daemon.cli "$@"\n'
    )
    launcher.chmod(0o755)


def _head_message(meta: PlansMeta) -> str:
    return _git(meta.project_root, "log", "-1", "--format=%B").stdout


class TestHookRunsInRealCommits:
    """The installed hook text, run by git itself rather than read as a string."""

    def test_a_commit_is_stamped(self, meta: PlansMeta) -> None:
        _launcher(meta)
        _git(meta.project_root, "commit", "--quiet", "--allow-empty", "-m", "Real commit")
        assert _trailers(_head_message(meta))["Plan-Commit"] == _plans_tip(meta)

    def test_an_aborted_commit_stays_aborted(self, meta: PlansMeta) -> None:
        _launcher(meta)
        before = _git(meta.project_root, "rev-parse", "HEAD").stdout
        result = _git(
            meta.project_root, "commit", "--quiet", "--allow-empty", "-m", "", check=False
        )
        assert result.returncode != 0
        assert _git(meta.project_root, "rev-parse", "HEAD").stdout == before

    def test_a_refusing_chained_hook_refuses_the_commit(self, tmp_path: Path) -> None:
        project = _project(tmp_path / "refusing")
        hooks = project.project_root / ".git" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "commit-msg").write_text("#!/bin/sh\necho no >&2\nexit 3\n")
        (hooks / "commit-msg").chmod(0o755)
        mount(project)
        _launcher(project)
        before = _git(project.project_root, "rev-parse", "HEAD").stdout
        result = _git(
            project.project_root, "commit", "--quiet", "--allow-empty", "-m", "x", check=False
        )
        assert result.returncode != 0
        assert _git(project.project_root, "rev-parse", "HEAD").stdout == before

    def test_with_no_launcher_the_commit_goes_ahead_unstamped(self, meta: PlansMeta) -> None:
        _git(meta.project_root, "commit", "--quiet", "--allow-empty", "-m", "No daemon")
        assert "Plan-Commit" not in _head_message(meta)


_ZERO = "0" * 40


def _with_origin(meta: PlansMeta, tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
    _git(meta.project_root, "remote", "add", "origin", str(origin))
    _git(meta.project_root, "push", "--quiet", "-u", "origin", "main")
    return origin


def _stamped_code_commit(meta: PlansMeta, tmp_path: Path, text: str) -> str:
    message = tmp_path / f"msg-{text}"
    message.write_text(f"{text}\n")
    stamp_message(meta, message)
    (meta.project_root / "code.txt").write_text(f"{text}\n")
    _git(meta.project_root, "commit", "--quiet", "-a", "-F", str(message))
    return _git(meta.project_root, "rev-parse", "HEAD").stdout.strip()


def _push_line(meta: PlansMeta, local_sha: str) -> str:
    remote_sha = _git(meta.project_root, "rev-parse", "origin/main").stdout.strip()
    return f"refs/heads/main {local_sha} refs/heads/main {remote_sha}"


class TestPublishBeforeCodePush:
    """A code push publishes the plans commits its trailers name first (DESIGN, Reachability)."""

    def test_unpushed_plans_commits_are_pushed_first(self, meta: PlansMeta, tmp_path: Path) -> None:
        origin = _with_origin(meta, tmp_path)
        _plan(meta, "00720-pushed-first")
        head = _stamped_code_commit(meta, tmp_path, "uses 720")

        note = publish_stamped_plans(meta, [_push_line(meta, head)])

        assert note is not None and "pushed" in note
        on_origin = _git(origin, "rev-parse", "plans").stdout.strip()
        assert on_origin == _plans_tip(meta)

    def test_nothing_is_pushed_when_every_stamp_is_published(
        self, meta: PlansMeta, tmp_path: Path
    ) -> None:
        _with_origin(meta, tmp_path)
        _plan(meta, "00721-already")
        plans_meta.push_plans(meta)
        head = _stamped_code_commit(meta, tmp_path, "uses 721")
        assert publish_stamped_plans(meta, [_push_line(meta, head)]) is None

    def test_an_unstamped_push_does_nothing(self, meta: PlansMeta, tmp_path: Path) -> None:
        origin = _with_origin(meta, tmp_path)
        (meta.project_root / "code.txt").write_text("plain\n")
        _git(meta.project_root, "commit", "--quiet", "-a", "-m", "plain")
        head = _git(meta.project_root, "rev-parse", "HEAD").stdout.strip()
        assert publish_stamped_plans(meta, [_push_line(meta, head)]) is None
        assert _git(origin, "rev-parse", "--verify", "--quiet", "plans", check=False).returncode

    def test_a_push_of_the_plans_branch_itself_is_skipped(
        self, meta: PlansMeta, tmp_path: Path
    ) -> None:
        _with_origin(meta, tmp_path)
        line = f"refs/heads/plans {_plans_tip(meta)} refs/heads/plans {_ZERO}"
        assert publish_stamped_plans(meta, [line]) is None

    def test_a_branch_delete_is_skipped(self, meta: PlansMeta, tmp_path: Path) -> None:
        _with_origin(meta, tmp_path)
        line = f"(delete) {_ZERO} refs/heads/gone {_plans_tip(meta)}"
        assert publish_stamped_plans(meta, [line]) is None

    def test_a_failed_plans_push_warns_and_never_raises(
        self, meta: PlansMeta, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _with_origin(meta, tmp_path)
        _plan(meta, "00722-offline")
        head = _stamped_code_commit(meta, tmp_path, "uses 722")

        def offline(_meta: PlansMeta) -> None:
            raise PlansError("network down")

        monkeypatch.setattr("claude_code_hooks_daemon.plans_link.push_plans", offline)
        note = publish_stamped_plans(meta, [_push_line(meta, head)])
        assert note is not None and "network down" in note

    def test_a_long_push_costs_a_fixed_number_of_git_calls(
        self, meta: PlansMeta, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The git calls do not grow with the number of commits pushed."""
        _with_origin(meta, tmp_path)
        plans_meta.push_plans(meta)
        heads = [_stamped_code_commit(meta, tmp_path, f"commit {index}") for index in range(12)]
        head = heads[-1]
        calls: list[tuple[str, ...]] = []
        real = plans_link.run_git

        def counting(cwd: Path, *args: str, **kwargs: Any) -> Any:
            calls.append(args)
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(plans_link, "run_git", counting)
        assert publish_stamped_plans(meta, [_push_line(meta, head)]) is None
        assert len(calls) <= 6, calls

    def test_tree_storage_does_nothing(self, tmp_path: Path) -> None:
        tree_meta = _project(tmp_path / "tree", storage="tree")
        assert publish_stamped_plans(tree_meta, [f"refs/heads/main {_ZERO} x {_ZERO}"]) is None


class TestPlanState:
    def test_reads_the_plan_at_the_stamped_commit(self, meta: PlansMeta, tmp_path: Path) -> None:
        path = _plan(meta, "00704-reader")
        _git(meta.project_root, "checkout", "--quiet", "-b", "plan-00704-reader")
        message = tmp_path / "msg"
        message.write_text("Work on 704\n")
        stamp_message(meta, message)
        (meta.project_root / "code.txt").write_text("v2\n")
        _git(meta.project_root, "commit", "--quiet", "-a", "-F", str(message))
        path.write_text(path.read_text().replace("Not Started", "In Progress"))
        commit_plans(meta, [path], "704 later")

        state = plan_state(meta, "HEAD")

        assert isinstance(state, PlanState)
        assert state.plan_number == 704
        assert state.plan_commit == _git(meta.project_root, "rev-parse", "plans~1").stdout.strip()
        assert "**Status**: Not Started" in state.plan_text

    def test_an_explicit_number_overrides_the_trailer(
        self, meta: PlansMeta, tmp_path: Path
    ) -> None:
        _plan(meta, "00705-other")
        message = tmp_path / "msg"
        message.write_text("Change\n")
        stamp_message(meta, message)
        _git(meta.project_root, "commit", "--quiet", "--allow-empty", "-F", str(message))
        assert plan_state(meta, "HEAD", 705).plan_number == 705

    def test_an_archived_plan_is_found(self, meta: PlansMeta, tmp_path: Path) -> None:
        _plan(meta, "00706-done")
        _git(meta.worktree, "mv", "00706-done", "Completed/00706-done")
        _git(meta.worktree, "commit", "--quiet", "-m", "archive 706")
        message = tmp_path / "msg"
        message.write_text("Change\n")
        stamp_message(meta, message)
        _git(meta.project_root, "commit", "--quiet", "--allow-empty", "-F", str(message))
        assert "# Plan 00706" in plan_state(meta, "HEAD", 706).plan_text

    def test_an_unstamped_commit_is_reported(self, meta: PlansMeta) -> None:
        with pytest.raises(PlansError, match="no Plan-Commit"):
            plan_state(meta, "HEAD")

    def test_a_stamped_commit_with_no_number_needs_one(
        self, meta: PlansMeta, tmp_path: Path
    ) -> None:
        message = tmp_path / "msg"
        message.write_text("Change\n")
        stamp_message(meta, message)
        _git(meta.project_root, "commit", "--quiet", "--allow-empty", "-F", str(message))
        with pytest.raises(PlansError, match="name the plan"):
            plan_state(meta, "HEAD")

    def test_lists_the_plans_commits_since_the_parents_stamp(
        self, meta: PlansMeta, tmp_path: Path
    ) -> None:
        for name in ("first", "second"):
            message = tmp_path / f"msg-{name}"
            message.write_text(f"{name}\n")
            stamp_message(meta, message)
            _git(meta.project_root, "commit", "--quiet", "--allow-empty", "-F", str(message))
            _plan(meta, f"0071{len(name)}-{name}")
        message = tmp_path / "msg-third"
        message.write_text("third\n")
        stamp_message(meta, message)
        _git(meta.project_root, "commit", "--quiet", "--allow-empty", "-F", str(message))

        state = plan_state(meta, "HEAD", 715)

        assert len(state.plans_commits_since_parent) == 1
