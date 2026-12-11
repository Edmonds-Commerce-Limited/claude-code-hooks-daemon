"""The RelayDirectSpec the settings writers share (Plan 00652 Task 2.3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.events import wired_event_metas
from claude_code_hooks_daemon.install.relay_direct_specs import (
    relay_direct_specs,
    relay_direct_specs_for_settings,
)

_ELIGIBLE = {m.bash_key for m in wired_event_metas() if m.relay_eligible}
_LAYOUTS = {"client": ".claude/hooks-daemon/untracked", "self": "untracked"}


def _project(tmp_path: Path, layout: str) -> Path:
    """A project root; a self-install carries the daemon source tree at its root."""
    root = tmp_path / "proj"
    (root / ".claude").mkdir(parents=True)
    if layout == "self":
        (root / "src" / "claude_code_hooks_daemon").mkdir(parents=True)
    return root


class TestSpecResolution:
    @pytest.mark.parametrize("layout", sorted(_LAYOUTS))
    def test_one_spec_per_eligible_event_with_the_layouts_untracked_dir(
        self, tmp_path: Path, layout: str
    ) -> None:
        root = _project(tmp_path, layout)
        specs = relay_direct_specs_for_settings(root / ".claude" / "settings.json")
        assert set(specs) == _ELIGIBLE
        assert {s.untracked_dir for s in specs.values()} == {_LAYOUTS[layout]}

    def test_for_settings_is_the_project_two_levels_up(self, tmp_path: Path) -> None:
        root = _project(tmp_path, "client")
        assert relay_direct_specs_for_settings(root / ".claude" / "settings.json") == (
            relay_direct_specs(root)
        )

    def test_timeout_follows_the_configured_transport(self, tmp_path: Path) -> None:
        root = _project(tmp_path, "client")
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '1.0'\ndaemon:\n  transport:\n    timeout_seconds: 7\n", encoding="utf-8"
        )
        assert relay_direct_specs(root)["pre-tool-use"].timeout_ms == 7000

    def test_a_config_that_cannot_be_read_falls_back_to_defaults(self, tmp_path: Path) -> None:
        root = _project(tmp_path, "client")
        (root / ".claude" / "hooks-daemon.yaml").write_text("{ not yaml", encoding="utf-8")
        assert set(relay_direct_specs(root)) == _ELIGIBLE

    def test_no_host_specific_text_in_any_spec(self, tmp_path: Path) -> None:
        root = _project(tmp_path, "client")
        for spec in relay_direct_specs(root).values():
            assert str(tmp_path) not in spec.untracked_dir
            assert not spec.untracked_dir.startswith("/")
