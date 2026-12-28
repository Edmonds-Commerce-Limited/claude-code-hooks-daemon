"""When the garbage collector of this process may run."""

import gc
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def collections_paused() -> Iterator[None]:
    """Run no garbage collection inside the block; afterwards it is on again if it was before.

    Building the daemon's controller makes many objects that stay, and every full collection
    on the way reads all of them.
    """
    was_on = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_on:
            gc.enable()
