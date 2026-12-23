"""The write-time half of scratch by declared time limit (Plan 00665 DESIGN-scratch-ttl.md).

Every entry is ``ttl-<limit>/<unix>-<name>``, made by ``scratch new <name> --ttl <limit>``. A write
that would create a new first-level entry directly in the root, or a new entry in a ttl folder
without a valid stamp, is refused BY DEFAULT: the sweep can only age such a stray by ctime. A write
inside an entry that exists is never judged. A write into a session directory of an earlier UTC day
(a path an agent cached across midnight) is allowed with today's path named.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_unowned_entry import (
    ScratchUnownedEntryHandler,
)

_T0 = 1_800_000_000  # 2027-01-15T08:00:00Z
_SID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_TODAY = f"{_T0 - 3600}-s-20270115-{_SID}"
_YESTERDAY = f"{_T0 - 86400}-s-20270114-{_SID}"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    scratch = tmp_path / "untracked" / "scratch"
    for folder in ("ttl-1m", "ttl-5m", "ttl-60m", "ttl-24h"):
        (scratch / folder).mkdir(parents=True)
    (scratch / "ttl-5m" / f"{_T0 - 30}-probe").mkdir()
    (scratch / "ttl-24h" / _TODAY).mkdir()
    (scratch / "ttl-24h" / _YESTERDAY).mkdir()
    return scratch


def _handler() -> ScratchUnownedEntryHandler:
    handler = ScratchUnownedEntryHandler()
    handler._now = lambda: float(_T0)  # the clock seam the TTL guard reads
    return handler


def _write(path: Path) -> dict[str, Any]:
    return {
        "tool_name": "Write",
        "tool_input": {"file_path": str(path), "content": "x"},
        "session_id": _SID,
    }


class TestTheDefaultIsToRefuse:
    @pytest.mark.parametrize(
        "relative",
        ["loose.txt", "notes/a.txt", "s-20270115T080000Z-aaaaaaaa/a.txt", "ttl-7d/x/a.txt"],
    )
    def test_a_new_entry_outside_a_ttl_folder_is_denied(self, root: Path, relative: str) -> None:
        result = _handler().handle(_write(root / relative))

        assert result.decision == Decision.DENY
        assert "scratch new <name> --ttl" in result.reason

    @pytest.mark.parametrize(
        "name", ["notes", "123-short", "1800000000notes", "2800000000-far-future"]
    )
    def test_a_new_unstamped_entry_in_a_ttl_folder_is_denied(self, root: Path, name: str) -> None:
        result = _handler().handle(_write(root / "ttl-60m" / name / "a.txt"))

        assert result.decision == Decision.DENY

    def test_the_refusal_names_the_four_limits(self, root: Path) -> None:
        result = _handler().handle(_write(root / "loose.txt"))

        assert "1m, 5m, 60m, 24h" in result.reason


class TestWhatIsNeverJudged:
    def test_a_write_inside_an_existing_stamped_entry_is_allowed_silently(self, root: Path) -> None:
        result = _handler().handle(_write(root / "ttl-5m" / f"{_T0 - 30}-probe" / "out.txt"))

        assert result.decision == Decision.ALLOW
        assert result.context == []

    def test_a_new_stamped_entry_made_by_hand_is_allowed(self, root: Path) -> None:
        result = _handler().handle(_write(root / "ttl-60m" / f"{_T0}-by-hand" / "a.txt"))

        assert result.decision == Decision.ALLOW

    def test_a_write_inside_todays_session_directory_is_allowed_silently(self, root: Path) -> None:
        result = _handler().handle(_write(root / "ttl-24h" / _TODAY / "reply.txt"))

        assert result.decision == Decision.ALLOW
        assert result.context == []


class TestAPathCachedAcrossMidnight:
    def test_a_write_into_yesterdays_session_directory_is_allowed_with_todays_path(
        self, root: Path
    ) -> None:
        result = _handler().handle(_write(root / "ttl-24h" / _YESTERDAY / "reply.txt"))

        assert result.decision == Decision.ALLOW
        joined = " ".join(result.context)
        assert "earlier day" in joined
        assert "scratch new" in joined or str(root / "ttl-24h") in joined

    def test_a_re_created_directory_of_a_swept_day_is_denied(self, root: Path) -> None:
        # The sweep took the day before yesterday; writing there again would make a stamped
        # name that is already due, so it would be removed at the next sweep.
        gone = f"{_T0 - 2 * 86400}-s-20270113-{_SID}"

        result = _handler().handle(_write(root / "ttl-24h" / gone / "reply.txt"))

        assert result.decision == Decision.DENY
        assert "already past its limit" in result.reason
