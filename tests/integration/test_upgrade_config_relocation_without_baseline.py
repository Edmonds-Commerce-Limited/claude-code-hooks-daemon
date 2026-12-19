"""Issue #896: handler-key relocations run on every upgrade path, and only they.

Step 10 ran the config merge only when a FROM-version baseline existed, and the
idempotent "already at the target" path never ran it, so a project with a
config but no previous checkout, or one re-running the upgrade, kept
``handlers.stop.hedging_language_detector`` where nothing runs it.

A merge with the new default as BOTH baselines is not the answer: the merger
never applies a removal, so every block the user left out comes back from the
example (default-on handlers switch off) and comments are lost. Both paths
call ``relocate_config_keys_without_baseline``, which moves the relocated keys
and nothing else.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
LAYER2 = REPO_ROOT / "scripts" / "upgrade_version.sh"
BASH = shutil.which("bash") or "/bin/bash"

_IDEMPOTENT_START = 'if [ "$ROLLBACK_REF" = "$TARGET_VERSION" ]'
_STEP_10 = 'log_step "10" "Merging config customizations"'
_STEP_11 = 'log_step "11" "Verifying .gitignore"'
_HELPER = "relocate_config_keys_without_baseline"

_MINIMAL = """\
# my own comment
version: "2.0"
daemon:
  log_level: INFO  # trailing comment
handlers:
  pre_tool_use:
    sed_blocker:
      enabled: true
"""
_WITH_RELOCATABLE = _MINIMAL + "  stop:\n    hedging_language_detector:\n      enabled: true\n"


def _idempotent_block(script: str) -> str:
    start = script.index(_IDEMPOTENT_START)
    return script[start : script.index("\n    exit 0\nfi\n", start)]


def _step_10_block(script: str) -> str:
    return script[script.index(_STEP_10) : script.index(_STEP_11)]


def _helper_source(script: str) -> str:
    match = re.search(rf"^{_HELPER}\(\) \{{.*?^\}}", script, re.M | re.S)
    assert match is not None
    return match.group(0)


def _run_helper(config: Path) -> subprocess.CompletedProcess[str]:
    script = textwrap.dedent(f"""
        set -uo pipefail
        print_info() {{ echo "$*"; }}
        print_warning() {{ echo "WARN $*" >&2; }}
        VENV_PYTHON="{sys.executable}"
        TARGET_CONFIG="{config}"
        {_helper_source(LAYER2.read_text())}
        {_HELPER}
        """)
    return subprocess.run(
        [BASH, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(REPO_ROOT / "src"),
            "HOME": str(config.parent),
        },
    )


class TestBothPathsRunTheRelocations:
    def test_the_idempotent_path_runs_the_relocation(self) -> None:
        assert _HELPER in _idempotent_block(LAYER2.read_text())

    def test_step_10_without_a_baseline_runs_the_relocation(self) -> None:
        assert _HELPER in _step_10_block(LAYER2.read_text())

    def test_neither_path_merges_the_example_onto_itself(self) -> None:
        script = LAYER2.read_text()

        assert "preserve_config_without_baseline" not in script
        assert not re.search(r'"\$EXAMPLE_CONFIG"\s+"\$EXAMPLE_CONFIG"', _helper_source(script))
        assert "preserve_config_for_upgrade" not in _helper_source(script)


class TestTheHelperTouchesOnlyTheRelocatedKeys:
    def test_a_config_with_nothing_to_move_comes_back_byte_identical(self, tmp_path: Path) -> None:
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text(_MINIMAL, encoding="utf-8")

        result = _run_helper(config)

        assert result.returncode == 0, result.stdout + result.stderr
        assert config.read_text(encoding="utf-8") == _MINIMAL

    def test_a_config_with_a_relocatable_key_has_only_that_key_moved(self, tmp_path: Path) -> None:
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text(_WITH_RELOCATABLE, encoding="utf-8")

        result = _run_helper(config)

        assert result.returncode == 0, result.stdout + result.stderr
        after = yaml.safe_load(config.read_text(encoding="utf-8"))
        assert "hedging_language_detector" not in after["handlers"].get("stop", {})
        assert "hedging_language" in after["pseudo_events"]["nitpick"]["handlers"]
        assert after["handlers"]["pre_tool_use"] == {"sed_blocker": {"enabled": True}}
        assert set(after["handlers"]) == {"pre_tool_use", "stop"}
