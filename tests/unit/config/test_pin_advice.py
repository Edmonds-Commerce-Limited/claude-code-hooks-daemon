"""Advice to set a key says so when the pinned release does not know it (Plan 00645)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.pin_advice import upgrade_first
from claude_code_hooks_daemon.core.claude_md_injector import ClaudeMdInjector
from claude_code_hooks_daemon.install.config_cli import run_check_config_migrations
from claude_code_hooks_daemon.install.config_migrations import (
    format_advisory_for_llm,
    format_advisory_summary,
    generate_migration_advisory,
)

_MANIFEST = """version: "3.74.0"
date: "2026-01-01"
breaking: false
config_changes:
  added:
    - key: branches.home
      description: The branches this checkout lives on.
      recommended: true
      example_yaml: |
        branches: {home: [main]}
    - key: daemon.log_level
      description: How much is logged.
      recommended: true
  renamed: []
  removed: []
  changed: []
"""


class TestUpgradeFirst:
    def test_a_key_the_pinned_release_refuses(self) -> None:
        said = upgrade_first("3.73.1", "branches.home", since="3.74.0")
        assert said is not None
        assert "v3.73.1" in said
        assert "v3.74.0" in said

    @pytest.mark.parametrize("key", ["handlers.pre_tool_use.not_there", "scratch"])
    def test_a_key_it_would_not_apply(self, key: str) -> None:
        assert upgrade_first("3.73.1", key, since="3.80.0") is not None

    @pytest.mark.parametrize("pin", ["3.80.0", "3.81.0", "3.88.13"])
    def test_a_pin_that_is_not_older_is_not_told_to_upgrade(self, pin: str) -> None:
        """A release that is not older and does not know the key has lost it again."""
        assert upgrade_first(pin, "scratch.no_such_key", since="3.80.0") is None

    def test_a_pin_just_older_is_told(self) -> None:
        said = upgrade_first("3.80.0", "scratch.no_such_key", since="3.80.16")
        assert said is not None

    @pytest.mark.parametrize(
        ("pin", "key"),
        [
            ("3.74.0", "branches.home"),
            (None, "branches.home"),
            ("99.0.0", "branches.home"),
            ("newest", "branches.home"),
            ("3.73.1", "handlers.pre_tool_use.sed_blocker.options.anything"),
        ],
    )
    def test_nothing_is_said_without_a_known_problem(self, pin: str | None, key: str) -> None:
        assert upgrade_first(pin, key, since="3.80.0") is None


def _config(tmp_path: Path, pin: str | None) -> Path:
    path = tmp_path / "hooks-daemon.yaml"
    path.write_text("daemon: {}\n" if pin is None else f'daemon:\n  expected_version: "{pin}"\n')
    return path


class TestTheMigrationAdvice:
    @pytest.fixture
    def manifests(self, tmp_path: Path) -> Path:
        folder = tmp_path / "manifests"
        folder.mkdir()
        (folder / "v3.74.0.yaml").write_text(_MANIFEST)
        return folder

    @pytest.mark.parametrize(("pin", "said"), [("3.73.1", 1), ("3.74.0", 0), (None, 0)])
    def test_both_texts_say_it_for_the_unknown_key_only(
        self, tmp_path: Path, manifests: Path, pin: str | None, said: int
    ) -> None:
        advisory = generate_migration_advisory(
            "3.73.1", "3.74.0", _config(tmp_path, pin), manifests, include_unreleased=False
        )
        for text in (
            format_advisory_for_llm(advisory),
            format_advisory_summary(advisory, tmp_path / "ADVISORY.md"),
        ):
            assert "branches.home" in text
            assert text.count("Upgrade") == said

    def test_a_pin_about_to_be_replaced_is_not_judged(
        self, tmp_path: Path, manifests: Path
    ) -> None:
        """An install over an old checkout records its own version afterwards."""
        result = run_check_config_migrations(
            from_version="3.73.1",
            to_version="3.74.0",
            user_config_path=_config(tmp_path, "3.73.1"),
            manifests_dir=manifests,
            include_unreleased=False,
            pin_is_replaced=True,
        )
        assert "Upgrade" not in result["text"]

    def test_the_json_form_carries_it(self, tmp_path: Path, manifests: Path) -> None:
        result = run_check_config_migrations(
            from_version="3.73.1",
            to_version="3.74.0",
            user_config_path=_config(tmp_path, "3.73.1"),
            manifests_dir=manifests,
            include_unreleased=False,
        )
        carried = {entry["key"]: entry["upgrade_first"] for entry in result["suggestions"]}
        assert carried["branches.home"]
        assert carried["daemon.log_level"] is None


@pytest.mark.parametrize(("pin", "said"), [("3.73.1", True), ("3.74.0", False), (None, False)])
def test_the_home_branch_notice_says_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin: str | None, said: bool
) -> None:
    from claude_code_hooks_daemon.core import claude_md_injector as module

    (tmp_path / ".claude").mkdir()
    _config(tmp_path / ".claude", pin)
    monkeypatch.setattr(module, "current_branch", lambda _root: "feat")
    monkeypatch.setattr(module, "_home_branches", lambda _root, _config: ())
    injector = ClaudeMdInjector(workspace_root=tmp_path, handlers=[])
    (notice,) = injector._unresolved_home_notices()
    assert "branches.home" in notice
    assert ("Upgrade" in notice) is said
