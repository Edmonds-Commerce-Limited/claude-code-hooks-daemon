"""Command-line entry point: relocate retired handler keys in one config file.

Kept apart from ``handler_key_audit`` so ``python -m`` runs a module nothing
else has already imported (running an already-imported module prints a runpy
RuntimeWarning on every call).
"""

from __future__ import annotations

import sys
from pathlib import Path

from claude_code_hooks_daemon.install.handler_key_audit import relocate_handler_keys_in_file


def main(argv: list[str]) -> int:
    """Relocate the keys in the named config file; print one line per key moved."""
    if len(argv) != 1:
        print("usage: python -m claude_code_hooks_daemon.install.relocate_handler_keys <config>")
        return 2
    for record in relocate_handler_keys_in_file(Path(argv[0])):
        print(record.summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
