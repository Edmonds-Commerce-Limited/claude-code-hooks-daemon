"""Shapes the injected CLAUDE.md block can render its rules in (Plan 00644).

``claude_md.rules_format`` selects one. ``TIERED`` is the default; ``LIST`` and
``TABLE`` are kept for one release cycle as an escape hatch.
"""

from enum import StrEnum
from typing import Final

#: ``claude_md.max_block_tokens``'s default, in estimated tokens
#: (``utils/token_estimate.py``). The full-library tiered render with nothing
#: promoted must fit inside it (tests/integration/test_claude_md_tiered_rendering.py).
DEFAULT_MAX_BLOCK_TOKENS: Final[int] = 5000


class ClaudeMdRulesFormat(StrEnum):
    """How enforced rules not under a promoted handler are rendered.

    - ``TIERED``: hot rules as ``ID: blocked - fix`` lines, every other
      enforcing handler as one ``key: blocked [IDs]`` line, advisories as one
      line of names, each tier in an XML section tag.
    - ``LIST``: every such rule as one ``ID: blocked - fix`` line.
    - ``TABLE``: the padded ``| ID | Blocked | Why | Fix |`` table.
    """

    TIERED = "tiered"
    LIST = "list"
    TABLE = "table"
