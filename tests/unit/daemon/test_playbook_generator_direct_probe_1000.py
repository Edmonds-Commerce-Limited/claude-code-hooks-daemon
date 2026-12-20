"""A context test the session's own chain may drop gets a direct check (GitHub #1000, gap 2).

At session start the chain can stop at its dispatch budget. The handlers that had
not finished are named in a ``did not finish: ... (their output is dropped)``
notice, and their advisories never reach the session, so an OBSERVABLE test that is
verified by seeing one cannot be observed. The playbook therefore prints, for each
context test on an event a bare payload can drive, the ``probe --only`` command that
runs that handler alone, keyed by its config key (``--only`` takes the config key,
not the class name the playbook heads the handler with). It also tells the tester
what a ``did not finish`` notice naming the handler means.
"""

from __future__ import annotations

import json

import pytest

from claude_code_hooks_daemon.core import AcceptanceTest, Decision
from claude_code_hooks_daemon.core.acceptance_test import TestType
from claude_code_hooks_daemon.daemon.playbook_generator import (
    PlaybookGenerator,
    direct_probe_command,
)
from claude_code_hooks_daemon.handlers.registry import HandlerRegistry


def _test(test_type: TestType) -> AcceptanceTest:
    return AcceptanceTest(
        title="x - y",
        command='echo "test"',
        description="d",
        expected_decision=Decision.ALLOW,
        expected_message_patterns=[],
        test_type=test_type,
    )


class TestTheCommand:
    @pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit"])
    def test_a_context_test_on_a_drivable_event_gets_one(self, event: str) -> None:
        command = direct_probe_command(
            "SecretFileHygieneCheckerHandler", event, _test(TestType.CONTEXT)
        )
        assert command is not None
        assert f"probe {event} --json " in command
        assert command.endswith("--only secret_file_hygiene_checker")

    def test_the_payload_is_valid_json(self) -> None:
        command = direct_probe_command(
            "SecretFileHygieneCheckerHandler", "SessionStart", _test(TestType.CONTEXT)
        )
        assert command is not None
        payload = command.split("--json '", 1)[1].split("'", 1)[0]
        assert json.loads(payload) == {"source": "startup"}

    def test_a_blocking_test_gets_none(self) -> None:
        assert (
            direct_probe_command("DestructiveGitHandler", "SessionStart", _test(TestType.BLOCKING))
            is None
        )

    def test_an_event_a_bare_payload_cannot_drive_gets_none(self) -> None:
        assert direct_probe_command("XHandler", "PostToolUse", _test(TestType.CONTEXT)) is None
        assert direct_probe_command("XHandler", "Stop", _test(TestType.CONTEXT)) is None


def _generator() -> PlaybookGenerator:
    registry = HandlerRegistry()
    registry.discover()
    return PlaybookGenerator(config={}, registry=registry)


class TestThePlaybookCarriesIt:
    def test_the_markdown_prints_the_direct_check(self) -> None:
        markdown = _generator().generate_markdown(include_disabled=True)
        assert "**Direct check**" in markdown
        assert "--only secret_file_hygiene_checker" in markdown

    def test_the_instructions_say_what_a_dropped_handler_means(self) -> None:
        markdown = _generator().generate_markdown(include_disabled=True)
        assert "did not finish:" in markdown
        assert "not a FAIL" in markdown

    def test_the_json_carries_it_for_a_harness(self) -> None:
        blocks = _generator().generate_json(include_disabled=True, filter_handler="hygiene")
        [block] = [b for b in blocks if b["title"].startswith("secret_file_hygiene_checker")]
        assert block["direct_probe"].endswith("--only secret_file_hygiene_checker")

    def test_the_json_carries_null_where_there_is_none(self) -> None:
        blocks = _generator().generate_json(include_disabled=True, filter_handler="destructive")
        assert blocks and all(b["direct_probe"] is None for b in blocks)
