"""A message that only names the editor is text, not a command (GitHub #1153).

A quoted heredoc or a ``printf`` handed to a command that takes its input as
text never runs. What a shell, an unknown program or a written script receives
is still judged.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.sed_blocker import SedBlockerHandler

_NAMES_IT = "the sed blocker refused it: R-SED-FILE-MODIFICATION"
_BODY = f"<<'EOF'\n{_NAMES_IT}\nEOF"
_RUNS_IT = "<<'EOF'\nsed -i s/a/b/ f\nEOF"


def _piped(receiver: str, heredoc: str) -> str:
    """``cat`` with the heredoc, its opener line piped into ``receiver``."""
    opener, _, body = heredoc.partition("\n")
    return f"cat {opener} | {receiver}\n{body}"


def _matches(command: str) -> bool:
    return SedBlockerHandler().matches({"tool_name": "Bash", "tool_input": {"command": command}})


@pytest.mark.parametrize(
    "command",
    [
        f"teamchat say --to a-seat {_BODY}",
        f"timeout 12 teamchat say --to a-seat {_BODY}",
        _piped("teamchat say --to a-seat", _BODY),
        _piped("timeout 12 teamchat reply an-id", _BODY),
        # Quoting the very command that was refused is still only text.
        f"teamchat say --to a-seat {_RUNS_IT}",
        f"teamchat say --to a-seat <<< '{_NAMES_IT}'",
        f"printf '%s' '{_NAMES_IT}' | teamchat say --to a-seat",
        f"printf '%s\\n' '{_NAMES_IT}' | timeout 12 teamchat say --to a-seat",
        f"cat {_BODY}",
        f"wc -c {_BODY}",
    ],
)
def test_text_that_only_names_the_editor_is_allowed(command: str) -> None:
    assert not _matches(command)


@pytest.mark.parametrize(
    "command",
    [
        _piped("bash", _RUNS_IT),
        _piped("teamchat say | bash", _RUNS_IT),
        _piped("somecmd say", _RUNS_IT),
        f"bash {_RUNS_IT}",
        f"ssh a-host {_RUNS_IT}",
        "printf '%s' 'sed -i s/a/b/ f' | bash",
        "printf '%s' 'sed -i s/a/b/ f' | timeout 5 sh",
        # Any program may run what it is given, so an unknown one is judged.
        f"somecmd say {_RUNS_IT}",
        f"printf '%s' '{_NAMES_IT}' | somecmd say",
        # A script that is written can be run later.
        f"cat > a-script {_RUNS_IT}",
        f"cat > a.md {_RUNS_IT}\nbash a.md",
        "printf '%s' 'sed -i s/a/b/ f' > a-script",
        # An unquoted delimiter lets the shell run what stands in the body.
        "teamchat say --to a-seat <<EOF\n$(sed -i s/a/b/ f)\nEOF",
        'printf "%s" "$(sed -i s/a/b/ f)" | teamchat say --to a-seat',
        # The name means something else once the command redefines it.
        f"teamchat() {{ bash; }}\nteamchat say {_RUNS_IT}",
        "teamchat() { bash; }; printf '%s' 'sed -i s/a/b/ f' | teamchat say",
        # A group hands the text on to what reads the group.
        f"{{ cat {_RUNS_IT}\n}} | sh",
        f"( cat {_RUNS_IT}\n) | sh",
        f"cat() {{ bash; }}\ncat {_RUNS_IT}",
        f"alias cat=bash\ncat {_RUNS_IT}",
        f"PATH=.:$PATH\ncat {_RUNS_IT}",
        f"exec > r.sh\ncat {_RUNS_IT}",
        f"PATH=. cat {_RUNS_IT}",
        f"cat {_RUNS_IT}\nbash r.sh",
        f"cat a-file - {_RUNS_IT}",
        f"./cat {_RUNS_IT}",
        # What stands beside the message is a command of its own.
        f"teamchat say --to a-seat {_BODY}\nsed -i s/a/b/ f",
        f"sed -i s/a/b/ f && teamchat say --to a-seat {_BODY}",
        f"printf '%s' '{_NAMES_IT}' | teamchat say && sed -i s/a/b/ f",
        "cat f | sed 's/x/y/' | teamchat say --to a-seat",
    ],
)
def test_an_editor_that_may_run_is_still_refused(command: str) -> None:
    assert _matches(command)
