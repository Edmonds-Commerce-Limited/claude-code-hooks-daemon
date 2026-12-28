"""What every test file of the QA scripts keeps to."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

_ENVIRONMENTS: Final = Path(__file__).resolve().parents[3] / "untracked"


def _environments() -> set[str]:
    return {found.name for found in _ENVIRONMENTS.glob("venv-*")}


@pytest.fixture(scope="module", autouse=True)
def _no_environment_is_made_in_the_checkout() -> Iterator[None]:
    """A test starts the QA scripts with the environment it runs in, and installs none (#1240).

    Only ``untracked/venv-*`` is looked at, the one name the scripts give a new environment.
    Another run in the same checkout that makes one meanwhile is reported here as well.
    """
    before = _environments()
    yield
    made = sorted(_environments() - before)
    assert not made, f"the tests of this file made an environment in the checkout: {made}"
