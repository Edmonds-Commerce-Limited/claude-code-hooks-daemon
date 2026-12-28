"""The garbage collector is paused for a block, and left as it was found."""

import gc
from collections.abc import Iterator

import pytest

from claude_code_hooks_daemon.utils.garbage_collection import collections_paused


@pytest.fixture(autouse=True)
def _collector_on_again() -> Iterator[None]:
    yield
    gc.enable()


def test_is_off_inside_and_on_again_afterwards() -> None:
    with collections_paused():
        assert not gc.isenabled()
    assert gc.isenabled()


def test_is_on_again_after_an_error() -> None:
    with pytest.raises(ValueError, match="inside"), collections_paused():
        raise ValueError("inside")
    assert gc.isenabled()


def test_stays_off_for_a_caller_that_had_it_off() -> None:
    gc.disable()
    with collections_paused():
        assert not gc.isenabled()
    assert not gc.isenabled()


def test_an_inner_block_does_not_end_the_outer_one() -> None:
    with collections_paused():
        with collections_paused():
            pass
        assert not gc.isenabled()
    assert gc.isenabled()
