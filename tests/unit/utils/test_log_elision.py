"""Eliding runtime arguments out of a log record (Plan 00403 Task 1.5).

`bin/hooks-daemon bug-report` captures the last 100 daemon log lines into a
report the reporter is then invited to share on a PUBLIC tracker. Scrubbing
rewrites the project root, `$HOME` and the hostname, and that is not nearly
enough: running the scrubbed command against this repository and reading the
result showed whole `hook_input` payloads in the window — the verbatim Bash
command, `session_name` (free text a user wrote), `session_id`, `prompt_id`
and `tool_use_id` — none of which a path rule touches.

The split this module rests on is available by CONSTRUCTION rather than by
guessing what content looks like:

``the template is ours, the arguments are the client's``
    `logger.debug("PRE_TOOL_USE hook_input:\\n%s", json.dumps(payload))` has a
    developer-authored format string and a runtime value. The daemon logs
    `%s`-style at 341 of its 368 call sites, so the two stay separable right
    up to the moment a record is rendered.

``a payload is a structure; a daemon fact is a short scalar``
    Handler names, event types, counts and durations are what the other 339
    sites interpolate, and they are what makes the window worth reading. A
    dict or a list is a payload whatever its size, and an over-long string is
    a dump whatever its type. Neither test asks what the value MEANS.
"""

from __future__ import annotations

import logging

import pytest

from claude_code_hooks_daemon.daemon.memory_log_handler import MemoryLogHandler
from claude_code_hooks_daemon.utils.log_elision import (
    ELIDED_ID,
    MAX_INLINE_ARGUMENT_LENGTH,
    elide_record_arguments,
)


