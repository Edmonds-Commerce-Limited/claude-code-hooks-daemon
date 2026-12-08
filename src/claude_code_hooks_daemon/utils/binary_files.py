"""One shared way to recognise a binary file, for the QA checkers that read text.

A checker that walks tracked files and decodes each as UTF-8 must not count an
image or other binary blob as a violation: it carries nothing to judge. The test
is the one git uses: a NUL byte within the first 8 KiB. A file that is genuinely
text but not valid UTF-8 has no NUL, so it is NOT binary here and still reaches
the reader, which reports it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

#: How much of a file's head is inspected. Matches git's own heuristic.
BINARY_SNIFF_BYTES: Final[int] = 8000


def is_binary_file(path: Path) -> bool:
    """Return True when ``path`` holds a NUL byte within its first 8000 bytes.

    Raises:
        OSError: If the file cannot be opened or read (callers report this).
    """
    with path.open("rb") as handle:
        return b"\x00" in handle.read(BINARY_SNIFF_BYTES)
