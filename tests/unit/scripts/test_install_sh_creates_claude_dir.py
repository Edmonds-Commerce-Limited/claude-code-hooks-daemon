"""install.sh creates a missing .claude/ instead of aborting (issue 396)."""

import subprocess
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout

_INSTALL_SH: Final[Path] = Path(__file__).resolve().parents[3] / "install.sh"


def _run(cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_INSTALL_SH)],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=Timeout.QA_TEST_TIMEOUT,
        check=False,
    )


def test_fresh_git_repo_without_claude_dir_is_not_rejected(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    result = _run(tmp_path)
    assert "No .claude directory found" not in result.stdout + result.stderr
    assert (tmp_path / ".claude").is_dir()


def test_existing_claude_contents_are_left_untouched(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    claude = tmp_path / ".claude"
    claude.mkdir()
    (claude / "settings.json").write_text("{}", encoding="utf-8")
    _run(tmp_path)
    assert (claude / "settings.json").read_text(encoding="utf-8") == "{}"


def test_non_git_directory_is_rejected_without_creating_claude(tmp_path: Path) -> None:
    result = _run(tmp_path)
    assert result.returncode != 0
    assert "No .git directory found" in result.stdout + result.stderr
    assert not (tmp_path / ".claude").exists()
