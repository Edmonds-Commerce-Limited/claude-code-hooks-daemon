"""The advice after an upgrade offers what the newest release knows (GitHub #1272, #1273).

It reads every manifest between two releases. A key that one of them brought and a later one took
away is not offered as new, and a recommended value of null is no value to set.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from claude_code_hooks_daemon.install.config_migrations import (
    MigrationAdvisory,
    format_advisory_for_llm,
    format_advisory_summary,
    generate_migration_advisory,
)

_KEY = "daemon.some_new_setting"

#: Every scratch key that release 3.80.0 or 3.80.16 brought and release 3.81.0 took away.
_TAKEN_AWAY = (
    "scratch.sweep.auto_apply",
    "scratch.finished_quiet_seconds",
    "scratch.hold_max_ids",
    "scratch.hold_max_bytes",
    "scratch.hold_pass_max_bytes",
)


def _entry(key: str, **fields: Any) -> dict[str, Any]:
    return {"key": key, "description": "d", "recommended": True, **fields}


def _advise(tmp_path: Path, **releases: dict[str, list[dict[str, Any]]]) -> MigrationAdvisory:
    """The advice from 3.0.0 on, where the release named ``r1`` is 3.1.0 and so on."""
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    for name, changes in releases.items():
        version = f"3.{name[1:]}.0"
        manifest = {"version": version, "date": "2026-01-01", "config_changes": changes}
        (manifests / f"v{version}.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text("daemon: {}\n", encoding="utf-8")
    return generate_migration_advisory(
        "3.0.0", "3.9.0", config, manifests, include_unreleased=False
    )


def _offered(advisory: MigrationAdvisory) -> list[tuple[str, str]]:
    return [(suggestion.version, suggestion.key) for suggestion in advisory.suggestions]


class TestAKeyALaterReleaseTookAway:
    def test_a_new_key_is_not_offered(self, tmp_path: Path) -> None:
        advisory = _advise(tmp_path, r1={"added": [_entry(_KEY)]}, r2={"removed": [_entry(_KEY)]})
        assert _offered(advisory) == []

    def test_a_key_below_it_is_not_offered(self, tmp_path: Path) -> None:
        advisory = _advise(
            tmp_path, r1={"added": [_entry(f"{_KEY}.part")]}, r2={"removed": [_entry(_KEY)]}
        )
        assert _offered(advisory) == []

    def test_its_changed_default_is_not_offered(self, tmp_path: Path) -> None:
        advisory = _advise(
            tmp_path,
            r1={"changed": [_entry(_KEY, recommended_value=True)]},
            r2={"removed": [_entry(_KEY)]},
        )
        assert _offered(advisory) == []

    def test_it_is_offered_when_a_still_later_release_brought_it_back(self, tmp_path: Path) -> None:
        advisory = _advise(
            tmp_path,
            r1={"added": [_entry(_KEY)]},
            r2={"removed": [_entry(_KEY)]},
            r3={"added": [_entry(_KEY)]},
        )
        assert _offered(advisory) == [("3.3.0", _KEY)]

    def test_a_key_whose_name_only_begins_alike_is_offered(self, tmp_path: Path) -> None:
        advisory = _advise(
            tmp_path, r1={"added": [_entry(f"{_KEY}s")]}, r2={"removed": [_entry(_KEY)]}
        )
        assert _offered(advisory) == [("3.1.0", f"{_KEY}s")]

    def test_the_key_above_it_is_offered(self, tmp_path: Path) -> None:
        advisory = _advise(
            tmp_path, r1={"added": [_entry(_KEY)]}, r2={"removed": [_entry(f"{_KEY}.part")]}
        )
        assert _offered(advisory) == [("3.1.0", _KEY)]

    @pytest.mark.parametrize("key", _TAKEN_AWAY)
    def test_the_scratch_keys_that_are_gone_are_not_offered(self, tmp_path: Path, key: str) -> None:
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text("daemon: {}\n", encoding="utf-8")
        advisory = generate_migration_advisory(
            "3.79.0", "3.88.13", config, include_unreleased=False
        )
        offered = {suggestion.key for suggestion in advisory.suggestions}
        assert offered, "the shipped manifests offer something in this range"
        assert key not in offered

    @pytest.mark.parametrize("key", _TAKEN_AWAY)
    def test_they_are_offered_up_to_the_release_that_still_had_them(
        self, tmp_path: Path, key: str
    ) -> None:
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text("daemon: {}\n", encoding="utf-8")
        advisory = generate_migration_advisory(
            "3.79.0", "3.80.17", config, include_unreleased=False
        )
        assert key in {suggestion.key for suggestion in advisory.suggestions}


class TestANullIsNoValueToSet:
    def test_both_texts_name_no_value(self, tmp_path: Path) -> None:
        advisory = _advise(tmp_path, r1={"added": [_entry(_KEY, recommended_value=None)]})
        for text in (
            format_advisory_for_llm(advisory),
            format_advisory_summary(advisory, tmp_path / "ADVISORY.md"),
        ):
            assert _KEY in text
            assert "None" not in text

    def test_false_is_a_value(self, tmp_path: Path) -> None:
        advisory = _advise(tmp_path, r1={"added": [_entry(_KEY, recommended_value=False)]})
        for text in (
            format_advisory_for_llm(advisory),
            format_advisory_summary(advisory, tmp_path / "ADVISORY.md"),
        ):
            assert "= false" in text

    def test_the_optional_list_of_excluded_paths_is_not_recommended(self, tmp_path: Path) -> None:
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text("daemon: {}\n", encoding="utf-8")
        advisory = generate_migration_advisory("3.34.0", "3.35.0", config, include_unreleased=False)
        recommended = {entry.key: entry.recommended for entry in advisory.suggestions}
        assert recommended["daemon.exclude_paths"] is False
