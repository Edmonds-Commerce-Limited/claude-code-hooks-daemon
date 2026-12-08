"""Comprehensive tests for SedBlockerHandler."""

import re

import pytest

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.handlers.pre_tool_use.sed_blocker import (
    SedBlockerHandler,
    SedBlockingMode,
)


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker():
    """get_data_layer() is a process-wide singleton (Plan 00116, Decision G).

    Without this, one test's ``mark_disclosed`` for a rule_id + transcript_path
    leaks into a later test that reuses the same pair, turning a genuine
    "first fire" into a stale "already disclosed".
    """
    reset_data_layer()
    yield
    reset_data_layer()


class TestSedBlockerHandler:
    """Test suite for SedBlockerHandler."""

    @pytest.fixture
    def handler(self):
        """Create handler instance."""
        return SedBlockerHandler()

    # Initialization Tests
    def test_init_sets_correct_name(self, handler):
        """Handler name should be 'block-sed-command'."""
        assert handler.name == "block-sed-command"

    def test_init_sets_correct_priority(self, handler):
        """Handler priority should be 10."""
        assert handler.priority == 10

    def test_init_sets_correct_terminal_flag(self, handler):
        """Handler should be terminal (default)."""
        assert handler.terminal is True

    def test_init_compiles_sed_pattern(self, handler):
        """Handler should compile sed pattern regex."""
        assert hasattr(handler, "_sed_pattern")
        assert handler._sed_pattern is not None

    # matches() - Positive Cases: Bash tool with sed commands (BLOCK)
    def test_matches_bash_sed_simple(self, handler):
        """Should match simple sed command in Bash."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "sed 's/foo/bar/g' file.txt"}}
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_in_place(self, handler):
        """Should match sed -i (in-place) command."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i 's/old/new/g' file.txt"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_with_find(self, handler):
        """Should match sed in find -exec command."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "find . -name '*.txt' -exec sed -i 's/foo/bar/g' {} \\;"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_in_pipeline_without_grep(self, handler):
        """Should match sed in pipeline (without grep)."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "cat file.txt | sed 's/old/new/' | wc -l"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_readonly_pipeline_with_grep_allowed(self, handler):
        """Should NOT match read-only sed in pipeline — no file modification."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "cat file.txt | sed 's/old/new/' | grep result"},
        }
        # Read-only pipeline: sed transforms stdout, no -i flag, no file modification
        assert handler.matches(hook_input) is False

    def test_matches_bash_sed_in_command_chain_without_echo(self, handler):
        """Should match sed in command chain (without echo/grep)."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la && sed -i 's/a/b/g' file.txt"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_chained_after_echo_blocks(self, handler):
        """Should BLOCK sed when chained after echo (sed still executes!)."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "echo 'test' && sed -i 's/a/b/g' file.txt"},
        }
        # This is dangerous! echo runs, THEN sed executes destructively
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_case_insensitive(self, handler):
        """Should match sed with different casing."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "SED 's/foo/bar/' file.txt"}}
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_after_git_diff(self, handler):
        """Should match sed when it's separate from git command."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "git diff && sed -i 's/foo/bar/g' file.txt"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_bash_sed_before_git_commit(self, handler):
        """Should match sed when it comes before git commit."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i 's/foo/bar/g' file.txt && git commit"},
        }
        assert handler.matches(hook_input) is True

    # matches() - Negative Cases: Bash git commands mentioning sed (ALLOW)
    def test_matches_git_commit_message_with_sed_returns_false(self, handler):
        """Should NOT match git commit with 'sed' in message."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "git commit -m 'Fix sed blocker'"},
        }
        assert handler.matches(hook_input) is False

    def test_matches_git_commit_heredoc_with_sed_returns_false(self, handler):
        """Should NOT match git commit with heredoc mentioning sed."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": """git commit -m "$(cat <<'EOF'
Block sed command

sed is dangerous
EOF
)\""""},
        }
        assert handler.matches(hook_input) is False

    def test_matches_git_add_and_commit_with_sed_message_returns_false(self, handler):
        """Should NOT match git add && commit with sed in message."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "git add . && git commit -m 'Implement sed blocker'"},
        }
        assert handler.matches(hook_input) is False

    def test_matches_git_commit_long_message_with_sed_returns_false(self, handler):
        """Should NOT match git commit with sed mentioned in long message."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {
                "command": "git commit -m 'This commit adds sed blocker handler to prevent sed usage'"
            },
        }
        assert handler.matches(hook_input) is False

    # matches() - Negative Cases: Safe read-only commands (ALLOW)
    def test_matches_grep_for_sed_returns_false(self, handler):
        """Should NOT match grep searching for 'sed'."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "grep 'sed' *.py"}}
        assert handler.matches(hook_input) is False

    def test_matches_echo_with_sed_command_pattern_blocks(self, handler):
        """Should BLOCK echo containing actual sed command pattern."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "echo \"sed -i 's/foo/bar/g' /nonexistent/safe/test.txt\""},
        }
        # Echo containing a full sed command should be blocked - it's demonstrating dangerous patterns
        assert handler.matches(hook_input) is True

    def test_matches_echo_mentioning_sed_word_only_returns_false(self, handler):
        """Should NOT match echo command only mentioning the word 'sed'."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "echo 'Do not use sed'"}}
        assert handler.matches(hook_input) is False

    def test_matches_grep_with_sed_at_start_of_command_returns_false(self, handler):
        """Should NOT match grep when it's at start of command."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "grep sed file.txt"}}
        assert handler.matches(hook_input) is False

    def test_matches_echo_with_sed_after_semicolon_returns_false(self, handler):
        """Should NOT match echo after semicolon mentioning sed."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "ls; echo 'avoid sed'"}}
        assert handler.matches(hook_input) is False

    # matches() - Write tool: Shell scripts with sed (BLOCK)
    def test_matches_write_sh_file_with_sed(self, handler):
        """Should match Write creating .sh file containing sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.sh",
                "content": "#!/bin/bash\nsed -i 's/foo/bar/g' file.txt",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_bash_file_with_sed(self, handler):
        """Should match Write creating .bash file containing sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.bash",
                "content": "#!/bin/bash\ncat file.txt | sed 's/old/new/'",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_shell_script_with_sed_in_function(self, handler):
        """Should match Write creating shell script with sed in function."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/functions.sh",
                "content": """#!/bin/bash
function update_file() {
    sed -i 's/pattern/replacement/g' "$1"
}
""",
            },
        }
        assert handler.matches(hook_input) is True

    # matches() - Write tool: Markdown files with sed (ALLOW)
    def test_matches_write_md_file_with_sed_returns_false(self, handler):
        """Should NOT match Write creating .md file with sed documentation."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/README.md",
                "content": "# Usage\n\nDo not use sed command, use Edit tool instead.",
            },
        }
        assert handler.matches(hook_input) is False

    def test_matches_write_md_file_with_sed_example_returns_false(self, handler):
        """Should NOT match markdown with sed code example."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/docs/guide.md",
                "content": "Example of what NOT to do:\n\n```bash\nsed -i 's/foo/bar/g' file.txt\n```",
            },
        }
        assert handler.matches(hook_input) is False

    # matches() - Edge Cases
    def test_matches_non_bash_or_write_tool_returns_false(self, handler):
        """Should NOT match non-Bash/Write tools."""
        hook_input = {"tool_name": "Read", "tool_input": {"file_path": "/workspace/script.sh"}}
        assert handler.matches(hook_input) is False

    def test_matches_bash_without_sed_returns_false(self, handler):
        """Should NOT match Bash commands without sed."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "ls -la"}}
        assert handler.matches(hook_input) is False

    def test_matches_empty_bash_command_returns_false(self, handler):
        """Should NOT match empty Bash command."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": ""}}
        assert handler.matches(hook_input) is False

    def test_matches_none_bash_command_returns_false(self, handler):
        """Should NOT match when Bash command is None."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": None}}
        assert handler.matches(hook_input) is False

    def test_matches_missing_bash_command_returns_false(self, handler):
        """Should NOT match when command key is missing."""
        hook_input = {"tool_name": "Bash", "tool_input": {}}
        assert handler.matches(hook_input) is False

    def test_matches_write_non_shell_file_with_sed_returns_false(self, handler):
        """Should NOT match Write to non-shell files with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/code.py",
                "content": "# This mentions sed but is Python code",
            },
        }
        assert handler.matches(hook_input) is False

    def test_matches_write_missing_file_path_returns_false(self, handler):
        """Should NOT match Write when file_path is missing."""
        hook_input = {"tool_name": "Write", "tool_input": {"content": "sed 's/foo/bar/g' file.txt"}}
        assert handler.matches(hook_input) is False

    def test_matches_write_none_file_path_returns_false(self, handler):
        """Should NOT match Write when file_path is None."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": None, "content": "sed 's/foo/bar/g' file.txt"},
        }
        assert handler.matches(hook_input) is False

    def test_matches_write_empty_content_returns_false(self, handler):
        """Should NOT match Write with empty content."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": "/workspace/script.sh", "content": ""},
        }
        assert handler.matches(hook_input) is False

    def test_matches_write_none_content_returns_false(self, handler):
        """Should NOT match Write when content is None."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": "/workspace/script.sh", "content": None},
        }
        assert handler.matches(hook_input) is False

    def test_matches_word_containing_sed_returns_false(self, handler):
        """Should NOT match words containing 'sed' but not the command."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "grep 'based' file.txt"}}
        # Word boundary should prevent matching 'based'
        assert handler.matches(hook_input) is False

    # _is_git_command() Tests
    def test_is_git_command_detects_commit_with_sed_message(self, handler):
        """_is_git_command() should detect git commit with sed in message."""
        command = "git commit -m 'Fix sed blocker'"
        assert handler._is_git_command(command) is True

    def test_is_git_command_detects_commit_with_sed_in_heredoc(self, handler):
        """_is_git_command() should detect git commit with sed in heredoc."""
        command = """git commit -m "$(cat <<'EOF'
Block sed usage
EOF
)\""""
        assert handler._is_git_command(command) is True

    def test_is_git_command_detects_add_and_commit_with_sed_in_message(self, handler):
        """_is_git_command() should detect git add && commit with sed in message."""
        command = "git add . && git commit -m 'sed blocker'"
        assert handler._is_git_command(command) is True

    def test_is_git_command_detects_add_and_commit_with_sed_after_commit(self, handler):
        """_is_git_command() should detect sed appearing after git commit in add chain."""
        command = "git add file.txt && git commit -m 'Fix sed issue'"
        assert handler._is_git_command(command) is True

    def test_is_git_command_rejects_sed_before_commit(self, handler):
        """_is_git_command() should reject sed appearing before git commit."""
        command = "sed -i 's/foo/bar/g' file.txt && git commit -m 'message'"
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_sed_command_chained_after_commit(self, handler):
        """sed chained after git commit via a separator is a SEPARATE command, NOT safe.

        Previously this returned True (treated as part of the message) — a bypass that
        allowed destructive in-place sed to run after a commit. It must be rejected.
        """
        command = "git add file.txt && git commit -m 'message' && sed -i 's/foo/bar/g' file.txt"
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_git_diff_and_sed(self, handler):
        """_is_git_command() should reject git diff && sed (separate commands)."""
        command = "git diff && sed -i 's/foo/bar/g' file.txt"
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_non_git_commands(self, handler):
        """_is_git_command() should reject non-git commands."""
        command = "sed -i 's/foo/bar/g' file.txt"
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_git_without_commit(self, handler):
        """_is_git_command() should reject git commands without commit."""
        command = "git status && sed -i 's/foo/bar/g' file.txt"
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_add_without_sed_in_commit_message(self, handler):
        """_is_git_command() should reject git add && commit when sed not in message."""
        # This command has git add, git commit, but sed appears BEFORE commit
        command = "git add modified_by_sed.txt && git commit -m 'Update file'"
        # 'sed' in filename happens before 'git commit', so it returns False
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_sed_after_commit_and_separator(self, handler):
        """_is_git_command() should reject sed chained after git commit via '&&'."""
        command = 'git commit -m "msg" && sed -i s/a/b/ f.py'
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_sed_after_commit_semicolon(self, handler):
        """_is_git_command() should reject sed chained after git commit via ';'."""
        command = 'git commit -m "msg"; sed -i s/a/b/ f.py'
        assert handler._is_git_command(command) is False

    def test_is_git_command_rejects_sed_after_commit_pipe(self, handler):
        """_is_git_command() should reject sed chained after git commit via '|'."""
        command = 'git commit -m "msg" | sed -i s/a/b/ f.py'
        assert handler._is_git_command(command) is False

    def test_is_git_command_allows_sed_in_commit_message_no_separator(self, handler):
        """_is_git_command() should still allow sed mentioned inside the commit message."""
        command = 'git commit -m "Fix sed blocker"'
        assert handler._is_git_command(command) is True

    def test_matches_sed_after_commit_separator_blocks(self, handler):
        """matches() should block destructive sed chained after git commit."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": 'git commit -m "msg" && sed -i s/a/b/ f.py'},
        }
        assert handler.matches(hook_input) is True

    # _is_gh_command() Tests
    def test_is_gh_command_detects_issue_create_with_sed(self, handler):
        """_is_gh_command() should detect gh issue create with sed in body."""
        command = "gh issue create --title 'Block sed' --body 'sed is dangerous'"
        assert handler._is_gh_command(command) is True

    def test_is_gh_command_detects_pr_create_with_sed(self, handler):
        """_is_gh_command() should detect gh pr create with sed in body."""
        command = "gh pr create --title 'Fix' --body 'Blocks sed usage'"
        assert handler._is_gh_command(command) is True

    def test_is_gh_command_detects_issue_comment_with_sed(self, handler):
        """_is_gh_command() should detect gh issue comment with sed."""
        command = "gh issue comment 123 --body 'Do not use sed'"
        assert handler._is_gh_command(command) is True

    def test_is_gh_command_detects_pr_comment_with_sed_heredoc(self, handler):
        """_is_gh_command() should detect gh pr comment with sed in heredoc."""
        command = """gh pr comment 456 --body "$(cat <<'EOF'
