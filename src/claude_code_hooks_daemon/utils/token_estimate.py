"""A dependency-free token estimate for always-loaded text (Plan 00644).

The daemon carries no tokenizer. On the line forms of the injected CLAUDE.md
block, characters divided by 3.6 tracked tiktoken's cl100k count within about
10% (DESIGN-PROGRESSIVE-DISCLOSURE.md section 9). It is an estimate of
Claude's count, not a measurement. Padded markdown tables run far more
characters per token, so on them it overstates the cost.
"""

from __future__ import annotations

import math
from typing import Final

CHARS_PER_TOKEN_ESTIMATE: Final[float] = 3.6


def estimate_tokens(text: str) -> int:
    """``text``'s length over :data:`CHARS_PER_TOKEN_ESTIMATE`, rounded up."""
    return math.ceil(len(text) / CHARS_PER_TOKEN_ESTIMATE)
