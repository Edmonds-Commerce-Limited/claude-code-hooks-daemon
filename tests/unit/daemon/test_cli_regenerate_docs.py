"""Tests for the `regenerate-docs` CLI command (cmd_regenerate_docs).

The command force-regenerates BOTH generated-doc artifacts in one shot:

1. ``.claude/HOOKS-DAEMON.md`` — via the same DocsGenerator path as ``generate-docs``.
2. The ``<hooksdaemon>`` guidance block inside the project ``CLAUDE.md`` — via the same
   ClaudeMdInjector path the daemon runs at startup.

This is the explicit, no-restart way to canonicalise both artifacts — useful when
resolving a git merge conflict that left stale or conflict-marked generated content.
"""

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.cli import cmd_init_config, cmd_regenerate_docs


def _init_git_repo(path: Path) -> None:
    """Init a git repo with a remote origin (ProjectContext FAIL-FASTs without one)."""
    subprocess.run(["git", "init"], cwd=path, capture_output=True, check=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.com/acme/demo-project.git"],
        cwd=path,
        capture_output=True,
        check=True,
    )


def _scaffold_project(tmp_path: Path) -> Path:
    """Create a git-backed project with a full hooks-daemon.yaml and return its root."""
    _init_git_repo(tmp_path)
    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    (claude_dir / "hooks-daemon").mkdir()

    init_args = argparse.Namespace(project_root=tmp_path, minimal=False, force=False)
    assert cmd_init_config(init_args) == 0
    assert (claude_dir / "hooks-daemon.yaml").exists()
    return tmp_path


def _single_branch_project(tmp_path: Path) -> Path:
    """A scaffolded project in ``single-branch`` mode, where its home branch takes the write.

    The scaffold leaves HEAD on the home branch, and in the default feature-branch
    mode the command refuses there.
    """
    project = _scaffold_project(tmp_path)
    config = project / ".claude" / "hooks-daemon.yaml"
    config.write_text(config.read_text() + "\nbranches:\n  mode: single-branch\n", encoding="utf-8")
    return project


def _regen_args(project_root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=project_root,
        include_disabled=False,
        output=None,
    )


class TestCmdRegenerateDocs:
    """Behaviour of the regenerate-docs command."""

    def test_writes_hooks_daemon_md(self, tmp_path: Path) -> None:
        """Regenerates .claude/HOOKS-DAEMON.md from live config + handler metadata."""
        project = _single_branch_project(tmp_path)

        result = cmd_regenerate_docs(_regen_args(project))

        assert result == 0
        hooks_doc = project / ".claude" / "HOOKS-DAEMON.md"
        assert hooks_doc.exists()
        assert "Hooks Daemon" in hooks_doc.read_text()

    def test_injects_hooksdaemon_block_into_claude_md(self, tmp_path: Path) -> None:
        """Regenerates the <hooksdaemon> block, preserving surrounding user content."""
        project = _single_branch_project(tmp_path)
        claude_md = project / "CLAUDE.md"
        user_content = "# My Project\n\nImportant user instructions that must survive.\n"
        claude_md.write_text(user_content)

        result = cmd_regenerate_docs(_regen_args(project))

        assert result == 0
        updated = claude_md.read_text()
        assert "<hooksdaemon>" in updated
        assert "</hooksdaemon>" in updated
        # User content outside the block is preserved.
        assert "Important user instructions that must survive." in updated

    def test_force_replaces_stale_or_conflicted_block(self, tmp_path: Path) -> None:
        """A pre-existing (stale/conflict-marked) block is fully replaced — exactly one remains.

        Models the git-merge-conflict recovery use case: the generated block is left in a
        broken state and must be force-regenerated to the canonical form.
        """
        project = _single_branch_project(tmp_path)
        claude_md = project / "CLAUDE.md"
        stale = (
            "# My Project\n\n"
            "<hooksdaemon>\n"
            "<<<<<<< HEAD\n"
            "## Stale guidance from branch A\n"
            "=======\n"
            "## Stale guidance from branch B\n"
            ">>>>>>> other\n"
            "</hooksdaemon>\n\n"
            "Trailing user content.\n"
        )
        claude_md.write_text(stale)

        result = cmd_regenerate_docs(_regen_args(project))

        assert result == 0
        updated = claude_md.read_text()
        # Conflict markers and stale headings are gone.
        assert "<<<<<<<" not in updated
        assert "Stale guidance from branch A" not in updated
        assert "Stale guidance from branch B" not in updated
        # Exactly one regenerated block, user content intact.
        assert updated.count("<hooksdaemon>") == 1
        assert updated.count("</hooksdaemon>") == 1
        assert "Trailing user content." in updated

    def test_missing_config_returns_one(self, tmp_path: Path) -> None:
        """With no hooks-daemon.yaml present, the command fails cleanly (exit 1)."""
        (tmp_path / ".claude").mkdir()

        result = cmd_regenerate_docs(_regen_args(tmp_path))

        assert result == 1


