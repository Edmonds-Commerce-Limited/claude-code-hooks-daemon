#!/usr/bin/env python3
"""Write this source tree's config surface into the package (Plan 00645 Task 1.2).

The surface records which config keys, values and handler names a release
accepts; a config is judged against the surface of the release its
``daemon.expected_version`` pins. This writes ``config_surfaces/current.json``
from the running source tree and, with ``--release X.Y.Z``, the same text as
``config_surfaces/vX.Y.Z.json`` (CLAUDE/development/RELEASING.md, Step 3).

Usage:
    scripts/release/write_config_surface.py [--release X.Y.Z] [--dir PATH]

Exit codes:
    0 - written
    2 - bad arguments
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from claude_code_hooks_daemon.config.surface import (
    CURRENT_SURFACE_NAME,
    SURFACES_DIR,
    release_surface,
    render_surface,
    surface_file_name,
)


def main(argv: list[str]) -> int:
    """Write the current surface, and the release's copy when ``--release`` is given."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--release",
        type=surface_file_name,
        help="also write vX.Y.Z.json for this release",
    )
    parser.add_argument("--dir", type=Path, default=SURFACES_DIR, help="surfaces directory")
    args = parser.parse_args(argv)
    names = [CURRENT_SURFACE_NAME]
    if args.release is not None:
        names.append(args.release)
    text = render_surface(release_surface())
    target: Path = args.dir
    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        (target / name).write_text(text, encoding="utf-8")
        print(target / name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
