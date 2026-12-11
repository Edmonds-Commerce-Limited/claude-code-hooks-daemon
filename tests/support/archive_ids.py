"""Archive ids for fixtures: production no longer mints them (scratch is never archived)."""

from __future__ import annotations

import secrets
import time


def new_archive_id() -> str:
    """A fresh archive id: a UTC stamp and 48 random bits, in the store's id shape."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return f"{stamp}-{secrets.token_hex(6)}"