Package.resolved file
sed commands blocked
EOF
)" """
        assert handler._is_gh_command(command) is True

    def test_is_gh_command_detects_release_with_sed(self, handler):
        """_is_gh_command() should detect gh release with sed in notes."""
        command = "gh release create v1.0 --notes 'Blocks sed commands'"
        assert handler._is_gh_command(command) is True

    def test_is_gh_command_rejects_sed_before_gh(self, handler):
        """_is_gh_command() should reject sed appearing before gh command."""
        command = "sed -i 's/foo/bar/g' file.txt && gh issue create --title 'Fix'"
        assert handler._is_gh_command(command) is False

    def test_is_gh_command_rejects_sed_after_command_separator(self, handler):
        """_is_gh_command() should reject sed as separate command after gh."""
        command = "gh issue list && sed -i 's/foo/bar/g' file.txt"
        assert handler._is_gh_command(command) is False

    def test_is_gh_command_rejects_sed_after_pipe(self, handler):
        """_is_gh_command() should reject sed piped from gh command."""
        command = "gh issue list | sed 's/foo/bar/g'"
        assert handler._is_gh_command(command) is False

    def test_is_gh_command_rejects_sed_after_semicolon(self, handler):
        """_is_gh_command() should reject sed after semicolon separator."""
        command = "gh pr list; sed -i 's/foo/bar/g' file.txt"
        assert handler._is_gh_command(command) is False

    def test_is_gh_command_rejects_non_gh_commands(self, handler):
        """_is_gh_command() should reject non-gh commands."""
        command = "sed -i 's/foo/bar/g' file.txt"
        assert handler._is_gh_command(command) is False

    def test_is_gh_command_rejects_gh_without_sed(self, handler):
        """_is_gh_command() should reject gh commands without sed."""
        command = "gh issue create --title 'New feature' --body 'Description'"
        assert handler._is_gh_command(command) is False

    # _is_safe_readonly_command() Tests
    def test_is_safe_readonly_command_detects_grep(self, handler):
        """_is_safe_readonly_command() should detect grep commands."""
        command = "grep 'sed' file.txt"
        assert handler._is_safe_readonly_command(command) is True

    def test_is_safe_readonly_command_detects_echo(self, handler):
        """_is_safe_readonly_command() should detect echo commands."""
        command = "echo 'Do not use sed'"
        assert handler._is_safe_readonly_command(command) is True

    def test_is_safe_readonly_command_detects_grep_after_semicolon(self, handler):
        """_is_safe_readonly_command() should detect grep after semicolon."""
        command = "cd /workspace; grep sed file.txt"
        assert handler._is_safe_readonly_command(command) is True

    def test_is_safe_readonly_command_detects_echo_after_pipe(self, handler):
        """_is_safe_readonly_command() should detect echo after pipe."""
        command = "ls | echo 'sed blocker'"
        assert handler._is_safe_readonly_command(command) is True

    def test_is_safe_readonly_command_rejects_cat_pipe_sed(self, handler):
        """_is_safe_readonly_command() should reject cat | sed pipeline."""
        command = "cat file.txt | sed 's/foo/bar/'"
        assert handler._is_safe_readonly_command(command) is False

    def test_is_safe_readonly_command_rejects_actual_sed(self, handler):
        """_is_safe_readonly_command() should reject actual sed execution."""
        command = "sed -i 's/foo/bar/g' file.txt"
        assert handler._is_safe_readonly_command(command) is False

    def test_is_safe_readonly_command_rejects_find_exec_sed(self, handler):
        """_is_safe_readonly_command() should reject find -exec sed."""
        command = "find . -name '*.txt' -exec sed -i 's/foo/bar/g' {} \\;"
        assert handler._is_safe_readonly_command(command) is False

    def test_is_safe_readonly_command_rejects_grep_pipe_xargs_sed(self, handler):
        """_is_safe_readonly_command() should reject grep piped to xargs sed."""
        command = "grep -rl 'pattern' | xargs sed -i 's/old/new/g'"
        assert handler._is_safe_readonly_command(command) is False

    def test_is_safe_readonly_command_allows_grep_pipe_sed_readonly(self, handler):
        """_is_safe_readonly_command() should allow grep piped to sed (read-only pipeline)."""
        command = "grep -rl 'pattern' | sed 's/old/new/g'"
        assert handler._is_safe_readonly_command(command) is True

    def test_is_safe_readonly_command_rejects_grep_pipe_xargs_sed_complex(self, handler):
        """_is_safe_readonly_command() should reject complex grep | xargs sed."""
        command = (
            "grep -rl 'CLAUDE/Plans' --include='*.md' --include='*.yaml' "
            "| xargs sed -i 's|CLAUDE/Plans|CLAUDE/Plan|g'"
        )
        assert handler._is_safe_readonly_command(command) is False

    def test_is_safe_readonly_command_rejects_sed_i_after_grep_semicolon(self, handler):
        """Destructive sed -i chained after grep via ';' must NOT be treated as safe."""
        command = "grep foo bar.txt; sed -i s/x/y/ f.py"
        assert handler._is_safe_readonly_command(command) is False

    def test_is_safe_readonly_command_rejects_sed_i_after_grep_and(self, handler):
        """Destructive sed -i chained after grep via '&&' must NOT be treated as safe."""
        command = "grep -q x f && sed -i s/a/b/ f.py"
        assert handler._is_safe_readonly_command(command) is False

    def test_is_safe_readonly_command_rejects_sed_after_grep_or(self, handler):
        """sed executed after grep via '||' must NOT be treated as safe."""
        command = "grep x f || sed -i s/a/b/ f.py"
        assert handler._is_safe_readonly_command(command) is False

    def test_matches_sed_i_after_grep_semicolon_blocks(self, handler):
        """matches() should block destructive sed -i chained after grep via ';'."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "grep foo bar.txt; sed -i s/x/y/ f.py"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_sed_i_after_grep_and_blocks(self, handler):
        """matches() should block destructive sed -i chained after grep via '&&'."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "grep -q x f && sed -i s/a/b/ f.py"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_grep_searching_for_sed_word_still_allowed(self, handler):
        """matches() should still allow grep merely searching for the word 'sed'."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "cd /workspace; grep sed file.txt"},
        }
        assert handler.matches(hook_input) is False

    def test_matches_grep_pipe_xargs_sed(self, handler):
        """matches() should block grep piped to xargs sed."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "grep -rl 'pattern' | xargs sed -i 's/old/new/g'"},
        }
        assert handler.matches(hook_input) is True

    def test_matches_grep_pipe_sed_readonly_allowed(self, handler):
        """matches() should allow grep piped to sed (read-only pipeline)."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "grep -rl 'X' | sed 's/X/Y/g'"},
        }
        assert handler.matches(hook_input) is False

    def test_matches_find_pipe_xargs_sed(self, handler):
        """matches() should block find piped to xargs sed."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "find . -name '*.md' | xargs sed -i 's/old/new/g'"},
        }
        assert handler.matches(hook_input) is True

    # handle() Tests - message content
    def test_handle_returns_deny_decision(self, handler):
        """handle() should return deny decision."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i 's/foo/bar/g' file.txt"},
        }
        result = handler.handle(hook_input)
        assert result.decision == "deny"

    def test_handle_bash_reason_leads_with_rule_id(self, handler):
        """handle() reason should lead with the rule's ID (Plan 00116 parity contract)."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "sed 's/foo/bar/' file.txt"}}
        result = handler.handle(hook_input)
        assert result.reason.startswith(f"BLOCKED [{RuleID.SED_FILE_MODIFICATION}]")

    def test_handle_write_reason_leads_with_rule_id(self, handler):
        """handle() reason for the Write branch also leads with the rule's ID."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.sh",
                "content": "sed -i 's/foo/bar/g' file.txt",
            },
        }
        result = handler.handle(hook_input)
        assert result.reason.startswith(f"BLOCKED [{RuleID.SED_FILE_MODIFICATION}]")

    def test_handle_reason_explains_why_banned(self, handler):
        """handle() reason should explain why sed is banned (first fire, verbose)."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i 's/foo/bar/g' file.txt"},
        }
        result = handler.handle(hook_input)
        assert "WHY BANNED" in result.reason
        assert "Claude gets sed syntax wrong" in result.reason

    def test_handle_reason_mentions_file_corruption(self, handler):
        """handle() reason should mention file corruption risk (first fire, verbose)."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "sed 's/foo/bar/' file.txt"}}
        result = handler.handle(hook_input)
        assert "corruption" in result.reason.lower()

    def test_handle_reason_suggests_haiku_agents(self, handler):
        """handle() reason should suggest using parallel haiku agents (first fire, verbose)."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i 's/foo/bar/g' file.txt"},
        }
        result = handler.handle(hook_input)
        assert "haiku" in result.reason.lower()
        assert "Edit tool" in result.reason

    def test_handle_reason_provides_example(self, handler):
        """handle() reason should provide good vs bad example (first fire, verbose)."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "sed 's/foo/bar/' file.txt"}}
        result = handler.handle(hook_input)
        assert "EXAMPLE" in result.reason
        assert "Bad:" in result.reason
        assert "Good:" in result.reason

    def test_handle_context_is_none(self, handler):
        """handle() context should be an empty list."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "sed 's/foo/bar/' file.txt"}}
        result = handler.handle(hook_input)
        assert result.context == []

    def test_handle_guidance_is_none(self, handler):
        """handle() guidance should be None."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "sed 's/foo/bar/' file.txt"}}
        result = handler.handle(hook_input)
        assert result.guidance is None

    # Integration Tests
    def test_full_workflow_blocks_dangerous_sed(self, handler):
        """Complete workflow: Block dangerous sed command."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "find . -name '*.txt' -exec sed -i 's/foo/bar/g' {} \\;"},
        }

        # Should match
        assert handler.matches(hook_input) is True

        # Should deny
        result = handler.handle(hook_input)
        assert result.decision == "deny"
        assert "sed" in result.reason.lower()

    def test_full_workflow_allows_git_commit_mentioning_sed(self, handler):
        """Complete workflow: Allow git commit with sed in message."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "git commit -m 'Block sed command usage'"},
        }

        # Should not match
        assert handler.matches(hook_input) is False

    def test_full_workflow_allows_grep_for_sed(self, handler):
        """Complete workflow: Allow grep searching for sed."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "grep 'sed' handler.py"}}

        # Should not match
        assert handler.matches(hook_input) is False

    def test_full_workflow_blocks_shell_script_with_sed(self, handler):
        """Complete workflow: Block shell script creation with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/update.sh",
                "content": "#!/bin/bash\nsed -i 's/old/new/g' *.txt",
            },
        }

        # Should match
        assert handler.matches(hook_input) is True

        # Should deny
        result = handler.handle(hook_input)
        assert result.decision == "deny"
        assert result.reason.startswith(f"BLOCKED [{RuleID.SED_FILE_MODIFICATION}]")

    def test_full_workflow_allows_markdown_documentation(self, handler):
        """Complete workflow: Allow markdown mentioning sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/README.md",
                "content": "# Warning\n\nDo not use sed. Use Edit tool instead.",
            },
        }

        # Should not match
        assert handler.matches(hook_input) is False

    def test_comprehensive_sed_detection_in_bash(self, handler):
        """Should detect sed in all common Bash patterns."""
        sed_commands = [
            "sed 's/foo/bar/' file.txt",
            "sed -i 's/foo/bar/g' file.txt",
            "cat file.txt | sed 's/old/new/'",
            "find . -name '*.txt' -exec sed -i 's/a/b/g' {} \\;",
            "sed -e 's/foo/bar/' -e 's/baz/qux/' file.txt",
            "SED 's/upper/CASE/' file.txt",
        ]

        for cmd in sed_commands:
            hook_input = {"tool_name": "Bash", "tool_input": {"command": cmd}}
            # Note: git commit cases will be False, but these are direct sed usage
            if "git commit" not in cmd:
                assert handler.matches(hook_input) is True, f"Should block: {cmd}"

    def test_comprehensive_safe_commands_allowed(self, handler):
        """Should allow all safe commands mentioning sed."""
        safe_commands = [
            "git commit -m 'Add sed blocker'",
            "git add . && git commit -m 'Block sed usage'",
            "grep 'sed' file.txt",
            "echo 'Do not use sed'",
            # Note: git log --grep='sed' contains 'grep' so it's treated as safe
        ]

        for cmd in safe_commands:
            hook_input = {"tool_name": "Bash", "tool_input": {"command": cmd}}
            assert handler.matches(hook_input) is False, f"Should allow: {cmd}"

    def test_git_log_grep_with_sed_returns_true(self, handler):
        """git log --grep='sed' will be blocked (--grep= doesn't match safe pattern)."""
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "git log --grep='sed'"}}
        # The pattern requires whitespace after grep/echo: (grep|echo)\s+
        # So --grep='sed' doesn't match the safe readonly pattern
        # This will be blocked (which is probably overly cautious but safe)
        assert handler.matches(hook_input) is True

    def test_is_git_command_with_git_add_commit_without_sed_in_message(self, handler):
        """_is_git_command() should return False when git add && commit without sed after commit."""
        # This tests the branch at line 108: when command_after_commit doesn't contain sed
        command = "git add . && git commit -m 'Update files'"
        # No 'sed' appears after 'git commit', so the search returns None
        assert handler._is_git_command(command) is False

    def test_is_git_command_with_git_commit_sed_before_commit(self, handler):
        """_is_git_command() should return False when sed appears before git commit position."""
        # This tests the branch at line 97: when sed_pos <= git_pos
        command = "sed -i 's/foo/bar/' file.txt && git commit -m 'message'"
        # 'sed' appears before 'git commit', so sed_pos < git_pos, returns False
        assert handler._is_git_command(command) is False

    def test_is_git_command_without_sed_in_command(self, handler):
        """_is_git_command() should return False when git commit found but no sed."""
        # This tests the branch at line 94: when sed_match is None
        command = "git commit -m 'Update files without the s word'"
        # git commit found, but no 'sed' in command, so sed_match is None
        assert handler._is_git_command(command) is False

    def test_is_git_command_with_sed_after_git_add_commit_chain(self, handler):
        """_is_git_command() should detect sed in commit message in git add chain."""
        # This specifically tests line 108: return True when sed found after commit in add chain
        command = "git add file.txt && git commit -m 'Block sed usage'"
        # 'sed' appears in the commit message, after 'git commit' in the chain
        # Line 102: matches git add && git commit pattern
        # Line 104-105: finds commit_match, extracts command_after_commit
        # Line 107: finds 'sed' in " -m 'Block sed usage'"
        # Line 108: returns True
        assert handler._is_git_command(command) is True

    # GitHub CLI (gh) Commands - Should allow sed in documentation
    def test_matches_gh_issue_create_with_sed_in_body_returns_false(self, handler):
        """Should NOT match gh issue create with sed in body text (documentation)."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": """gh issue create --title "Block sed" --body "$(cat <<'EOF'
