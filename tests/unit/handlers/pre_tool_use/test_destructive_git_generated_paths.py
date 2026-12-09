"""A per-file discard of a project-declared generated file loses nothing (GitHub #465).

A framework rewrites a tracked file on every debug run. `git restore <file>` and
`git checkout -- <file>` of exactly such a file are allowed when the project lists it in the
`generated_paths` option; every other file, glob, directory and multi-path form stays denied.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_IDENTITY = (
    "-c",
    "user.name=T",
    "-c",
    "user.email=t@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, check=True)


_FILES = (
    "config/ref.md",
    "config/other.md",
    "src/a.py",
    "src/ref.md",
    "CLAUDE.md",
    "docs/config/x.py",
    "untracked/scratch/n.md",
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Tracked generated `config/ref.md`, hand-written `src/a.py`, and `untracked/scratch/n.md`."""
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-b", "main", str(root))
    for name in _FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("committed\n")
        _git(root, "add", "-f", name)
    _git(root, "commit", "-m", "base")
    for name in _FILES:
        (root / name).write_text("locally changed\n")
    return root


def _handler(generated: Any) -> DestructiveGitHandler:
    handler = DestructiveGitHandler()
    handler._generated_paths = generated
    return handler


def _decision(handler: DestructiveGitHandler, command: str, cwd: Path) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    assert handler.matches(hook_input) is True
    return handler.handle(hook_input).decision


