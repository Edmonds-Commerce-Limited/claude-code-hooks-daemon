"""A message that only quotes a git command is allowed by every route that only posts or prints it.

The text may sit in a variable that is printed, piped or handed over as a here-string, and
the verb may stand in a loop or an ``if``. Where the text may reach a shell it is refused.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_TOLD = "m='we never run git push --force here'\n"
_HARMLESS = [
    _TOLD + 'teamchat say --to a "$m"',
    _TOLD + 'echo "$m" | teamchat say --to a --team t',
    _TOLD + 'echo "$m" | timeout 25 teamchat say --to a --team t | cut -c 1-90',
    _TOLD + "printf '%s\\n' \"$m\" | teamchat say --to a --team t",
    _TOLD + "printf '%s\\n' 'Hello' \"$m\" | teamchat say --to a --team t",
    _TOLD + 'for s in a b; do teamchat say --to "$s" --team t "$m"; done',
    _TOLD + 'for s in a b; do echo "$m" | teamchat say --to "$s" --team t; done',
    _TOLD + 'if true; then echo "$m" | teamchat say --to a --team t; fi',
    _TOLD + 'teamchat say --to a --team t <<< "$m"',
    _TOLD + 'echo "$m"',
    "teamchat work add --team t --what 'never git push --force'",
    "for s in a b; do teamchat say --to \"$s\" --team t <<'EOF'\nnever git push --force\nEOF\ndone",
    "if true; then teamchat say --to a --team t 'never git push --force'; fi",
    _TOLD + 'gh issue create --title "$m" --body x',
    _TOLD + 'url=$(gh issue create --title "$m" --body x) && echo "$url"',
    _TOLD + 'url="$(gh pr create --title x --body "$m")"',
    _TOLD + 'echo "$m"; for f in a b; do cat "$f"; done | bash',
    "echo 'never git push --force'; if true; then cat x; fi | bash",
    _TOLD + '{ echo "$m"; date; } 2>&1 | cat',
]
_HARMFUL = [
    _TOLD + 'url=$(gh issue create --title "$m" --body x; $m)',
    _TOLD + 'url=$(gh issue create --title "$m" --body x | bash)',
    _TOLD + 'url=$(gh issue create --title "$m" --body "$($m)")',
    _TOLD + 'url=$(echo "$m") && $url',
    "{ true; echo 'git push --force'; } | bash",
    "{ echo 'git push --force'; true; } | bash",
    "(true; echo 'git push --force') | bash",
    "if true; then echo 'git push --force'; fi | bash",
    "f() { echo 'git push --force'; }; f | bash",
    "eval \"$(true; echo 'git push --force')\"",
    "{ { echo 'git push --force'; }; date; } | bash",
    "case a in a) { if true; then echo 'git push --force'; fi; };; esac | bash",
    "case a in b) date;; a) if true; then echo 'git push --force'; fi; date;; esac | bash",
    "{ f() { date; }; echo 'git push --force'; date; } | bash",
    "{ echo 'git push --force'; date; } 2>&1 | bash",
    "for f in a; do if true; then echo 'git push --force'; fi; done | bash",
    _TOLD + '{ echo "$m"; date; } > x.sh; bash x.sh',
    _TOLD + 'for f in a; do echo "$m"; done >> x.sh; bash x.sh',
    _TOLD + 'for f in a; do echo "$m"; done | tee x.sh; if true; then bash x.sh; fi',
    _TOLD + 'case a in a) { echo "$m" | cat; }; bash x.sh;; esac | tee x.sh',
    _TOLD + 'echo "$m" | teamchat say --to a --team t | bash',
    _TOLD + 'echo "$m" | bash',
    "m='git push --force'\n" + 'echo "$m" | teamchat say --to a --team t; $m',
    "m='git push --force'\n" + 'echo "$m" | teamchat say --to a --team t; eval "$m"',
    "m='git push --force'\n" + 'echo "$m" > x.sh | teamchat say --to a --team t; bash x.sh',
    "m='git push --force'\n" + 'printf -v c "$m" | teamchat say --to a; eval "$c"',
    "m='git push --force'\n" + '(echo "$m"; teamchat say --to a) | bash',
    "m='git push --force'\n" + 'eval "$(echo "$m")"; teamchat say --to a hi',
    "m='git push --force'\n" + 'teamchat() { bash; }; echo "$m" | teamchat say --to a',
    "m='git push --force'\n" + 'alias teamchat=bash; echo "$m" | teamchat say --to a',
    "m='git push --force'\n" + 'for s in a b; do echo "$m" | teamchat say --to a; done | bash',
    "m='git push --force'\n" + 'if true; then echo "$m"; fi | bash; teamchat say --to a hi',
    "m='git push --force'\n" + 'bash <(echo "$m"); teamchat say --to a hi',
    "m='git push --force'\n" + 'echo "$m" | tee >(bash) | teamchat say --to a',
    "m='git push --force'\n" + 'export m; echo "$m" | teamchat say --to a; bash -c "\\$m"',
    "m='git push --force'\n" + "export m; echo \"$m\" | teamchat say --to a; bash -c '$m'",
    "m='git push --force'\n" + 'cat <<EOF | bash\n$m\nEOF\necho "$m" | teamchat say --to a',
]


def _verdict(command: str, cwd: Path) -> Decision:
    handler = DestructiveGitHandler()
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    return handler.handle(payload).decision if handler.matches(payload) else Decision.ALLOW


@pytest.mark.parametrize("command", _HARMLESS)
def test_a_quoted_command_that_is_only_told_is_allowed(command: str, tmp_path: Path) -> None:
    assert _verdict(command, tmp_path) is Decision.ALLOW


@pytest.mark.parametrize("command", _HARMFUL)
def test_a_text_that_may_reach_a_shell_is_refused(command: str, tmp_path: Path) -> None:
    assert _verdict(command, tmp_path) is Decision.DENY