sed commands are dangerous
EOF
)" """},
        }
        assert handler.matches(hook_input) is False

    def test_matches_gh_pr_create_with_sed_in_description_returns_false(self, handler):
        """Should NOT match gh pr create with sed in PR description."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "gh pr create --title 'Fix' --body 'Blocks sed usage'"},
        }
        assert handler.matches(hook_input) is False

    def test_matches_gh_issue_comment_with_sed_returns_false(self, handler):
        """Should NOT match gh issue comment mentioning sed."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "gh issue comment 123 --body 'Do not use sed'"},
        }
        assert handler.matches(hook_input) is False

    def test_matches_gh_pr_comment_with_sed_heredoc_returns_false(self, handler):
        """Should NOT match gh pr comment with sed in heredoc."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": """gh pr comment 456 --body "$(cat <<'EOF'
Package.resolved file
sed commands blocked
EOF
)" """},
        }
        assert handler.matches(hook_input) is False

    def test_matches_sed_command_after_gh_issue_blocks(self, handler):
        """Should BLOCK sed when it's separate from gh command."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "gh issue list && sed -i 's/foo/bar/g' file.txt"},
        }
        assert handler.matches(hook_input) is True


class TestSedBlockerDisclosureLadder:
    """Verbose-first / terse-after per-agent disclosure ladder (Plan 00116).

    Replaces the old block-count-driven ladder: verbosity is now keyed by
    (transcript_path, rule_id) via DisclosureTracker, not by a running total
    of previous blocks from HandlerHistory.
    """

    @pytest.fixture
    def handler(self):
        """Create handler instance."""
        return SedBlockerHandler()

    def _hook_input(self, command: str, transcript_path: str | None = None) -> dict:
        hook_input: dict = {"tool_name": "Bash", "tool_input": {"command": command}}
        if transcript_path is not None:
            hook_input["transcript_path"] = transcript_path
        return hook_input

    def test_first_fire_for_agent_is_verbose(self, handler):
        """The first time the rule fires for a given agent, the block is verbose."""
        hook_input = self._hook_input(
            "sed -i 's/foo/bar/g' file.txt", "/tmp/agent-a/transcript.jsonl"
        )
        result = handler.handle(hook_input)

        assert result.decision == "deny"
        assert "WHY BANNED" in result.reason
        assert "PARALLEL HAIKU AGENTS" in result.reason
        assert "EXAMPLE" in result.reason
        assert "Bad:" in result.reason
        assert "Good:" in result.reason

    def test_second_fire_for_same_agent_is_terse(self, handler):
        """A repeat fire of the rule for the SAME agent is terse."""
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("sed -i 's/foo/bar/g' file.txt", transcript_path))
        result = handler.handle(self._hook_input("sed 's/a/b/' other.txt", transcript_path))

        assert result.decision == "deny"
        assert "WHY BANNED" not in result.reason
        assert "EXAMPLE" not in result.reason
        assert "Bad:" not in result.reason
        assert "Good:" not in result.reason

    def test_terse_message_still_leads_with_rule_id_and_names_fix(self, handler):
        """The terse reminder still leads with the rule ID and names the fix."""
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("sed -i 's/foo/bar/g' file.txt", transcript_path))
        result = handler.handle(self._hook_input("sed 's/a/b/' other.txt", transcript_path))

        assert result.reason.startswith(f"BLOCKED [{RuleID.SED_FILE_MODIFICATION}]")
        assert "Fix:" in result.reason

    def test_same_rule_different_agent_is_independently_verbose(self, handler):
        """A sub-agent (different transcript_path) never inherits another agent's disclosure."""
        handler.handle(
            self._hook_input("sed -i 's/foo/bar/g' file.txt", "/tmp/agent-a/transcript.jsonl")
        )
        result = handler.handle(
            self._hook_input("sed -i 's/x/y/g' file.txt", "/tmp/agent-b/transcript.jsonl")
        )

        assert "WHY BANNED" in result.reason

    def test_write_branch_fire_shares_the_same_rule_and_disclosure_state(self, handler):
        """The Write-tool branch fires the same rule, and shares disclosure state with Bash."""
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("sed -i 's/foo/bar/g' file.txt", transcript_path))
        write_hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.sh",
                "content": "sed -i 's/foo/bar/g' file.txt",
            },
            "transcript_path": transcript_path,
        }
        result = handler.handle(write_hook_input)

        assert result.reason.startswith(f"BLOCKED [{RuleID.SED_FILE_MODIFICATION}]")
        assert "WHY BANNED" not in result.reason

    def test_missing_transcript_path_fails_toward_verbose_every_time(self, handler):
        """No transcript_path in the payload -> always verbose (unknown state -> more info)."""
        hook_input = self._hook_input("sed -i 's/foo/bar/g' file.txt")

        first = handler.handle(hook_input)
        second = handler.handle(hook_input)

        assert "WHY BANNED" in first.reason
        assert "WHY BANNED" in second.reason