class TestRestoreOfGeneratedFile:
    def test_declared_file_is_allowed(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.ALLOW

    def test_glob_declaration_is_allowed(self, repo: Path) -> None:
        handler = _handler(["config/*.md"])
        assert (
            _decision(handler, "git restore config/ref.md config/other.md", repo) == Decision.ALLOW
        )

    def test_undeclared_file_stays_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git restore src/a.py", repo) == Decision.DENY

    def test_one_undeclared_among_several_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        cmd = "git restore config/ref.md src/a.py"
        assert _decision(handler, cmd, repo) == Decision.DENY

    def test_no_declaration_is_denied(self, repo: Path) -> None:
        assert _decision(_handler([]), "git restore config/ref.md", repo) == Decision.DENY

    def test_directory_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/*"])
        assert _decision(handler, "git restore config", repo) == Decision.DENY

    def test_glob_operand_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/*"])
        assert _decision(handler, "git restore 'config/*.md'", repo) == Decision.DENY

    def test_scratch_notes_are_never_generated(self, repo: Path) -> None:
        handler = _handler(["untracked/*"])
        assert _decision(handler, "git restore untracked/scratch/n.md", repo) == Decision.DENY

    def test_staged_restore_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        cmd = "git restore --source=HEAD~1 config/ref.md"
        assert _decision(handler, cmd, repo) == Decision.DENY


class TestCheckoutDashDashOfGeneratedFile:
    def test_declared_file_is_allowed(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git checkout -- config/ref.md", repo) == Decision.ALLOW

    def test_undeclared_file_stays_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git checkout -- src/a.py", repo) == Decision.DENY

    def test_no_declaration_is_denied(self, repo: Path) -> None:
        assert _decision(_handler([]), "git checkout -- config/ref.md", repo) == Decision.DENY

    def test_directory_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/*"])
        assert _decision(handler, "git checkout -- config", repo) == Decision.DENY

    def test_dot_is_denied(self, repo: Path) -> None:
        handler = _handler(["*"])
        assert _decision(handler, "git checkout -- .", repo) == Decision.DENY

    def test_chained_command_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        cmd = "git checkout -- config/ref.md && git checkout -- src/a.py"
        assert _decision(handler, cmd, repo) == Decision.DENY

    def test_untracked_declared_file_is_denied(self, repo: Path) -> None:
        (repo / "config" / "new.md").write_text("x\n")
        handler = _handler(["config/*.md"])
        assert _decision(handler, "git checkout -- config/new.md", repo) == Decision.DENY


class TestConfigHandling:
    def test_string_option_is_not_iterated_per_character(self, repo: Path) -> None:
        handler = _handler("config/*.md")
        assert _decision(handler, "git checkout -- src/a.py", repo) == Decision.DENY
        assert _decision(handler, "git checkout -- config/ref.md", repo) == Decision.DENY

    def test_non_string_entry_turns_the_allowance_off(self, repo: Path) -> None:
        handler = _handler(["config/ref.md", 7])
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.DENY

    def test_malformed_option_logs_a_warning(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        handler = _handler("config/*.md")
        _decision(handler, "git restore config/ref.md", repo)
        assert "generated_paths ignored" in caplog.text

    def test_validate_options_reports_a_string(self) -> None:
        assert "generated_paths" in DestructiveGitHandler.validate_options(
            {"generated_paths": "config/*.md"}
        )

    @pytest.mark.parametrize("pattern", ["*", "**", "**/*", "/*", "*/", "?"])
    def test_match_all_pattern_is_refused(self, repo: Path, pattern: str) -> None:
        handler = _handler([pattern])
        assert _decision(handler, "git checkout -- src/a.py", repo) == Decision.DENY
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.DENY

    def test_bare_name_does_not_match_a_nested_file(self, repo: Path) -> None:
        handler = _handler(["ref.md"])
        assert _decision(handler, "git restore src/ref.md", repo) == Decision.DENY

    def test_bare_directory_name_does_not_match_a_nested_directory(self, repo: Path) -> None:
        handler = _handler(["config"])
        assert _decision(handler, "git checkout -- docs/config/x.py", repo) == Decision.DENY

    def test_root_level_wildcard_stays_in_the_root(self, repo: Path) -> None:
        handler = _handler(["*.md"])
        assert _decision(handler, "git restore src/ref.md", repo) == Decision.DENY
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.DENY

    def test_star_does_not_cross_a_slash(self, repo: Path) -> None:
        handler = _handler(["c*/x.py"])
        assert _decision(handler, "git restore docs/config/x.py", repo) == Decision.DENY

    def test_trailing_recursive_segment_covers_the_directory_only(self, repo: Path) -> None:
        handler = _handler(["config/**"])
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.ALLOW
        assert _decision(handler, "git restore docs/config/x.py", repo) == Decision.DENY

    def test_leading_slash_anchors_to_the_root(self, repo: Path) -> None:
        handler = _handler(["/config/ref.md"])
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.ALLOW

    @pytest.mark.parametrize("pattern", ["../x", "a/./b", "**/a.md", "a//b"])
    def test_unclean_pattern_turns_the_allowance_off(self, repo: Path, pattern: str) -> None:
        handler = _handler([pattern, "config/ref.md"])
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.DENY


class TestPatternsRootedInALiteralName:
    @pytest.mark.parametrize(
        "pattern", ["[!.]*/**", "[a-z]*/**", "c*/ref.md", "?onfig/ref.md", "*.md"]
    )
    def test_glob_in_the_first_segment_turns_the_allowance_off(
        self, repo: Path, pattern: str
    ) -> None:
        handler = _handler([pattern])
        assert _decision(handler, "git checkout -- src/a.py", repo) == Decision.DENY
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.DENY

    def test_glob_in_the_first_segment_logs_a_warning(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _decision(_handler(["[a-z]*/**"]), "git restore config/ref.md", repo)
        assert "literal directory or file name" in caplog.text

    def test_a_literal_directory_with_a_glob_below_it_still_works(self, repo: Path) -> None:
        generated = repo / "docs" / "generated"
        generated.mkdir(parents=True)
        (generated / "ref.md").write_text("committed\n")
        _git(repo, "add", "-f", "docs/generated/ref.md")
        _git(repo, "commit", "-m", "generated")
        (generated / "ref.md").write_text("regenerated\n")
        handler = _handler(["docs/generated/*.md"])
        assert _decision(handler, "git restore docs/generated/ref.md", repo) == Decision.ALLOW
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.DENY
