"""Whether Code Mode is in play: the one reading of the env var (Plan 00650).

Code Mode is requested by ``CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1``, but the env
var is a REQUEST only: a resumed session can ignore it, so only the session
itself can confirm Code Mode, by offering the ``REPL`` tool. Callers therefore
report "requested" from the environment and, separately, whether the ``REPL``
tool was observed, and say "unknown" when they cannot look.

``optimal_config_checker`` and the bug reporters both read the request through
:func:`code_mode_requested`, so they cannot disagree about what counts as on.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Final

CODE_MODE_ENV_VAR: Final[str] = "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE"
_CODE_MODE_ON_VALUE: Final[str] = "1"


def code_mode_requested(environ: Mapping[str, str] | None = None) -> bool:
    """Return True when the environment requests Code Mode.

    Args:
        environ: The environment to read; the process environment when None.

    Returns:
        True only when the env var is exactly "1", the value Claude Code reads
        as on.
    """
    env = os.environ if environ is None else environ
    return env.get(CODE_MODE_ENV_VAR, "") == _CODE_MODE_ON_VALUE


def code_mode_report_line(*, requested: bool, repl_observed: bool | None) -> str:
    """The Code Mode facts a report carries, and nothing more.

    Reports are published, so the line names no path, no variable and no
    value: just the two facts.

    Args:
        requested: Whether the environment requested Code Mode.
        repl_observed: Whether the session's transcript showed the REPL tool in
            use, or None when the caller did not locate the transcript.

    Returns:
        For example "requested (env), observed: unknown".
    """
    requested_text = "requested (env)" if requested else "not requested (env)"
    if repl_observed is None:
        observed_text = "observed: unknown"
    elif repl_observed:
        observed_text = "REPL tool observed in this session"
    else:
        observed_text = "REPL tool not observed in this session"
    return f"{requested_text}, {observed_text}"
