"""The environment that runs the tests, handed to a script a test starts (#1240).

Without it a QA script looks for an environment of the checkout, and installs one where it finds
none.
"""

from __future__ import annotations

import sys


def running_environment() -> dict[str, str]:
    """The variable by which the scripts take the environment of the running interpreter."""
    return {"HOOKS_DAEMON_VENV_PATH": sys.prefix}


__all__ = ["running_environment"]
