"""Issue #896: handler-key relocations run on every upgrade path.

``preserve_config_for_upgrade`` is the only step that runs
``migrate_relocated_handler_keys``. Step 10 called it only when a FROM-version
baseline existed, and the idempotent "already at the target" path never called
it, so a project with a config but no previous checkout, or one re-running the
upgrade, kept ``handlers.stop.hedging_language_detector`` where nothing runs it
and the summary said "no config changes".

A relocation needs no baseline: the merge with the new default as BOTH
baselines still moves the keys, so both paths call the merge that way.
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
CONFIG_PRESERVE_SH = REPO_ROOT / "scripts" / "install" / "config_preserve.sh"
BASH = shutil.which("bash") or "/bin/bash"

_IDEMPOTENT_START = 'if [ "$ROLLBACK_REF" = "$TARGET_VERSION" ]'
_STEP_10 = 'log_step "10" "Merging config customizations"'
_STEP_11 = 'log_step "11" "Verifying .gitignore"'
_HELPER_CALL = "preserve_config_without_baseline"


def _idempotent_block(script: str) -> str:
    start = script.index(_IDEMPOTENT_START)
    return script[start : script.index("\n    exit 0\nfi\n", start)]


def _step_10_block(script: str) -> str:
    return script[script.index(_STEP_10) : script.index(_STEP_11)]


class TestBothPathsRunTheRelocations:
    def test_the_idempotent_path_runs_the_config_merge(self) -> None:
        assert _HELPER_CALL in _idempotent_block(LAYER2.read_text())

    def test_step_10_without_a_baseline_runs_the_config_merge(self) -> None:
        assert _HELPER_CALL in _step_10_block(LAYER2.read_text())

    def test_the_helper_merges_the_new_default_onto_itself(self) -> None:
        script = LAYER2.read_text()
        match = re.search(r"^preserve_config_without_baseline\(\) \{.*?^\}", script, re.M | re.S)

        assert match is not None
        assert re.search(
            r'preserve_config_for_upgrade[^\n]*"\$EXAMPLE_CONFIG"[^\n]*"\$EXAMPLE_CONFIG"',
            match.group(0),
        )


class TestTheMergeWithOneBaselineRelocates:
    def test_old_equal_to_new_still_moves_the_detector_keys(self, tmp_path: Path) -> None:
        project = tmp_path / "project"
        (project / ".claude").mkdir(parents=True)
        example = REPO_ROOT / ".claude" / "hooks-daemon.yaml.example"
        config = project / ".claude" / "hooks-daemon.yaml"
        config.write_text(
            yaml.dump(
                {
                    **yaml.safe_load(example.read_text(encoding="utf-8")),
                    "handlers": {"stop": {"hedging_language_detector": {"enabled": True}}},
                }
            )
        )
        script = textwrap.dedent(f"""
            set -uo pipefail
            source "{CONFIG_PRESERVE_SH}"
            preserve_config_for_upgrade "{sys.executable}" "{project}" "{example}" "{example}"
            """)
        env_pythonpath = str(REPO_ROOT / "src")

        result = subprocess.run(
            [BASH, "-c", script],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
            env={"PATH": "/usr/bin:/bin", "PYTHONPATH": env_pythonpath, "HOME": str(tmp_path)},
        )

        assert result.returncode == 0, result.stdout + result.stderr
        merged = yaml.safe_load(config.read_text(encoding="utf-8"))
        assert "hedging_language_detector" not in merged.get("handlers", {}).get("stop", {})
        assert "hedging_language" in merged["pseudo_events"]["nitpick"]["handlers"]
