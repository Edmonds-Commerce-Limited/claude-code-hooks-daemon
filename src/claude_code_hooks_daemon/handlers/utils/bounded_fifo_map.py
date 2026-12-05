"""Re-export of :class:`~claude_code_hooks_daemon.utils.bounded_fifo_map.BoundedFifoMap`.

The map moved to ``utils`` (Plan 00648): importing it through ``handlers.utils``
runs that package's ``__init__``, which closes an import cycle for the low-level
modules (``path_exclusion``, ``shell_snapshot``) that now bound their caches with it.
"""

from __future__ import annotations

from claude_code_hooks_daemon.utils.bounded_fifo_map import BoundedFifoMap

__all__ = ["BoundedFifoMap"]
