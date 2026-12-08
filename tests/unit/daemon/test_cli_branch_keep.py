"""`hooks-daemon branch-keep` (Plan 00571 Phase 3): arguments, output and exit codes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import age_branch_reflog

from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_branch_keep


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "remote", "add", "origin", str(tmp_path / "none.git"))
    (tmp_path / "f").write_text("f")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "branch", "done")
    age_branch_reflog(tmp_path, "done")
    _git(tmp_path, "checkout", "-q", "-b", "open")
    (tmp_path / "g").write_text("g")
    _git(tmp_path, "add", "g")
    _git(tmp_path, "commit", "-q", "-m", "open work")
    _git(tmp_path, "checkout", "-q", "main")
    return tmp_path


def _run(project: Path, *argv: str) -> int:
    args = build_parser().parse_args(["--project-root", str(project), "branch-keep", *argv])
    args.project_root = project
    return cmd_branch_keep(args)


def test_keep_writes_note_and_reports_a_failed_push(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(project, "done", "--reason", "audit") == 0
    out = capsys.readouterr().out
    assert "Kept done" in out and "Retry: git push origin refs/notes/hooks-daemon/keep" in out
    assert "follows the name done: renaming the branch drops it" in out
    tip = _git(project, "rev-parse", "done")
    assert "Kept-Reason: audit" in _git(
        project, "notes", "--ref=refs/notes/hooks-daemon/keep", "show", tip
    )


def test_missing_reason_exits_one(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "done") == 1
    assert "reason" in capsys.readouterr().err


def test_unknown_branch_exits_one(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "nope", "--reason", "x") == 1
    assert "no branch" in capsys.readouterr().err


def test_unmerged_branch_exits_one_and_points_at_park(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(project, "open", "--reason", "x") == 1
    assert "branch-park" in capsys.readouterr().err


_LABELS = Path("untracked/branch-inventory/labels.json")


def _stale_labels(project: Path, names: list[str]) -> None:
    tip = _git(project, "rev-parse", "done")
    labels = {
        name: {"group": "merged", "stale": "true", "local_tip": tip, "remote_tip": None}
        for name in names
    }
    (project / _LABELS).parent.mkdir(parents=True, exist_ok=True)
    (project / _LABELS).write_text(json.dumps(labels), encoding="utf-8")


def _stale_names(project: Path) -> set[str]:
    labels = json.loads((project / _LABELS).read_text(encoding="utf-8"))
    return {name for name, label in labels.items() if label.get("stale")}


def test_keep_clears_the_stale_label_of_the_named_branch_only(project: Path) -> None:
    """Issue #487: a keep names its branch, so a same-tip sibling stays unkept and stale."""
    _git(project, "branch", "done-twin", "done")
    age_branch_reflog(project, "done-twin")
    _stale_labels(project, ["done", "done-twin"])

    assert _run(project, "done", "--reason", "audit") == 0

    assert _stale_names(project) == {"done-twin"}


def test_a_keep_does_not_keep_a_same_tip_sibling(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #487: the note records the branch, and the sibling has no keep to lift."""
    _git(project, "branch", "done-twin", "done")
    age_branch_reflog(project, "done-twin")
    assert _run(project, "done", "--reason", "audit") == 0
    tip = _git(project, "rev-parse", "done")
    body = _git(project, "notes", "--ref=refs/notes/hooks-daemon/keep", "show", tip)
    assert "Kept-Branch: done" in body
    capsys.readouterr()

    assert _run(project, "done-twin", "--lift", "--reason", "x") == 2


def test_a_same_reason_rekeep_still_clears_the_named_label(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The branch is kept, so the guard must agree even when the re-keep is refused."""
    assert _run(project, "done", "--reason", "w") == 0
    _stale_labels(project, ["done"])
    capsys.readouterr()

    assert _run(project, "done", "--reason", "w") == 2

    assert _stale_names(project) == set()


def test_same_reason_exits_two(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "done", "--reason", "w") == 0
    capsys.readouterr()
    assert _run(project, "done", "--reason", "w") == 2
    assert "new reason" in capsys.readouterr().err


def test_lift_unkeeps_and_reports(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "done", "--reason", "audit") == 0
    capsys.readouterr()
    assert _run(project, "done", "--lift", "--reason", "audit finished") == 0
    out = capsys.readouterr().out
    assert "Lifted the keep on done: audit finished" in out
    assert "Retry: git push origin refs/notes/hooks-daemon/keep" in out
    tip = _git(project, "rev-parse", "done")
    body = _git(project, "notes", "--ref=refs/notes/hooks-daemon/keep", "show", tip)
    assert "Unkept-Reason: audit finished" in body
    assert "Unkept-Branch: done" in body


def test_lift_works_on_an_unmerged_branch(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tip = _git(project, "rev-parse", "open")
    _git(
        project,
        "notes",
        "--ref=refs/notes/hooks-daemon/keep",
        "add",
        "-m",
        "Kept-Reason: old\nKept-By: t\nKept-At: 2026-01-01T00:00:00Z\n",
        tip,
    )
    assert _run(project, "open", "--lift", "--reason", "obsolete") == 0
    assert "Lifted the keep on open" in capsys.readouterr().out


def test_lift_of_unkept_branch_exits_two(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "done", "--lift", "--reason", "x") == 2
    assert "not kept" in capsys.readouterr().err


def test_lift_without_reason_exits_one(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "done", "--lift") == 1
    assert "reason" in capsys.readouterr().err


def test_lift_unknown_branch_exits_one(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "nope", "--lift", "--reason", "x") == 1
    assert "no branch" in capsys.readouterr().err
