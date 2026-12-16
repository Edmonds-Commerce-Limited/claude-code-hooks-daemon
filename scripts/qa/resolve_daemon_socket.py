#!/usr/bin/env python3
"""Print the socket path the daemon binds for a project.

Usage:
    resolve_daemon_socket.py <project-root>

The answer is ``paths.get_socket_path``, the function the daemon itself binds
with: it honours ``CLAUDE_HOOKS_SOCKET_PATH`` and, when the natural path in the
untracked directory is over the AF_UNIX limit, gives the runtime-directory
fallback the daemon moved to. Shell scripts call this rather than globbing for
a socket, so there is one source of truth for where the socket is.

Exit codes:
    0 -- the path was printed
    2 -- no project root was given
"""

from __future__ import annotations

import sys
from pathlib import Path

_USAGE_ERROR = 2


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return _USAGE_ERROR
    from claude_code_hooks_daemon.daemon.paths import get_socket_path

    print(get_socket_path(Path(argv[0])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
