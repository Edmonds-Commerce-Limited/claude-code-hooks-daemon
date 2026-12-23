"""A capped, comma-separated list of names: the first few, then how many more."""

from __future__ import annotations

from collections.abc import Sequence


def capped_names(names: Sequence[str], cap: int) -> str:
    """The first ``cap`` of ``names`` joined by commas, then ``+N more`` when there are more."""
    shown = ", ".join(names[:cap])
    hidden = len(names) - cap
    return f"{shown}, +{hidden} more" if hidden > 0 else shown
