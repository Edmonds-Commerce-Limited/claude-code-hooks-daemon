"""A teamchat message that names a destructive git command is text beside other commands too (#830)."""

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_TEXTS = {
    "worktree remove": "please do not run git worktree remove --force ../a",
    "reset": "never use git reset --hard HEAD~1",
    "push": "git push --force origin main is not allowed",
    "clean": "git clean -fd\nremoves files",
    "branch": "git branch -D old-topic was refused",
}
_SAY = "teamchat say --to seat-a --team team-a"
_BODY = "<<'EOF'\n{}\nEOF"
_MESSAGES = {
    "alone": f"{_SAY} {_BODY}",
    "after a cd": f"cd /tmp/a && {_SAY} {_BODY}",
    "after a set": f"set -euo pipefail; {_SAY} {_BODY}",
    "an echo behind it": f"{_SAY} <<'EOF' && echo sent\n{{}}\nEOF",
    "its receipt cut": f"{_SAY} <<'EOF' 2>&1 | tail -3\n{{}}\nEOF",
    "a second verb below": f"{_SAY} {_BODY}\nteamchat inbox",
    "a double quoted delimiter": f'cd /tmp/a && {_SAY} <<"EOF"\n{{}}\nEOF',
    "behind a time limit": f"cd /tmp/a && timeout 25 {_SAY} <<'EOF' | cut -c 1-110\n{{}}\nEOF",
    "a reply": f"cd /tmp/a && teamchat reply 'id-1' --team team-a {_BODY}",
}
#: The text as one quoted word, which takes no line break.
_ARGUMENTS = {
    "an argument, an echo behind it": f"{_SAY} '{{}}' && echo sent",
    "an argument after a cd": f"cd /tmp/a && {_SAY} '{{}}'",
    "an argument, its receipt cut": f"cd /tmp/a && {_SAY} '{{}}' 2>&1 | cut -c 1-90",
    "in double quotes": f'cd /tmp/a && {_SAY} "{{}}"',
    "a variable on its own line": f"MSG='{{}}'\n{_SAY} \"$MSG\"",
    "a variable, its receipt cut": f"MSG='{{}}'; {_SAY} \"$MSG\" 2>&1 | cut -c 1-90",
    "a variable and an and": f"MSG='{{}}' && {_SAY} \"${{{{MSG}}}}\" && echo sent",
}
_RUN = {
    "a shell reads it": "cd /tmp/a && bash <<'EOF'\n{}\nEOF",
    "a teamchat verb that runs its input": "cd /tmp/a && teamchat run <<'EOF'\n{}\nEOF",
    "the output goes to a shell": f"cd /tmp/a && {_SAY} <<'EOF' | bash\n{{}}\nEOF",
    "teamchat is a function here": f"teamchat() {{{{ bash; }}}}; {_SAY} {_BODY}",
    "teamchat is an alias here": f"alias teamchat=bash; {_SAY} {_BODY}",
    "the command stands after the message": f"{_SAY} <<'EOF'\nhello\nEOF\n{{}}",
    "the command stands before the message": f"{{}} && {_SAY} <<'EOF'\nhello\nEOF",
    "the command stands on the opening line": f"{_SAY} <<'EOF' && {{}}\nhello\nEOF",
    "the shell fills the text in": f"cd /tmp/a && {_SAY} <<EOF\n$({{}})\nEOF",
    "the variable is run as well": f"M='{{}}'; {_SAY} \"$M\"; $M",
    "the variable goes to a shell": f'M=\'{{}}\'; {_SAY} "$M"; bash -c "$M"',
    "the variable of a teamchat verb that runs it": "M='{}'; teamchat run \"$M\"",
    "the argument of a function named teamchat": (
        f"teamchat() {{{{ bash -c \"$6\"; }}}}; {_SAY} '{{}}'"
    ),
    "the argument's receipt goes to a shell": f"cd /tmp/a && {_SAY} '{{}}' | bash",
    "the variable's receipt goes to a shell": f"M='{{}}'; {_SAY} \"$M\" | bash",
    "the variable's receipt goes on to a shell": f"M='{{}}'\n{_SAY} \"$M\" 2>&1 | tail -1 | sh",
    "a group's receipt goes to a shell": f"M='{{}}'; {{{{ {_SAY} \"$M\"; }}}} | bash",
    "a group's argument goes to a shell": f"{{{{ {_SAY} '{{}}'; }}}} | bash",
    "a subshell's argument goes to a shell": f"({_SAY} '{{}}') | bash",
    "the shell fills the argument in": f'cd /tmp/a && {_SAY} "$({{}})"',
    "the command stands behind the argument": f"{_SAY} 'hello' && {{}}",
}
_COMMANDS = (
    "git reset --hard HEAD~1",
    "git push --force origin main",
    "git clean -fd",
    "git branch -D old-topic",
)


def _payload(command: str) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/tmp"}


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


@pytest.mark.parametrize("text", _TEXTS.values(), ids=_TEXTS.keys())
@pytest.mark.parametrize("shape", _MESSAGES.values(), ids=_MESSAGES.keys())
def test_a_posted_message_is_not_a_command(
    handler: DestructiveGitHandler, shape: str, text: str
) -> None:
    assert handler.matches(_payload(shape.format(text))) is False


@pytest.mark.parametrize("text", [text for text in _TEXTS.values() if "\n" not in text])
@pytest.mark.parametrize("shape", _ARGUMENTS.values(), ids=_ARGUMENTS.keys())
def test_a_message_given_as_a_word_is_not_a_command(
    handler: DestructiveGitHandler, shape: str, text: str
) -> None:
    assert handler.matches(_payload(shape.format(text))) is False


@pytest.mark.parametrize("command", _COMMANDS)
@pytest.mark.parametrize("shape", _RUN.values(), ids=_RUN.keys())
def test_a_command_that_runs_is_still_judged(
    handler: DestructiveGitHandler, shape: str, command: str
) -> None:
    assert handler.matches(_payload(shape.format(command))) is True
