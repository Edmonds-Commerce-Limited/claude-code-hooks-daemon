"""The items of a large removal vote, numbered in a file of their own (GitHub #1127).

A vote's prompt is passed on byte for byte and answered item by item, which nobody can do for
hundreds of commits. Past :data:`MAX_INLINE_CHARS` the items go into a file in the state store.
The prompt names the file and its sha256, and a line of the answer may cover a range of the
file's numbers. The dispatch gate and the recorder both compare the file with the sha256.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

#: The most characters of items a prompt lists itself.
MAX_INLINE_CHARS: Final[int] = 8000

_SPEC: Final[re.Pattern[str]] = re.compile(r"[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*")


@dataclass(frozen=True)
class Listing:
    """The numbered items of one vote, as the file at ``path`` holds them."""

    path: Path
    text: str
    items: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def listing_for(path: Path, items: Sequence[str], notes: Sequence[str] = ()) -> Listing | None:
    """The listing of ``items`` and further ``notes``, or None when a prompt can hold them."""
    if sum(len(line) + 1 for line in (*items, *notes)) <= MAX_INLINE_CHARS:
        return None
    numbered = [f"{number} {item}" for number, item in enumerate(items, start=1)]
    return Listing(path, "\n".join([*numbered, *notes]) + "\n", len(items))


def listing_problem(path: Path, sha256: str) -> str:
    """Why the file at ``path`` is not the one a request was made with; empty when it is."""
    try:
        found = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        return f"the inventory file {path} could not be read ({exc}); request the vote again"
    if found != sha256:
        return f"the inventory file {path} changed since the request; request the vote again"
    return ""


def numbers(spec: str, total: int) -> list[int] | None:
    """The item numbers ``spec`` names (``1-40,55``), or None unless all are in 1..total."""
    if _SPEC.fullmatch(spec) is None:
        return None
    found: list[int] = []
    for part in spec.split(","):
        first, _, last = part.partition("-")
        low, high = int(first), int(last or first)
        if not 1 <= low <= high <= total:
            return None
        found.extend(range(low, high + 1))
    return found
