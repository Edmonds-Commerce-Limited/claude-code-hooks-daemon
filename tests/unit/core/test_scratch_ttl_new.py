"""Scratch by declared time limit: the way in (Plan 00665 DESIGN-scratch-ttl.md sections 2 and 8).

``new_entry`` makes ``ttl-<limit>/<unix>-<name>``; ``session_dir`` makes one stamped directory per
UTC day in ``ttl-24h``. Every test uses an injected clock and a real temporary tree.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_ttl import TTL_FOLDERS, new_entry, session_dir

_T0 = 1_800_000_000  # 2027-01-15T08:00:00Z
_SID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_OTHER_SID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def _day(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y%m%d")


class TestNewEntry:
    def test_it_makes_a_stamped_entry_in_the_folder_of_its_limit(self, tmp_path: Path) -> None:
        made = new_entry(tmp_path, "notes", "5m", now=float(_T0))

        assert made == tmp_path / "ttl-5m" / f"{_T0}-notes"
        assert made.is_dir()

    @pytest.mark.parametrize("limit", ["1m", "5m", "60m", "24h"])
    def test_every_declared_limit_is_accepted(self, tmp_path: Path, limit: str) -> None:
        made = new_entry(tmp_path, "x", limit, now=float(_T0))

        assert made.parent == tmp_path / f"ttl-{limit}"
        assert made.is_dir()

    @pytest.mark.parametrize("limit", ["", "2m", "7d", "24H", "ttl-5m", "300"])
    def test_any_other_limit_is_refused_and_the_refusal_lists_the_four(self, tmp_path: Path, limit: str) -> None:
        with pytest.raises(ValueError, match=r"1m, 5m, 60m, 24h"):
            new_entry(tmp_path, "x", limit, now=float(_T0))
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize("name", ["", ".", "..", "a/b", "../escape", ".hidden", "-dash"])
    def test_a_name_that_is_not_one_plain_segment_is_refused(self, tmp_path: Path, name: str) -> None:
        with pytest.raises(ValueError):
            new_entry(tmp_path, name, "5m", now=float(_T0))
        assert list(tmp_path.rglob("*")) == []

    def test_two_entries_of_one_name_in_one_second_never_share_a_directory(self, tmp_path: Path) -> None:
        first = new_entry(tmp_path, "notes", "5m", now=float(_T0))
        (first / "mine.txt").write_text("first\n", encoding="utf-8")

        second = new_entry(tmp_path, "notes", "5m", now=float(_T0) + 0.4)

        assert second == tmp_path / "ttl-5m" / f"{_T0}-notes-2"
        assert second.is_dir()
        assert sorted(p.name for p in first.iterdir()) == ["mine.txt"]
        assert list(second.iterdir()) == []

    def test_the_stamp_is_whole_seconds_of_the_clock_it_is_given(self, tmp_path: Path) -> None:
        assert new_entry(tmp_path, "x", "1m", now=_T0 + 0.999) == tmp_path / "ttl-1m" / f"{_T0}-x"

    def test_the_folders_it_writes_are_only_the_declared_ones(self, tmp_path: Path) -> None:
        for limit in ("1m", "5m", "60m", "24h"):
            new_entry(tmp_path, "x", limit, now=float(_T0))

        assert sorted(p.name for p in tmp_path.iterdir()) == sorted(TTL_FOLDERS)


class TestTheSessionDirectory:
    def test_it_is_a_stamped_entry_in_ttl_24h_named_for_its_day_and_session(self, tmp_path: Path) -> None:
        made = session_dir(tmp_path, _SID, now=float(_T0))

        assert made == tmp_path / "ttl-24h" / f"{_T0}-s-{_day(_T0)}-{_SID[:8]}"
        assert made.is_dir()

    def test_later_the_same_utc_day_it_is_the_same_directory(self, tmp_path: Path) -> None:
        morning = session_dir(tmp_path, _SID, now=float(_T0))

        assert session_dir(tmp_path, _SID, now=float(_T0 + 6 * 3600)) == morning
        assert len(list((tmp_path / "ttl-24h").iterdir())) == 1

    def test_a_session_crossing_midnight_gets_a_fresh_directory_and_keeps_the_old_one(
        self, tmp_path: Path
    ) -> None:
        midnight = (_T0 // 86400 + 1) * 86400
        before = session_dir(tmp_path, _SID, now=float(midnight - 60))
        (before / "capture.txt").write_text("written before midnight\n", encoding="utf-8")

        after = session_dir(tmp_path, _SID, now=float(midnight + 60))

        assert after == tmp_path / "ttl-24h" / f"{midnight + 60}-s-{_day(midnight + 60)}-{_SID[:8]}"
        assert after.is_dir()
        assert (before / "capture.txt").read_text(encoding="utf-8") == "written before midnight\n"

    def test_another_sessions_directory_of_the_same_day_is_never_reused(self, tmp_path: Path) -> None:
        mine = session_dir(tmp_path, _SID, now=float(_T0))

        theirs = session_dir(tmp_path, _OTHER_SID, now=float(_T0 + 10))

        assert theirs == tmp_path / "ttl-24h" / f"{_T0 + 10}-s-{_day(_T0)}-{_OTHER_SID[:8]}"
        assert theirs != mine

    @pytest.mark.parametrize("bad", ["", "../x", "a/b", "has space"])
    def test_a_session_id_outside_the_strict_charset_is_refused(self, tmp_path: Path, bad: str) -> None:
        with pytest.raises(ValueError):
            session_dir(tmp_path, bad, now=float(_T0))
        assert list(tmp_path.rglob("*")) == []
