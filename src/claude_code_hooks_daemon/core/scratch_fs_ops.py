"""Filesystem helpers shared by the archive claim and the hold store (GitHub #1060).

Neutral on purpose: this module reaches no archive code and deletes nothing. It holds the plain
entry-name check and the no-replace rename, so the hold store can use them without importing
the deleting archive modules (a unit test guards that boundary).
"""

from __future__ import annotations

import ctypes
import os
from collections.abc import Callable
from typing import Final

#: ``renameat2`` flag: fail with ``EEXIST`` instead of replacing the destination.
RENAME_NOREPLACE: Final[int] = 1


class ClaimRefused(Exception):
    """The entry was not claimed or moved; nothing was renamed."""


def _load_renameat2() -> Callable[..., int] | None:
    libc = ctypes.CDLL(None, use_errno=True)
    func = getattr(libc, "renameat2", None)
    if func is None:
        return None
    func.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    func.restype = ctypes.c_int
    result: Callable[..., int] = func
    return result


#: The no-replace rename, or None where libc has none.
RENAMEAT2: Callable[..., int] | None = _load_renameat2()


def check_name(name: str) -> str:
    """Return ``name`` if it is one plain directory entry name; raise ``ValueError``."""
    if name in ("", ".", "..") or "/" in name or "\0" in name:
        raise ValueError(f"not a plain entry name: {name!r}")
    return name


def rename_noreplace_between(src_dir_fd: int, src: str, dst_dir_fd: int, dst: str) -> None:
    """Move plain name ``src`` of ``src_dir_fd`` to ``dst`` of ``dst_dir_fd``, never replacing.

    Fails with ``EEXIST`` if ``dst`` exists (a dangling link included), ``EXDEV``
    across devices; raises ``ValueError`` for a name that is not one plain entry.
    """
    check_name(src)
    check_name(dst)
    if RENAMEAT2 is None:
        raise ClaimRefused("no-replace rename (renameat2) is unavailable; nothing is moved")
    result = RENAMEAT2(src_dir_fd, os.fsencode(src), dst_dir_fd, os.fsencode(dst), RENAME_NOREPLACE)
    if result != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), src)


__all__ = [
    "RENAMEAT2",
    "RENAME_NOREPLACE",
    "ClaimRefused",
    "check_name",
    "rename_noreplace_between",
]