class TestRegenerateDocsInALinkedWorktree:
    def test_the_explicit_command_writes_the_block_in_a_worktree(self, tmp_path: Path) -> None:
        """Startup skips a linked worktree; the explicit command must not.

        The skip exists so a worktree's branch does not carry a generated
        block that conflicts with main's on merge. Someone running
        ``regenerate-docs`` there has asked for exactly that write — it is
        the documented way to recover a conflict-marked block.
        """
        main = tmp_path / "main"
        main.mkdir()
        project = _scaffold_project(main)
        subprocess.run(
            ["git", "config", "user.email", "test@test.com"],
            cwd=project,
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test"], cwd=project, capture_output=True, check=True
        )
        subprocess.run(["git", "add", "-A"], cwd=project, capture_output=True, check=True)
        subprocess.run(
            ["git", "commit", "-m", "seed"], cwd=project, capture_output=True, check=True
        )
        linked = tmp_path / "linked"
        subprocess.run(
            ["git", "worktree", "add", str(linked), "-b", "worktree-x"],
            cwd=project,
            capture_output=True,
            check=True,
        )
        # An empty directory is not tracked, so the worktree has to recreate it.
        (linked / ".claude" / "hooks-daemon").mkdir()
        (linked / "CLAUDE.md").write_text("# My Project\n")

        assert cmd_regenerate_docs(_regen_args(linked)) == 0

        assert "<hooksdaemon>" in (linked / "CLAUDE.md").read_text()


class TestRegenerateDocsRefusesOnAHomeBranchInFeatureBranchMode:
    """In feature-branch mode nothing is written on a home branch; the daemon never commits."""

    def _on_home(self, tmp_path: Path) -> Path:
        project = _scaffold_project(tmp_path)
        subprocess.run(
            ["git", "symbolic-ref", "HEAD", "refs/heads/main"],
            cwd=project,
            capture_output=True,
            check=True,
        )
        return project

    def test_refuses_with_a_non_zero_exit_and_writes_nothing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = self._on_home(tmp_path)
        hooks_doc = project / ".claude" / "HOOKS-DAEMON.md"
        hooks_doc.unlink(missing_ok=True)

        assert cmd_regenerate_docs(_regen_args(project)) == 1

        assert "work branch" in capsys.readouterr().err
        assert not (project / "CLAUDE.md").exists()
        assert not hooks_doc.exists()

    def test_off_a_home_branch_it_still_writes(self, tmp_path: Path) -> None:
        project = self._on_home(tmp_path)
        commit = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q"]
        for args in (
            [*commit, "--allow-empty", "-m", "seed"],
            ["git", "checkout", "-q", "-b", "feature-x"],
        ):
            subprocess.run(args, cwd=project, capture_output=True, check=True)
        assert cmd_regenerate_docs(_regen_args(project)) == 0
        assert "<hooksdaemon>" in (project / "CLAUDE.md").read_text()
