"""Whether a repository is a copy of another one, and since when it is on disk (GitHub #1111).

A clone has a git directory of its own, so ``utils.git_checkouts`` rightly calls it another
repository. A guard that must know it for a copy asks here: two repositories are copies when
they share a remote, or when one was cloned from the other's folder, also through a clone in
between. Repositories without a remote in common are not compared by their commits.
"""

import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Final
from urllib.parse import unquote, urlsplit

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_checkouts import (
    Checkout,
    CheckoutUndecidableError,
    enclosing_checkout,
)
from claude_code_hooks_daemon.utils.git_repo import GitRepo

logger = logging.getLogger(__name__)

_FILE_SCHEME: Final = "file"
_GIT_SUFFIX: Final = ".git"
#: ``user@host:path``; a slash before the colon makes it a folder, as git reads it.
_SCP_ADDRESS: Final = re.compile(r"(?:[^/:@]+@)?(?P<host>[^/:@]+):(?P<path>.+)")
#: How many clones of clones are followed.
_MAX_STEPS: Final = 4
#: The clock of a file's time may lag the clock of the process by a kernel tick.
_CLOCK_LAG_SECONDS: Final = 0.02


def remote_identity(address: str) -> str | None:
    """``host/path`` of a remote address, the same for https and ssh; ``None`` for a folder."""
    if "://" in address:
        parts = urlsplit(address)
        if parts.scheme == _FILE_SCHEME or not parts.hostname:
            return None
        host, path = parts.hostname, parts.path
    else:
        scp = _SCP_ADDRESS.fullmatch(address)
        if scp is None:
            return None
        host, path = scp.group("host"), scp.group("path")
    return f"{host.lower()}/{path.strip('/').removesuffix(_GIT_SUFFIX)}"


def is_copy_of(copy: Path, home: Path) -> bool:
    """Whether the repository with the git directory ``copy`` is a copy of that of ``home``."""
    return not set(_identities(copy)).isdisjoint(_identities(home))


def exists_since(git_dir: Path, moment: float) -> bool:
    """Whether the repository of ``git_dir`` was put on disk at ``moment`` or later.

    The oldest change time of the files at the top of the git directory answers it: git writes
    some of them once, and a copy made with ``cp -a`` cannot carry a change time over.
    """
    try:
        times = [entry.stat().st_ctime for entry in git_dir.iterdir() if entry.is_file()]
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a git directory that cannot be read has no known age, and the caller only "
            "acts on a repository it knows to be new",
            level=logging.DEBUG,
        )
        return False
    return bool(times) and min(times) >= moment - _CLOCK_LAG_SECONDS


def _identities(git_dir: Path) -> Iterator[Path | str]:
    """The git directory, those it was cloned from, and the identity of each remote."""
    seen = {git_dir}
    level = [git_dir]
    yield git_dir
    for _ in range(_MAX_STEPS):
        below: list[Path] = []
        for directory in level:
            for address in GitRepo(directory).remote_urls():
                identity = remote_identity(address)
                if identity is not None:
                    yield identity
                    continue
                source = _source_folder(address, directory)
                if source is not None and source not in seen:
                    seen.add(source)
                    below.append(source)
                    yield source
        level = below


def _source_folder(address: str, git_dir: Path) -> Path | None:
    """The git directory of the folder that ``address`` names, or ``None``."""
    folder = unquote(urlsplit(address).path) if "://" in address else address
    # Git reads a relative address from the root of the working tree.
    named = git_dir.parent / folder
    if not named.is_dir():
        return None
    decided = True
    found: Checkout | None = None
    try:
        found = enclosing_checkout(named)
    except CheckoutUndecidableError as exc:
        decided = False
        log_and_continue(
            logger,
            exc,
            reason="a remote folder whose git marker cannot be read is no known source",
            level=logging.DEBUG,
        )
    if not decided:
        return None
    if found is not None and named.resolve() in (found.root, found.common_dir):
        return found.common_dir
    return named.resolve()
