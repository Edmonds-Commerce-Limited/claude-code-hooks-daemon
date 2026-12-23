"""``echd-capture`` writes into scratch's ``ttl-60m`` folder, which the sweep owns (Plan 00665).

Its default was ``$CLAUDE_PROJECT_DIR/untracked/captures``, which no sweep owns, so the captures
only grew. A capture is read once, minutes after it is made: it goes in the main checkout's
``untracked/scratch/ttl-60m/`` as a stamped name, ``<unix>-command-output-...txt``, and is swept
an hour later like any other entry. ``ECHD_CAPTURE_DIR`` still overrides.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ECHD_CAPTURE = (
    REPO_ROOT / "src" / "claude_code_hooks_daemon" / "install" / "templates" / "echd-capture"
)
_STAMPED = re.compile(r"^\d{10}-command-output-.*\.txt$")


def _capture_in(project: Path, extra_env: dict[str, str] | None = None) -> tuple[Path, str]:
    script = f"set -o pipefail\n{{ printf 'L%s\\n' 1 2 3 ; }} | '{ECHD_CAPTURE}' 2\n"
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(project), **(extra_env or {})},
    )
    assert result.returncode == 0, result.stderr
    for token in result.stdout.replace("\n", " ").split():
        cleaned = token.strip("()")
        if cleaned.startswith("/") and "command-output" in cleaned:
            return Path(cleaned), result.stdout
    raise AssertionError(f"No capture path found in output:\n{result.stdout}")


def test_the_default_is_a_stamped_name_in_ttl_60m(tmp_path: Path) -> None:
    capture, _out = _capture_in(tmp_path)

    assert capture.parent == tmp_path / "untracked" / "scratch" / "ttl-60m"
    assert _STAMPED.match(capture.name), capture.name
    assert capture.read_text(encoding="utf-8") == "L1\nL2\nL3\n"


def test_nothing_is_written_to_the_old_unswept_folder(tmp_path: Path) -> None:
    _capture_in(tmp_path)

    assert not (tmp_path / "untracked" / "captures").exists()


def test_the_explicit_override_still_wins(tmp_path: Path) -> None:
    chosen = tmp_path / "chosen"

    capture, _out = _capture_in(tmp_path, {"ECHD_CAPTURE_DIR": str(chosen)})

    assert capture.parent == chosen