def _record(msg: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord(
        name="claude_code_hooks_daemon.core.router",
        level=logging.DEBUG,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=args or None,
        exc_info=None,
    )


class TestADaemonFactSurvives:
    """The window is only worth capturing if it still says what happened."""

    def test_a_short_string_argument_is_kept(self) -> None:
        record = _record("Routing %s event to chain with %d handlers", "PreToolUse", 63)

        assert elide_record_arguments(record).getMessage() == (
            "Routing PreToolUse event to chain with 63 handlers"
        )

    @pytest.mark.parametrize("value", [0, -1, 63, 2.16, True, False, None])
    def test_a_scalar_argument_is_kept(self, value: object) -> None:
        record = _record("value=%s", value)

        assert str(value) in elide_record_arguments(record).getMessage()

    def test_an_integer_argument_stays_an_integer(self) -> None:
        """A `%d` placeholder raises if its argument is replaced with text."""
        record = _record("Request processed in %dms", 2)

        assert elide_record_arguments(record).getMessage() == "Request processed in 2ms"

    def test_a_record_with_no_arguments_is_returned_unchanged(self) -> None:
        record = _record("Daemon started")

        assert elide_record_arguments(record) is record


class TestAPayloadDoesNot:
    def test_a_dict_argument_is_elided_whatever_its_size(self) -> None:
        """A structure is a payload by construction — no size reasoning needed.

        This is `controller.py`'s `StatusLine raw hook_input: %s`, which passes
        the hook input dict straight through.
        """
        record = _record("StatusLine raw hook_input: %s", {"session_name": "Q4 payroll fix"})

        message = elide_record_arguments(record).getMessage()

        assert "Q4 payroll fix" not in message
        assert "session_name" not in message
        assert "dict" in message, "the reader must be told what was removed"

    def test_a_list_argument_is_elided(self) -> None:
        record = _record("items=%s", ["/srv/acme/secret.yaml"])

        assert "acme" not in elide_record_arguments(record).getMessage()

    def test_an_arbitrary_object_argument_is_elided(self) -> None:
        class Payload:
            def __repr__(self) -> str:
                return "Payload(client='acme')"

        record = _record("payload=%s", Payload())

        assert "acme" not in elide_record_arguments(record).getMessage()

    def test_an_over_long_string_argument_is_elided(self) -> None:
        """This is `router.py`'s serialised `PRE_TOOL_USE hook_input`.

        It reaches the logger as a `str` — `json.dumps(...)` — so the structure
        rule cannot catch it and the length rule is what does.
        """
        dump = '{\n  "command": "psql -h db.acme-internal.example"\n}' + " " * 200
        record = _record("PRE_TOOL_USE hook_input:\n%s", dump)

        message = elide_record_arguments(record).getMessage()

        assert "acme-internal" not in message
        assert "PRE_TOOL_USE hook_input:" in message, "the template is ours and stays"

    def test_the_elision_says_how_much_was_removed(self) -> None:
        """A reader who needs the detail has to know detail existed."""
        record = _record("dump=%s", "x" * 5000)

        assert "5000" in elide_record_arguments(record).getMessage()


class TestAnIdDoesNot:
    """A session id is short, so the length rule lets it pass: its shape is what tells it."""

    _ID = "11111111-1111-1111-1111-111111111111"

    @pytest.mark.parametrize(
        "value",
        [
            _ID,
            "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA",
            f"/srv/p/sessions/{_ID}.json",
            f"s-{_ID}_{_ID}",
        ],
    )
    def test_an_id_is_replaced_wherever_it_stands(self, value: str) -> None:
        message = elide_record_arguments(_record("session %s ended", value)).getMessage()

        assert "1111" not in message
        assert "AAAA" not in message
        assert ELIDED_ID in message
        assert message.startswith("session ")
        assert message.endswith(" ended")

    def test_the_text_around_an_id_is_kept(self) -> None:
        record = _record("wrote %s", f"sessions/{self._ID}.json")

        assert elide_record_arguments(record).getMessage() == f"wrote sessions/{ELIDED_ID}.json"

    def test_an_id_in_a_mapping_is_replaced(self) -> None:
        record = _record("session=%(session)s", {"session": self._ID})

        assert elide_record_arguments(record).getMessage() == f"session={ELIDED_ID}"

    def test_an_id_written_into_the_message_itself_is_replaced(self) -> None:
        """A message built before it is logged has no arguments to look at."""
        record = _record(f"focus mode: session {self._ID} entered focus")

        assert elide_record_arguments(record).getMessage() == (
            f"focus mode: session {ELIDED_ID} entered focus"
        )

    @pytest.mark.parametrize(
        "value", ["secret_file_guard", "4dd6558ea4566b6fb4c80c16e8f4e0b9cf2ba495", "2026-12-27"]
    )
    def test_a_name_a_commit_and_a_date_are_no_ids(self, value: str) -> None:
        assert value in elide_record_arguments(_record("value=%s", value)).getMessage()

    @pytest.mark.parametrize("threshold", [logging.NOTSET, logging.INFO])
    def test_the_lines_of_the_buffer_hold_no_id(self, threshold: int) -> None:
        """Both sections of a bug report are read this way."""
        buffer = MemoryLogHandler()
        buffer.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        record = _record("focus mode: session %s entered %s after %d s", self._ID, "focus", 7)
        record.levelno, record.levelname = logging.INFO, "INFO"
        buffer.emit(record)

        shared = buffer.read(10, threshold=threshold, elide_arguments=True)[0]
        local = buffer.read(10, threshold=threshold)[0]

        assert shared == [f"INFO focus mode: session {ELIDED_ID} entered focus after 7 s"]
        assert local == [f"INFO focus mode: session {self._ID} entered focus after 7 s"]


class TestTheLengthBoundary:
    """A guard nobody can locate exactly is a guard nobody can reason about."""

    def test_a_string_at_the_boundary_is_kept(self) -> None:
        value = "v" * MAX_INLINE_ARGUMENT_LENGTH
        record = _record("value=%s", value)

        assert value in elide_record_arguments(record).getMessage()

    def test_one_character_over_the_boundary_is_elided(self) -> None:
        value = "v" * (MAX_INLINE_ARGUMENT_LENGTH + 1)
        record = _record("value=%s", value)

        assert value not in elide_record_arguments(record).getMessage()


class TestTheOriginalRecordIsNotDamaged:
    """`hooks-daemon logs` serves the same buffer and must stay full-fidelity.

    The buffer holds one set of `LogRecord` objects shared by every reader, so
    eliding in place would silently degrade the operator's own local diagnostic
    — on their own machine, about their own data, where there is nothing to
    protect them from.
    """

    def test_the_source_record_keeps_its_arguments(self) -> None:
        payload = {"session_name": "Q4 payroll fix"}
        record = _record("StatusLine raw hook_input: %s", payload)

        elide_record_arguments(record)

        assert record.args is payload, "stdlib unwraps a lone Mapping to the mapping itself"
        assert "Q4 payroll fix" in record.getMessage()

    def test_a_new_record_is_returned_when_anything_was_elided(self) -> None:
        record = _record("payload=%s", {"a": 1})

        assert elide_record_arguments(record) is not record

    def test_the_record_metadata_is_preserved(self) -> None:
        """The prefix a formatter renders — time, level, logger — is untouched."""
        record = _record("payload=%s", {"a": 1})

        elided = elide_record_arguments(record)

        assert elided.name == record.name
        assert elided.levelno == record.levelno
        assert elided.created == record.created


class TestMappingStyleFormatting:
    """`logger.info("%(user)s", {"user": ...})` is a mapping, not an argument.

    Python's logging treats a lone dict argument as the format MAPPING. Turning
    it into a string would make the `%(key)s` placeholders fail to resolve, so
    the mapping shape is kept and its VALUES are elided instead.
    """

    def test_the_mapping_still_resolves(self) -> None:
        record = _record("user=%(user)s count=%(count)d", {"user": "jbloggs", "count": 3})

        assert elide_record_arguments(record).getMessage() == "user=jbloggs count=3"

    def test_an_over_long_mapping_value_is_elided(self) -> None:
        record = _record("dump=%(dump)s", {"dump": "x" * 5000})

        message = elide_record_arguments(record).getMessage()

        assert "xxxx" not in message
        assert "5000" in message

    def test_the_template_is_what_tells_the_two_shapes_apart(self) -> None:
        """The same dict, two templates, two correct-but-opposite outcomes.

        `LogRecord.__init__` replaces a lone non-empty Mapping argument with
        the mapping itself, so `args` is byte-identical in both records below
        and cannot distinguish them. Only the format string can — and it is the
        half the daemon's own developers wrote.

        Losing this distinction is not cosmetic in either direction: treating
        the positional case as a mapping republishes the payload's keys, which
        is the `StatusLine raw hook_input` leak; treating the mapping case as
        positional leaves `%(user)s` unresolvable and raises at render time.
        """
        payload = {"user": "jbloggs"}
        positional = _record("hook_input: %s", payload)
        mapping = _record("user=%(user)s", payload)

        assert positional.args == mapping.args, "stdlib stores both identically"

        assert "jbloggs" not in elide_record_arguments(positional).getMessage()
        assert "jbloggs" in elide_record_arguments(mapping).getMessage()
