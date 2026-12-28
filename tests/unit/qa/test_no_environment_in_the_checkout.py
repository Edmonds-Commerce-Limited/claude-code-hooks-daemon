"""The watcher of this folder's ``conftest.py`` reports an environment that a test makes (#1240).

Each case runs a child pytest in a small checkout that holds the real ``conftest.py``. The test
file there names no fixture, so only a watcher that applies by itself and checks can fail it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from tests.support.child_pytest import run_child_pytest

_MAKES_ONE = """
from pathlib import Path


def test_that_makes_an_environment():
    (Path(__file__).resolve().parents[3] / "untracked" / "venv-planted").mkdir()
"""
_MAKES_NONE = "def test_that_makes_none():\n    pass\n"


def _checkout(tmp_path: Path, test_file: str) -> Path:
    """A checkout with one test file, in which an older environment is there already."""
    checkout = tmp_path / "checkout"
    folder = checkout / "tests" / "unit" / "qa"
    folder.mkdir(parents=True)
    shutil.copyfile(Path(__file__).with_name("conftest.py"), folder / "conftest.py")
    (folder / "test_planted.py").write_text(test_file, encoding="utf-8")
    (checkout / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (checkout / "untracked" / "venv-older").mkdir(parents=True)
    return checkout


def _run(checkout: Path, tmp_path: Path, expected_returncode: int) -> str:
    return run_child_pytest(
        ["-q", "-p", "no:cacheprovider", "tests/unit/qa"],
        cwd=checkout,
        tmp_path=tmp_path,
        expected_returncode=expected_returncode,
        explain="the watcher of tests/unit/qa/conftest.py",
    ).stdout


def test_a_new_environment_is_an_error_and_stays(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path, _MAKES_ONE)
    shown = _run(checkout, tmp_path, expected_returncode=1)
    assert "1 passed, 1 error" in shown
    assert "made an environment in the checkout: ['venv-planted']" in shown
    assert (checkout / "untracked" / "venv-planted").is_dir()


def test_an_older_environment_is_no_error(tmp_path: Path) -> None:
    shown = _run(_checkout(tmp_path, _MAKES_NONE), tmp_path, expected_returncode=0)
    assert "1 passed" in shown
