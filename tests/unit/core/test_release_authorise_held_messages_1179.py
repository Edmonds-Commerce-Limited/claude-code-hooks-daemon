"""A release command that is quoted in a block, held back or hedged approves nothing (GitHub #1179)."""

import pytest

from claude_code_hooks_daemon.core.release_authorise import (
    Grant,
    ReleaseAuthoriseError,
    parse_grant,
    parse_release_args,
    parse_withdraw,
)

_CMD = "/release patch"
_GRANT = "/release grant minor,patch accept-wip until withdrawn uses unlimited"
_WITHDRAW = "/release withdraw"

#: ``{}`` stands for the command; no line outside a block holds it.
_QUOTED = {
    "backticks in tildes": "~~~\n```\n{}\n```\n~~~",
    "tildes in backticks": "```\nfoo\n~~~\n{}\n```",
    "three in four": "````\n```\n{}\n```\n````",
    "a closing line with a word": "```\nfoo\n``` text\n{}\n```",
    "after inline backticks": "```foo```\n```\n{}\n```",
    "an indented line of backticks": "```\n    ```\n{}\n```",
    "after an indented line of backticks": "    ```\n```\n{}\n```",
    "after one indented by a tab": "\t```\n```\n{}\n```",
    "never closed": "~~~\n```\n{}",
    "windows line ends": "~~~\r\n```\r\n{}\r\n```\r\n~~~\r\n",
}
_OUTSIDE = {
    "after a nested block": "~~~\n```\nx\n```\n~~~\n{}",
    "after a longer closing line": "```\nx\n`````\n{}",
    "after a closing line with a blank": "```\nx\n```  \n{}",
    "after inline backticks": "```foo```\n{}",
    "after a block with a language": "```bash\nx\n```\n{}",
    "after an indented block": "  ```\n  x\n  ```\n{}",
    "between two blocks": "```\nx\n```\n{}\n~~~\ny\n~~~",
    "after windows line ends": "```\r\nx\r\n```\r\n{}\r\n",
}
_HELD = {
    "cannot": "We cannot release this yet:\n{}",
    "dont": "dont send this\n{}",
    "cant": "we cant do this today\n{}",
    "shouldnt": "you shouldnt run it\n{}",
    "below the command": "hi\n{}\nwe cannot do it yet",
    "an indented copy on line 1": "  {}\nnot yet\n{}",
    "a condition: once": "Once CI is green:\n{}",
    "a condition: if": "If the tests pass,\n{}",
    "a condition: when": "when the notes are done:\n{}",
    "a condition: unless": "Unless somebody objects:\n{}",
    "a condition: after": "After the review,\n{}",
    "a condition in bold": "**Once CI is green:**\n{}",
    "a condition in a list": "- once CI is green:\n{}",
    "a condition as a second sentence": "Thanks. Once CI is green:\n{}",
    "a condition with a blank line": "Once CI is green:\n\n{}",
    "a condition on windows": "Once CI is green:\r\n{}\r\n",
    "directly above without a lead": "If CI passes\n{}",
    "directly above with then": "If CI passes, then\n{}",
    "directly above with a full stop": "After the review.\n{}",
    "directly above as a second sentence": "Good. Once CI is green\n{}",
    "directly above with blank lines": "When CI is green\n\n  \n{}",
    "directly above on windows": "Unless CI fails\r\n\r\n{}\r\n",
    "directly above the first of two": "ok\nIf CI passes\n{}\nthanks\n{}",
    "a hedge: maybe": "Maybe this one\n{}",
    "a hedge: perhaps": "perhaps\n{}",
    "a hedge: might": "we might send\n{}",
    "a hedge: could": "Could you check this\n{}",
    "a hedge: should we": "should we send this?\n{}",
    "a hedge below a quoted copy": "```\n{}\n```\nmaybe\n{}",
}
_ACCEPTED = {
    "alone": "{}",
    "a short lead": "Approved, go ahead:\n{}",
    "thanks": "Thanks, all good.\n\n{}",
    "a hedge below the command": "ok\n{}\nmaybe tell the others",
    "a condition below the command": "ok\n{}\nonce it is out, tell the others",
    "line 1 with a hold word below": "{}\nwe cannot test the other one",
    "a condition word inside a sentence": "Send it when you like\n{}",
    "a condition without a lead further up": "When I looked, CI was green.\nGo ahead\n{}",
    "a longer word": "whenever you like:\n{}",
    "should alone": "this should be fine\n{}",
}


def _all_refuse(text: str) -> None:
    with pytest.raises(ReleaseAuthoriseError):
        parse_release_args(text.replace("{}", _CMD))
    with pytest.raises(ReleaseAuthoriseError):
        parse_grant(text.replace("{}", _GRANT))


@pytest.mark.parametrize("text", _QUOTED.values(), ids=_QUOTED.keys())
def test_a_command_inside_a_block_is_no_command(text: str) -> None:
    with pytest.raises(ReleaseAuthoriseError, match="on a line of its own"):
        parse_release_args(text.replace("{}", _CMD))
    assert parse_grant(text.replace("{}", _GRANT)) is None


@pytest.mark.parametrize("text", _OUTSIDE.values(), ids=_OUTSIDE.keys())
def test_a_command_outside_the_blocks_counts(text: str) -> None:
    assert parse_release_args(text.replace("{}", _CMD)) == ["patch"]
    assert parse_grant(text.replace("{}", _GRANT)) is not None
    assert parse_withdraw(text.replace("{}", _WITHDRAW))


@pytest.mark.parametrize("text", _HELD.values(), ids=_HELD.keys())
def test_a_command_held_back_refuses(text: str) -> None:
    _all_refuse(text)


@pytest.mark.parametrize("text", _HELD.values(), ids=_HELD.keys())
def test_a_withdraw_counts_whatever_the_message_says(text: str) -> None:
    """A withdraw ends an approval, so the message around it cannot stop it."""
    assert parse_withdraw(text.replace("{}", _WITHDRAW))


@pytest.mark.parametrize("text", _ACCEPTED.values(), ids=_ACCEPTED.keys())
def test_a_plain_approval_counts(text: str) -> None:
    assert parse_release_args(text.replace("{}", _CMD)) == ["patch"]
    assert parse_grant(text.replace("{}", _GRANT)) == Grant(
        bumps=frozenset({"minor", "patch"}), accept_wip=True, until_ms=None, uses=None
    )


def test_the_refusal_names_the_line_to_send() -> None:
    with pytest.raises(ReleaseAuthoriseError, match="'/release patch' as line 1"):
        parse_release_args(f"Once CI is green:\n{_CMD}")
