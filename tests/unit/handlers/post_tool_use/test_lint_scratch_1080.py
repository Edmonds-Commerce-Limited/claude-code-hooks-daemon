"""Findings in a file of the scratch folder are shown and refuse nothing (GitHub #1080)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.handlers.post_tool_use import lint_on_edit
from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler

_BROKEN = "#!/usr/bin/env bash\nif true; then\n"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(lint_on_edit, "resolve_project_root", lambda *_a, **_k: tmp_path)
    return tmp_path


def _broken(root: Path, name: str) -> Path:
    script = root / name
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(_BROKEN)
    return script


def _written(root: Path, script: Path) -> BlockingResult:
    return LintOnEditHandler().handle(
        {
            "tool_name": "Write",
            "tool_input": {"file_path": str(script), "content": _BROKEN},
            "cwd": str(root),
        }
    )


def test_a_finding_in_scratch_is_shown_and_not_refused(root: Path) -> None:
    result = _written(root, _broken(root, "untracked/scratch/ttl-24h/1-x/job.sh"))
    said = "\n".join(result.context)
    assert result.decision is Decision.ALLOW
    assert "syntax error" in said
    assert "NOT denied" in said


@pytest.mark.parametrize(
    "name", ["src/job.sh", "untracked/job.sh", "docs/untracked/scratch/job.sh"]
)
def test_the_same_text_elsewhere_is_refused(root: Path, name: str) -> None:
    assert _written(root, _broken(root, name)).decision is Decision.DENY


def test_a_link_in_scratch_to_a_project_file_is_refused(root: Path) -> None:
    link = root / "untracked/scratch/job.sh"
    link.parent.mkdir(parents=True)
    link.symlink_to(_broken(root, "src/job.sh"))
    assert _written(root, link).decision is Decision.DENY


@pytest.mark.parametrize("as_folder", [True, False], ids=["clone", "linked worktree"])
def test_a_checkout_below_scratch_holds_project_files(root: Path, as_folder: bool) -> None:
    checkout = root / "untracked/scratch/ttl-24h/1-x/tree"
    script = _broken(root, "untracked/scratch/ttl-24h/1-x/tree/src/job.sh")
    marker = checkout / ".git"
    if as_folder:
        marker.mkdir()
    else:
        marker.write_text("gitdir: /elsewhere\n")
    assert _written(root, script).decision is Decision.DENY


def test_the_checkout_that_holds_the_scratch_folder_does_not_count(root: Path) -> None:
    (root / ".git").mkdir()
    script = _broken(root, "untracked/scratch/ttl-24h/1-x/job.sh")
    assert _written(root, script).decision is Decision.ALLOW


def test_a_finding_in_scratch_hides_no_refusal_of_another_file(root: Path) -> None:
    scratch = _broken(root, "untracked/scratch/a.sh")
    source = _broken(root, "src/b.sh")
    result = LintOnEditHandler().handle(
        {
            "tool_name": "Bash",
            "tool_input": {"command": f"cat x > {scratch} && cat x > {source}"},
            "cwd": str(root),
        }
    )
    assert result.decision is Decision.DENY
    assert "b.sh" in (result.reason or "")