class TestSedBlockerGetRules:
    """get_rules() declares the single Rule backing this handler (Plan 00116)."""

    @pytest.fixture
    def handler(self):
        """Create handler instance."""
        return SedBlockerHandler()

    def test_returns_one_rule(self, handler):
        """get_rules() returns exactly one Rule (a single deny concept)."""
        rules = handler.get_rules()
        assert len(rules) == 1
        assert all(isinstance(rule, Rule) for rule in rules)

    def test_rule_id_matches_constant(self, handler):
        """The declared rule_id is the SED_FILE_MODIFICATION constant."""
        rules = handler.get_rules()
        assert rules[0].rule_id == RuleID.SED_FILE_MODIFICATION

    def test_rule_has_non_empty_verbose(self, handler):
        """The rule's verbose teaching content is non-empty."""
        rules = handler.get_rules()
        assert rules[0].verbose

    def test_rule_blocked_literal_mentions_sed(self, handler):
        """The rule's blocked literal names the offending command verbatim."""
        rules = handler.get_rules()
        assert "sed" in rules[0].blocked.lower()


class TestSedBlockerHandlerBlockingMode:
    """Tests for SedBlockerHandler blocking_mode option.

    blocking_mode controls which tool invocations are blocked:
    - "strict" (default): Block both Bash direct invocation AND Write creating shell scripts
    - "direct_invocation_only": Only block Bash direct invocation, allow Write to create scripts
    """

    @pytest.fixture
    def strict_handler(self):
        """Create handler in strict mode (default, no _blocking_mode set)."""
        return SedBlockerHandler()

    @pytest.fixture
    def direct_invocation_handler(self, monkeypatch: pytest.MonkeyPatch) -> SedBlockerHandler:
        """Create handler in direct_invocation_only mode."""
        handler = SedBlockerHandler()
        monkeypatch.setattr(
            handler, "_blocking_mode", SedBlockingMode.DIRECT_INVOCATION_ONLY, raising=False
        )
        return handler

    # Tests for strict mode (default behaviour)

    def test_default_mode_blocks_write_sh_with_sed(self, strict_handler):
        """Default strict mode should block Write creating .sh file with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.sh",
                "content": "#!/bin/bash\nsed -i 's/foo/bar/g' file.txt",
            },
        }
        assert strict_handler.matches(hook_input) is True

    def test_default_mode_blocks_write_bash_with_sed(self, strict_handler):
        """Default strict mode should block Write creating .bash file with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.bash",
                "content": "#!/bin/bash\ncat file.txt | sed 's/old/new/'",
            },
        }
        assert strict_handler.matches(hook_input) is True

    def test_explicit_strict_mode_blocks_write_sh_with_sed(self, strict_handler):
        """Explicit strict mode should block Write creating .sh file with sed."""
        strict_handler._blocking_mode = "strict"
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.sh",
                "content": "#!/bin/bash\nsed -i 's/foo/bar/g' file.txt",
            },
        }
        assert strict_handler.matches(hook_input) is True

    # Tests for direct_invocation_only mode

    def test_direct_invocation_only_allows_write_sh_with_sed(self, direct_invocation_handler):
        """direct_invocation_only mode should allow Write creating .sh file with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.sh",
                "content": "#!/bin/bash\nsed -i 's/foo/bar/g' file.txt",
            },
        }
        assert direct_invocation_handler.matches(hook_input) is False

    def test_direct_invocation_only_allows_write_bash_with_sed(self, direct_invocation_handler):
        """direct_invocation_only mode should allow Write creating .bash file with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/script.bash",
                "content": "#!/bin/bash\ncat file.txt | sed 's/old/new/'",
            },
        }
        assert direct_invocation_handler.matches(hook_input) is False

    def test_direct_invocation_only_allows_write_sh_with_sed_in_function(
        self, direct_invocation_handler
    ):
        """direct_invocation_only mode should allow Write creating .sh with sed in a function."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/functions.sh",
                "content": "#!/bin/bash\nfunction update_file() {\n    sed -i 's/pattern/replacement/g' \"$1\"\n}\n",
            },
        }
        assert direct_invocation_handler.matches(hook_input) is False

    def test_direct_invocation_only_still_blocks_bash_sed(self, direct_invocation_handler):
        """direct_invocation_only mode should still block Bash direct sed invocation."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i 's/foo/bar/g' file.txt"},
        }
        assert direct_invocation_handler.matches(hook_input) is True

    def test_direct_invocation_only_still_blocks_bash_sed_with_find(
        self, direct_invocation_handler
    ):
        """direct_invocation_only mode should still block sed via find -exec in Bash."""
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "find . -name '*.txt' -exec sed -i 's/foo/bar/g' {} \\;"},
        }
        assert direct_invocation_handler.matches(hook_input) is True

    def test_direct_invocation_only_still_allows_markdown_writes(self, direct_invocation_handler):
        """direct_invocation_only mode should still allow Write to .md files with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/README.md",
                "content": "# Usage\n\nDo not use sed, use Edit instead.",
            },
        }
        assert direct_invocation_handler.matches(hook_input) is False

    def test_direct_invocation_only_still_allows_non_shell_file_writes(
        self, direct_invocation_handler
    ):
        """direct_invocation_only mode should still allow Write to non-shell files with sed."""
        hook_input = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/code.py",
                "content": "# This Python file mentions sed but that is fine",
            },
        }
        assert direct_invocation_handler.matches(hook_input) is False


class TestGuidanceMatchesBehaviour:
    """The resident guidance must describe the rule the code actually enforces.

    Plan 00260 Finding 1: `get_claude_md()` documented `sed -i` / `sed -e` and
    offered an "Allowed (read-only, no file modification)" section, while the
    code blocks strictly more than that -- `sed -n`, a flagless `sed` at a
    command head, and any pipe stage in a command carrying neither `grep` nor
    `echo`. An agent that finds the guidance wrong starts working around the
    guard, so a guard whose published rule is narrower than its real one is a
    defect even when the blocking behaviour is correct.

    DBF: the missing guard was that NOTHING checked guidance against behaviour.
    These tests are that guard. Each asserts the real verdict AND that the
    guidance mentions the case, so changing one without the other fails.
    """

    @pytest.fixture
    def handler(self):
        return SedBlockerHandler()

    @staticmethod
    def _bash(command: str) -> dict:
        return {"tool_name": "Bash", "tool_input": {"command": command}}

    def test_quiet_flag_is_blocked_and_guidance_says_so(self, handler):
        """`sed -n` cannot write, and is blocked anyway. The guidance must admit it."""
        assert handler.matches(self._bash("sed -n '1,20p' /workspace/PLAN.md")) is True

        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "-n" in guidance, "guidance must name the quiet flag it blocks"

    def test_command_head_without_flags_is_blocked_and_guidance_says_so(self, handler):
        """A bare `sed` at a command head is blocked regardless of arguments."""
        assert handler.matches(self._bash("sed 's/x/y/' /workspace/file.txt")) is True

        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "command HEAD" in guidance or "command head" in guidance

    def test_pipe_stage_with_grep_is_allowed(self, handler):
        """The one shape the old guidance documented -- still true, still allowed."""
        assert handler.matches(self._bash("cat f | sed 's/x/y/' | grep z")) is False

    def test_pipe_stage_without_grep_or_echo_is_blocked(self, handler):
        """The surprising half, and the reason the old guidance misled.

        Neither this nor the grep form can modify a file. They differ only by
        whether a `grep`/`echo` appears elsewhere in the command, which the old
        guidance never hinted at -- its single example happened to be the
        allowed one, so the boundary was invisible.
        """
        assert handler.matches(self._bash("cat f | sed 's/x/y/' | wc -l")) is True

    def test_guidance_states_the_grep_echo_condition_with_its_counterexample(self, handler):
        """A rule stated only by a passing example teaches the wrong boundary."""
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert (
            "wc -l" in guidance
        ), "guidance must give the DENIED counter-example, not only the allowed one"
        assert "grep" in guidance and "echo" in guidance


class TestStdoutOnlyFlagDenyIsDeliberate:
    """A `sed -n` / `sed -e` deny must say it is deliberate and name the substitutes.

    Plan 00362 Task 1.5 (client report section 5): `sed -n '600,640p' file`
    cannot write a file, and a client read the generic deny as a false
    positive because the handler documentation said read-only sed was
    allowed. The rule is NOT weakened -- `-n` and `-i` differ by one
    character -- but the deny message for a flag cluster that only reads
    must explain that, and hand over the two working replacements: `Read`
    with `offset`/`limit`, and `awk 'NR>=a && NR<=b' file`.
    """

    @pytest.fixture
    def handler(self):
        return SedBlockerHandler()

    @staticmethod
    def _bash(command: str, transcript_path: str | None = None) -> dict:
        hook_input: dict = {"tool_name": "Bash", "tool_input": {"command": command}}
        if transcript_path is not None:
            hook_input["transcript_path"] = transcript_path
        return hook_input

    def test_quiet_flag_deny_says_it_is_deliberate(self, handler):
        result = handler.handle(self._bash("sed -n '600,640p' /workspace/big.py"))

        assert result.decision == "deny"
        assert "deliberate" in result.reason.lower()
        assert "one character" in result.reason

    def test_quiet_flag_deny_names_both_replacements(self, handler):
        result = handler.handle(self._bash("sed -n '600,640p' /workspace/big.py"))

        assert "Read" in result.reason
        assert "offset" in result.reason and "limit" in result.reason
        assert "awk 'NR>=600 && NR<=640'" in result.reason

    def test_script_flag_deny_carries_the_same_note(self, handler):
        """`sed -e 's/x/y/' file` also only writes to stdout; same note."""
        result = handler.handle(self._bash("sed -e 's/x/y/' /workspace/big.py"))

        assert "deliberate" in result.reason.lower()
        assert "awk 'NR>=" in result.reason

    def test_note_survives_the_terse_repeat_fire(self, handler):
        """The second fire for the same agent is terse, but the note is the
        part of the message that stops the agent re-trying, so it stays."""
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._bash("sed -n '1,5p' f", transcript_path))
        result = handler.handle(self._bash("sed -n '1,5p' f", transcript_path))

        assert "WHY BANNED" not in result.reason
        assert "deliberate" in result.reason.lower()
        assert "offset" in result.reason

    def test_in_place_flag_deny_does_not_claim_to_be_read_only(self, handler):
        """`sed -i` really writes; the read-only note would be a lie there."""
        result = handler.handle(self._bash("sed -i 's/x/y/' /workspace/big.py"))

        assert "deliberate" not in result.reason.lower()
        assert "awk 'NR>=" not in result.reason

    def test_in_place_with_quiet_flag_is_a_real_write(self, handler):
        """`sed -ni` rewrites the file; the note is for stdout-only shapes."""
        result = handler.handle(self._bash("sed -ni 's/x/y/p' /workspace/big.py"))

        assert "awk 'NR>=" not in result.reason

    def test_guidance_names_the_awk_replacement(self, handler):
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "awk 'NR>=" in guidance
        assert "offset" in guidance

    def test_guidance_and_docstring_do_not_promise_read_only_sed(self, handler):
        """The class docstring is what a code reader sees; it must not
        repeat the 'read-only sed is acceptable' claim the report tripped on."""
        docstring = SedBlockerHandler.__doc__ or ""
        assert "is acceptable" not in docstring
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "read-only pipelines are allowed" not in guidance.lower()


class TestHeredocWrittenShellScripts:
    """A shell script written BY HEREDOC must be judged like one written by `Write`.

    Plan 00260 Task 1.5. The handler's Write branch blocks a `.sh`/`.bash` file
    whose content contains sed. The Bash branch is meant to agree, but
    `_SED_AS_COMMAND_HEAD` is compiled with `re.IGNORECASE` only, so its `^` is
    start-of-STRING. A flagless `sed` on its own line inside a heredoc body sits
    at start-of-LINE and matches neither that pattern nor
    `_SED_WITH_EXECUTION_FLAG` -- so the heredoc route writes a script the Write
    route would have refused.

    The flagged spelling (`sed -i`) IS still caught, because that pattern is
    position-independent. That asymmetry is what makes the gap easy to miss:
    the obvious probe passes.

    The naive fix -- adding `re.MULTILINE` -- is what the third test guards
    against. It would also block a heredoc writing MARKDOWN, and the handler's
    own guidance promises that sed mentioned in `.md` documentation is allowed.
    Widening a guard until it blocks documentation is how a guard gets disabled.
    """

    @pytest.fixture
    def handler(self):
        return SedBlockerHandler()

    @staticmethod
    def _bash(command: str) -> dict:
        return {"tool_name": "Bash", "tool_input": {"command": command}}

    _FLAGLESS_SCRIPT_HEREDOC = (
        "cat > deploy.sh <<'EOF'\n#!/bin/bash\nsed 's/old/new/' input.txt > output.txt\nEOF"
    )

    _FLAGGED_SCRIPT_HEREDOC = (
        "cat > deploy.sh <<'EOF'\n#!/bin/bash\nsed -i 's/old/new/' input.txt\nEOF"
    )

    _MARKDOWN_HEREDOC = (
        "cat > NOTES.md <<'EOF'\n"
        "# Stream editors\n"
        "\n"
        "sed is blocked in this project because it is easy to get wrong.\n"
        "Use the Edit tool instead.\n"
        "EOF"
    )

    def test_flagless_sed_in_a_heredoc_written_script_is_blocked(self, handler):
        """The gap: this writes a .sh containing sed, which `Write` would refuse."""
        assert handler.matches(self._bash(self._FLAGLESS_SCRIPT_HEREDOC)) is True

    def test_flagged_sed_in_a_heredoc_written_script_is_blocked(self, handler):
        """Control: proves the flag pattern is position-independent already.

        This one passed before the fix too. Keeping it pins the asymmetry so a
        future change cannot quietly lose the half that already worked.
        """
        assert handler.matches(self._bash(self._FLAGGED_SCRIPT_HEREDOC)) is True

    def test_bare_word_in_an_unrelated_command_is_blocked(self, handler):
        """Deny-by-default, demonstrated where a pattern list would predict 'allowed'.

        No `-i`, no command-head position, no pipe stage, no xargs. Under the old
        guidance's list-of-blocked-shapes framing an agent would confidently
        expect this to pass. It does not.
        """
        assert handler.matches(self._bash("python3 -c \"print('sed')\"")) is True

    def test_xargs_without_a_flag_is_blocked(self, handler):
        """Also unlisted by the old framing, also blocked."""
        assert handler.matches(self._bash("xargs sed 's/a/b/' file.txt")) is True

    def test_word_inside_a_filename_is_not_blocked(self, handler):
        """The boundary of deny-by-default: it matches the WORD, not substrings.

        Included so the rule is not over-stated in the other direction --
        `sed_notes.txt` contains the letters but not the word.
        """
        assert handler.matches(self._bash("ls sed_notes.txt")) is False

    def test_guidance_states_deny_by_default_not_a_pattern_list(self, handler):
        """The framing itself is the thing under test.

        A list of blocked shapes and a deny-by-default rule with exemptions are
        not two wordings of one rule -- they make opposite predictions about
        every case nobody thought to list. The guidance must say which it is.
        """
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "DENY-BY-DEFAULT" in guidance
        assert "exemption" in guidance.lower()

    def test_guidance_admits_the_bash_md_exemption_is_narrower_than_write(self, handler):
        """The guidance must not promise the Bash route a blanket `.md` allowance
        it does not have.

        Plan 00260 Task 3.1 landed the redirect-target parsing: a Bash
        heredoc/redirect whose ONLY target is `.md`, with its sed text never
        EXECUTED, is now allowed -- but `Write` allows every `.md` path
        unconditionally, and the guidance must say the Bash exemption is the
        narrower of the two rather than claiming parity.

        This is the same guard shape as the rest of this file: verdict and
        guidance asserted together, so neither can drift alone.
        """
        # The behaviour the guidance must now describe honestly.
        assert handler.matches(self._bash(self._MARKDOWN_HEREDOC)) is False

        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "Write` tool" in guidance
        assert "heredoc" in guidance
        assert "NARROWER" in guidance, "guidance must say the Bash .md exemption is narrower"

    def test_guidance_gives_the_allowed_bash_markdown_form(self, handler):
        """Naming only the denial teaches avoidance; name the working route too.

        `echo` carries the command into `_is_safe_readonly_command`, so an
        echo-redirect to markdown genuinely is allowed. Stating that keeps the
        guidance a map rather than a warning.
        """
        assert handler.matches(self._bash("echo 'avoid sed' > NOTES.md")) is False

        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "echo 'avoid sed' > NOTES.md" in guidance

    def test_markdown_heredoc_mentioning_sed_is_not_blocked(self, handler):
        """`.md` documentation mentioning sed must be writable by EITHER route.

        `get_claude_md()` promises sed is allowed in `.md` documentation files.
        That promise now holds for `Write` AND for a Bash heredoc whose only
        target is `.md` and whose sed text is never executed. Documenting the
        rule must not trip the rule -- this repository writes exactly such
        prose, and a guard that blocks its own documentation is one an agent
        learns to route around.
        """
        assert handler.matches(self._bash(self._MARKDOWN_HEREDOC)) is False

    def test_unquoted_heredoc_that_executes_sed_via_substitution_stays_blocked(self, handler):
        """The `.md`-only exemption must not launder a genuinely EXECUTED sed.

        An unquoted heredoc delimiter still expands `$(...)`, so this body
        really does run `sed -i` -- the redirect target being `.md` must not
        rescue it.
        """
        command = "cat > x.md <<EOF\n$(sed -i 's/a/b/' real.py)\nEOF"
        assert handler.matches(self._bash(command)) is True

    def test_heredoc_piped_to_an_interpreter_stays_blocked(self, handler):
        """A heredoc fed to `bash` is not a write at all -- the body runs.

        No redirect names a `.md` target here, so the exemption never has
        anything to grant, and the sed mention in the body is denied same as
        any other unexempted command.
        """
        command = "cat <<'EOF' | bash\nsed -i 's/a/b/' real.py\nEOF"
        assert handler.matches(self._bash(command)) is True

    def test_mixed_tee_target_with_a_non_markdown_file_stays_blocked(self, handler):
        """Every AUTHORED destination must be `.md` -- one non-`.md` target
        withholds the exemption from the whole command, `tee` writing every
        operand it names."""
        command = "cat <<'EOF' | tee a.md b.sh\nsed is mentioned here\nEOF"
        assert handler.matches(self._bash(command)) is True

    def test_redirect_then_a_separate_executed_sed_stays_blocked(self, handler):
        """A `.md` redirect followed by a genuinely EXECUTED sed, chained with
        `;`, is two commands -- the first writing `.md` does not exempt the
        second, which runs sed as its own command head."""
        command = "echo notes > x.md; sed -i 's/a/b/' real.py"
        assert handler.matches(self._bash(command)) is True


class TestDeclaredAcceptancePatternsAreProducible:
    """Every declared acceptance pattern must match the reason really produced.

    The release acceptance gate passes a test only when the handler's own
    ``expected_message_patterns`` match the live deny reason. This handler
    declares "forbidden", a word that appears only in ``get_claude_md()`` and
    in NEITHER the verbose nor the terse block -- so three acceptance tests
    could never pass however correctly the handler behaved.
    """

    @pytest.fixture
    def handler(self):
        return SedBlockerHandler()

    def _bash(self, command: str) -> dict:
        return {"tool_name": "Bash", "tool_input": {"command": command}}

    def test_verbose_deny_matches_its_declared_patterns(self, handler) -> None:
        reason = handler.handle(self._bash('sed -e "s/old/new/" /tmp/f.txt')).reason or ""
        declared = next(
            test for test in handler.get_acceptance_tests() if test.title == "sed -e command"
        )
        for pattern in declared.expected_message_patterns:
            assert re.search(pattern, reason), f"{pattern!r} no longer appears in: {reason}"

    def test_terse_deny_matches_its_declared_patterns(self, handler) -> None:
        """The SECOND fire is terse, and the gate can just as easily observe that one."""
        transcript = "/tmp/agent-terse/transcript.jsonl"
        hook_input = self._bash('sed -e "s/old/new/" /tmp/f.txt')
        hook_input["transcript_path"] = transcript
        handler.handle(hook_input)
        reason = handler.handle(hook_input).reason or ""
        declared = next(
            test for test in handler.get_acceptance_tests() if test.title == "sed -e command"
        )
        for pattern in declared.expected_message_patterns:
            assert re.search(pattern, reason), f"{pattern!r} no longer appears in: {reason}"


class TestMarkdownExemptionNeedsTheWholeCommandRead:
    """Plan 00466 N120: the `.md` exemption holds only when every write the
    command makes is known. Text the tokeniser could not read may write
    anything, so it is not provably `.md`."""

    @pytest.fixture
    def handler(self) -> SedBlockerHandler:
        return SedBlockerHandler()

    @staticmethod
    def _bash(command: str) -> dict[str, object]:
        return {"tool_name": "Bash", "tool_input": {"command": command}}

    def test_an_unreadable_tail_withholds_the_exemption(self, handler: SedBlockerHandler) -> None:
        command = "cat > notes.md <<<'about sed'\ncat $'it\\'s' > run.sh"
        assert handler.matches(self._bash(command)) is True

    def test_a_fully_read_markdown_heredoc_keeps_it(self, handler: SedBlockerHandler) -> None:
        command = "cat > notes.md <<'my-notes'\nit's about sed\nmy-notes"
        assert handler.matches(self._bash(command)) is False


class TestCodeModeCdPrefix:
    """Code Mode runs `cd '<dir>' && <cmd>`: the inner command is judged as it is bare."""

    @pytest.mark.parametrize("directory", ["/repo", "/repo/with space"])
    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("sed -i 's/a/b/' file.txt", True),
            ("sed -n '1,5p' file.txt", True),
            ("grep sed file.txt", False),
            ("ls -la", False),
        ],
    )
    def test_the_prefix_does_not_change_the_verdict(
        self, directory: str, command: str, expected: bool
    ) -> None:
        handler = SedBlockerHandler()
        bare = {"tool_name": "Bash", "tool_input": {"command": command}}
        prefixed = {
            "tool_name": "Bash",
            "tool_input": {"command": f"cd '{directory}' && {command}"},
        }
        assert handler.matches(bare) is expected
        assert handler.matches(prefixed) is expected

    @pytest.mark.parametrize("directory", ["/repo", "/repo/with space"])
    @pytest.mark.parametrize("command", ["sed -i 's/a/b/' file.txt", "sed -n '1,5p' file.txt"])
    def test_the_prefixed_deny_names_the_same_rule(self, directory: str, command: str) -> None:
        handler = SedBlockerHandler()
        bare = {"tool_name": "Bash", "tool_input": {"command": command}}
        prefixed = {
            "tool_name": "Bash",
            "tool_input": {"command": f"cd '{directory}' && {command}"},
        }
        bare_result = handler.handle(bare)
        assert bare_result.decision == "deny"
        assert handler.handle(prefixed).rule == bare_result.rule

    @pytest.mark.parametrize("directory", ["/repo/sed notes", "/repo/sed -i dir"])
    def test_a_guard_trigger_inside_the_directory_name_is_allowed(self, directory: str) -> None:
        handler = SedBlockerHandler()
        prefixed = {"tool_name": "Bash", "tool_input": {"command": f"cd '{directory}' && ls"}}
        assert handler.matches(prefixed) is False
