"""Which sub-agent dispatches can create a branch (Plan 00665 G9a)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core.dispatch_write_capability import dispatch_may_create_branch


def _dispatch(**tool_input: Any) -> dict[str, Any]:
    return {"tool_name": "Agent", "tool_input": tool_input}


def _agent(root: Path, name: str, front: str) -> None:
    folder = root / ".claude" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text(f"---\nname: {name}\n{front}\n---\nbody\n")


class TestDispatchMayCreateBranch:
    def test_isolated_dispatch_always_counts(self, tmp_path: Path) -> None:
        _agent(tmp_path, "ro", "tools: Read, Grep")
        hook = _dispatch(subagent_type="ro", isolation="worktree")
        assert dispatch_may_create_branch(hook, tmp_path) is True

    def test_builtin_claude_code_guide_is_exempt(self, tmp_path: Path) -> None:
        hook = _dispatch(subagent_type="claude-code-guide")
        assert dispatch_may_create_branch(hook, tmp_path) is False

    @pytest.mark.parametrize("kind", ["Explore", "Plan"])
    def test_builtins_with_bash_count(self, tmp_path: Path, kind: str) -> None:
        assert dispatch_may_create_branch(_dispatch(subagent_type=kind), tmp_path) is True

    def test_a_file_shadowing_a_builtin_is_judged_by_its_tools(self, tmp_path: Path) -> None:
        _agent(tmp_path, "claude-code-guide", "tools: Read, Write")
        hook = _dispatch(subagent_type="claude-code-guide")
        assert dispatch_may_create_branch(hook, tmp_path) is True

    def test_general_purpose_counts(self, tmp_path: Path) -> None:
        hook = _dispatch(subagent_type="general-purpose")
        assert dispatch_may_create_branch(hook, tmp_path) is True

    def test_defined_read_only_agent_is_exempt(self, tmp_path: Path) -> None:
        _agent(tmp_path, "ro", "tools: Read, Glob, Grep")
        assert dispatch_may_create_branch(_dispatch(subagent_type="ro"), tmp_path) is False

    @pytest.mark.parametrize(
        "tools",
        [
            "*",
            "Read, MultiEdit",
            "Read, mcp__server__write_file",
            "Read, Grep, Unknown",
            "[]",
            "",
            "Read, ",
        ],
    )
    def test_unproven_tool_shapes_fail_closed(self, tmp_path: Path, tools: str) -> None:
        _agent(tmp_path, "odd", f"tools: {tools}")
        assert dispatch_may_create_branch(_dispatch(subagent_type="odd"), tmp_path) is True

    def test_empty_yaml_list_counts(self, tmp_path: Path) -> None:
        _agent(tmp_path, "odd", "tools:\n  - ''")
        assert dispatch_may_create_branch(_dispatch(subagent_type="odd"), tmp_path) is True

    def test_a_description_holding_a_colon_still_reads_the_tools(self, tmp_path: Path) -> None:
        """Claude Code reads frontmatter leniently; a colon in prose is not a broken file."""
        _agent(
            tmp_path,
            "ro",
            "description: Expert review. Analyzes real issues: dead code, confusion\n"
            "tools: Read, Glob, Grep, Bash",
        )
        assert dispatch_may_create_branch(_dispatch(subagent_type="ro"), tmp_path) is False

    def test_a_writer_whose_description_holds_a_colon_still_counts(self, tmp_path: Path) -> None:
        _agent(tmp_path, "rw", "description: Fixes things: tests, code\ntools: Read, Edit")
        assert dispatch_may_create_branch(_dispatch(subagent_type="rw"), tmp_path) is True

    def test_lenient_frontmatter_without_a_tools_line_counts(self, tmp_path: Path) -> None:
        _agent(tmp_path, "odd", "description: Does things: many of them")
        assert dispatch_may_create_branch(_dispatch(subagent_type="odd"), tmp_path) is True

    def test_lenient_frontmatter_with_a_bracketed_tools_list(self, tmp_path: Path) -> None:
        _agent(tmp_path, "ro", "description: Reads: only\ntools: [Read, Grep]")
        assert dispatch_may_create_branch(_dispatch(subagent_type="ro"), tmp_path) is False

    def test_lenient_frontmatter_with_a_block_tools_list(self, tmp_path: Path) -> None:
        _agent(tmp_path, "ro", "description: Reads: only\ntools:\n  - Read\n  - Bash")
        assert dispatch_may_create_branch(_dispatch(subagent_type="ro"), tmp_path) is False

    @pytest.mark.parametrize("kind", ["code-reviewer", "qa-runner", "security-reviewer"])
    def test_this_repositorys_reader_agents_are_exempt(self, kind: str) -> None:
        """The project's own reviewer definitions are readers once their frontmatter is read."""
        root = Path(__file__).resolve().parents[3]
        assert dispatch_may_create_branch(_dispatch(subagent_type=kind), root) is False

    def test_read_only_tools_with_a_scope_are_exempt(self, tmp_path: Path) -> None:
        _agent(tmp_path, "ro", "tools: Read(src/**), WebFetch, WebSearch")
        assert dispatch_may_create_branch(_dispatch(subagent_type="ro"), tmp_path) is False

    @pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit"])
    def test_defined_agent_with_a_write_tool_counts(self, tmp_path: Path, tool: str) -> None:
        _agent(tmp_path, "rw", f"tools: Read, {tool}")
        assert dispatch_may_create_branch(_dispatch(subagent_type="rw"), tmp_path) is True

    def test_defined_agent_listing_tools_as_yaml_list(self, tmp_path: Path) -> None:
        _agent(tmp_path, "ro", "tools:\n  - Read\n  - Grep")
        assert dispatch_may_create_branch(_dispatch(subagent_type="ro"), tmp_path) is False

    def test_agent_without_tools_line_inherits_all_and_counts(self, tmp_path: Path) -> None:
        _agent(tmp_path, "any", "description: x")
        assert dispatch_may_create_branch(_dispatch(subagent_type="any"), tmp_path) is True

    def test_unknown_type_fails_closed(self, tmp_path: Path) -> None:
        assert dispatch_may_create_branch(_dispatch(subagent_type="mystery"), tmp_path) is True

    def test_no_type_fails_closed(self, tmp_path: Path) -> None:
        assert dispatch_may_create_branch(_dispatch(prompt="x"), tmp_path) is True

    def test_unreadable_definition_fails_closed(self, tmp_path: Path) -> None:
        folder = tmp_path / ".claude" / "agents"
        folder.mkdir(parents=True)
        (folder / "bad.md").write_bytes(b"\xff\xfe\x00")
        assert dispatch_may_create_branch(_dispatch(subagent_type="bad"), tmp_path) is True

    def test_type_with_path_separator_is_not_looked_up(self, tmp_path: Path) -> None:
        assert dispatch_may_create_branch(_dispatch(subagent_type="../x"), tmp_path) is True


class TestReadersWithBash:
    """Bash alone does not make a dispatch able to add a branch; its commands meet the Bash check."""

    def test_reader_with_bash_is_exempt(self, tmp_path: Path) -> None:
        _agent(tmp_path, "rev", "tools: Read, Glob, Grep, Bash")
        assert dispatch_may_create_branch(_dispatch(subagent_type="rev"), tmp_path) is False

    def test_reader_with_bash_and_a_writer_counts(self, tmp_path: Path) -> None:
        _agent(tmp_path, "rev", "tools: Read, Bash, Edit")
        assert dispatch_may_create_branch(_dispatch(subagent_type="rev"), tmp_path) is True

    @pytest.mark.parametrize(
        "kind", ["hooks-daemon-branch-reject-decider", "hooks-daemon-branch-reject-reviewer"]
    )
    def test_isolated_dispatch_counts_whatever_the_tools(self, tmp_path: Path, kind: str) -> None:
        _agent(tmp_path, kind, "tools: Read, Grep, Bash")
        hook = _dispatch(subagent_type=kind, isolation="worktree")
        assert dispatch_may_create_branch(hook, tmp_path) is True
