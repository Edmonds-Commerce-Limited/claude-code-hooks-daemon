"""Tests for the authorised-release exemption from the branch pool (Plan 00665 C3)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.release_authorise import (
    AUTHORISATION_FILE,
    USED_AUTHORISATION_FILE,
    WITHDRAWALS_FILE,
)
from claude_code_hooks_daemon.core.release_branch_exemption import (
    authorised_release_reason,
    release_in_flight_reason,
)

NOW_MS = 1_800_000_000_000


def _write(root: Path, relative: str, document: object) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def _window() -> dict[str, object]:
    return {"sent_ms": NOW_MS - 1000, "valid_until_ms": NOW_MS + 1000}


class TestStateFile:
    def test_state_recording_that_version_exempts(self, tmp_path: Path) -> None:
        _write(tmp_path, "untracked/release-state.json", {"version": "3.80.0"})
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is not None

    def test_state_recording_another_version_does_not(self, tmp_path: Path) -> None:
        _write(tmp_path, "untracked/release-state.json", {"version": "3.79.0"})
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None

    def test_unreadable_state_does_not(self, tmp_path: Path) -> None:
        (tmp_path / "untracked").mkdir()
        (tmp_path / "untracked/release-state.json").write_text("{nope", encoding="utf-8")
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None

    def test_corrupt_state_with_an_open_used_window_does_not(self, tmp_path: Path) -> None:
        (tmp_path / "untracked").mkdir()
        (tmp_path / "untracked/release-state.json").write_text("{nope", encoding="utf-8")
        _write(tmp_path, USED_AUTHORISATION_FILE, _window())
        assert authorised_release_reason(tmp_path, "release/9.9.9", NOW_MS) is None

    def test_non_object_state_with_an_open_used_window_does_not(self, tmp_path: Path) -> None:
        _write(tmp_path, "untracked/release-state.json", ["9.9.9"])
        _write(tmp_path, USED_AUTHORISATION_FILE, _window())
        assert authorised_release_reason(tmp_path, "release/9.9.9", NOW_MS) is None

    def test_absent_state_still_lets_an_open_used_window_exempt(self, tmp_path: Path) -> None:
        _write(tmp_path, USED_AUTHORISATION_FILE, _window())
        assert authorised_release_reason(tmp_path, "release/9.9.9", NOW_MS) is not None

    def test_non_object_state_does_not(self, tmp_path: Path) -> None:
        _write(tmp_path, "untracked/release-state.json", ["3.80.0"])
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None


class TestAuthorisationWindow:
    @pytest.mark.parametrize("filename", [AUTHORISATION_FILE, USED_AUTHORISATION_FILE])
    def test_open_window_exempts(self, tmp_path: Path, filename: str) -> None:
        _write(tmp_path, filename, _window())
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is not None

    @pytest.mark.parametrize("filename", [AUTHORISATION_FILE, USED_AUTHORISATION_FILE])
    def test_expired_window_does_not(self, tmp_path: Path, filename: str) -> None:
        _write(tmp_path, filename, _window())
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS + 5000) is None

    def test_malformed_window_does_not(self, tmp_path: Path) -> None:
        _write(tmp_path, AUTHORISATION_FILE, {"sent_ms": "x"})
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None

    def test_no_files_does_not(self, tmp_path: Path) -> None:
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None


class TestName:
    @pytest.mark.parametrize(
        "name",
        [
            "main",
            "feature/x",
            "release/3.80",
            "release/3.80.0-rc1",
            "release/3.80.0/x",
            "x/release/1.2.3",
            "",
        ],
    )
    def test_only_an_exact_release_name_is_exempt(self, tmp_path: Path, name: str) -> None:
        _write(tmp_path, AUTHORISATION_FILE, _window())
        _write(tmp_path, "untracked/release-state.json", {"version": "3.80.0"})
        assert authorised_release_reason(tmp_path, name, NOW_MS) is None

    def test_no_name_is_never_exempt(self, tmp_path: Path) -> None:
        _write(tmp_path, AUTHORISATION_FILE, _window())
        assert authorised_release_reason(tmp_path, None, NOW_MS) is None


class TestRequestedVersion:
    @pytest.mark.parametrize("filename", [AUTHORISATION_FILE, USED_AUTHORISATION_FILE])
    def test_explicit_version_must_match_the_branch(self, tmp_path: Path, filename: str) -> None:
        _write(tmp_path, filename, {**_window(), "args": ["3.80.0"]})
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is not None
        assert authorised_release_reason(tmp_path, "release/3.81.0", NOW_MS) is None

    @pytest.mark.parametrize("bump", ["major", "minor", "patch"])
    def test_bump_keyword_means_any_version_while_open(self, tmp_path: Path, bump: str) -> None:
        _write(tmp_path, AUTHORISATION_FILE, {**_window(), "args": [bump]})
        assert authorised_release_reason(tmp_path, "release/9.9.9", NOW_MS) is not None
        assert authorised_release_reason(tmp_path, "release/9.9.9", NOW_MS + 5000) is None


class TestUsedWindowAgainstState:
    def test_used_window_is_ignored_while_state_names_another_version(self, tmp_path: Path) -> None:
        _write(tmp_path, USED_AUTHORISATION_FILE, {**_window(), "args": ["minor"]})
        _write(tmp_path, "untracked/release-state.json", {"version": "3.79.0"})
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None

    def test_used_window_counts_while_state_is_absent(self, tmp_path: Path) -> None:
        _write(tmp_path, USED_AUTHORISATION_FILE, {**_window(), "args": ["minor"]})
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is not None

    def test_pending_window_counts_beside_state_for_another_version(self, tmp_path: Path) -> None:
        _write(tmp_path, AUTHORISATION_FILE, {**_window(), "args": ["minor"]})
        _write(tmp_path, "untracked/release-state.json", {"version": "3.79.0"})
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is not None


def _withdraw(root: Path, sent_ms: int) -> None:
    path = root / WITHDRAWALS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"sent_ms": sent_ms}) + "\n", encoding="utf-8")


class TestWithdrawal:
    """A ``/release withdraw`` ends the exemption an unconsumed authorisation gives."""

    @pytest.mark.parametrize("filename", [AUTHORISATION_FILE, USED_AUTHORISATION_FILE])
    def test_a_withdraw_after_the_message_removes_the_exemption(
        self, tmp_path: Path, filename: str
    ) -> None:
        _write(tmp_path, filename, _window())
        _withdraw(tmp_path, NOW_MS - 500)
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None

    def test_a_withdraw_before_the_message_leaves_the_exemption(self, tmp_path: Path) -> None:
        _write(tmp_path, AUTHORISATION_FILE, _window())
        _withdraw(tmp_path, NOW_MS - 5000)
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is not None

    def test_a_grant_is_judged_by_the_send_time_of_its_message(self, tmp_path: Path) -> None:
        _write(tmp_path, AUTHORISATION_FILE, {**_window(), "grant": True, "message_sent_ms": 1})
        _withdraw(tmp_path, NOW_MS - 500)
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None

    def test_an_unreadable_withdrawals_file_grants_nothing(self, tmp_path: Path) -> None:
        _write(tmp_path, AUTHORISATION_FILE, _window())
        (tmp_path / WITHDRAWALS_FILE).write_text("{nope\n", encoding="utf-8")
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is None

    def test_a_withdraw_does_not_touch_the_release_state_exemption(self, tmp_path: Path) -> None:
        _write(tmp_path, "untracked/release-state.json", {"version": "3.80.0"})
        _withdraw(tmp_path, NOW_MS)
        assert authorised_release_reason(tmp_path, "release/3.80.0", NOW_MS) is not None


class TestReleaseInFlight:
    """#780: a recorded release, whatever its branch, is in flight."""

    @staticmethod
    def _repo(root: Path) -> Path:
        for args in (
            ["init", "-q", "-b", "main"],
            [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.com",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "base",
            ],
        ):
            subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
        return root

    def test_a_state_recording_an_untagged_version_is_in_flight(self, tmp_path: Path) -> None:
        self._repo(tmp_path)
        _write(tmp_path, "untracked/release-state.json", {"version": "3.80.9"})
        reason = release_in_flight_reason(tmp_path)
        assert reason is not None and "3.80.9" in reason

    def test_a_stale_state_whose_version_is_tagged_is_not_in_flight(self, tmp_path: Path) -> None:
        """The tag is written at Step 14, so a state left past it is a finished release."""
        self._repo(tmp_path)
        subprocess.run(["git", "-C", str(tmp_path), "tag", "v3.80.9"], check=True)
        _write(tmp_path, "untracked/release-state.json", {"version": "3.80.9"})
        assert release_in_flight_reason(tmp_path) is None

    def test_a_state_whose_tags_cannot_be_read_is_not_in_flight(self, tmp_path: Path) -> None:
        """Outside a repository the tag lookup fails, and an unknown proves nothing."""
        _write(tmp_path, "untracked/release-state.json", {"version": "3.80.9"})
        assert release_in_flight_reason(tmp_path) is None

    def test_no_state_is_not_in_flight(self, tmp_path: Path) -> None:
        assert release_in_flight_reason(tmp_path) is None

    @pytest.mark.parametrize("document", [{}, {"version": "next"}, {"version": 3}, ["3.80.9"]])
    def test_a_state_naming_no_version_is_not_in_flight(
        self, tmp_path: Path, document: object
    ) -> None:
        _write(tmp_path, "untracked/release-state.json", document)
        assert release_in_flight_reason(tmp_path) is None

    def test_an_unreadable_state_is_not_in_flight(self, tmp_path: Path) -> None:
        (tmp_path / "untracked").mkdir()
        (tmp_path / "untracked/release-state.json").write_text("{nope", encoding="utf-8")
        assert release_in_flight_reason(tmp_path) is None
