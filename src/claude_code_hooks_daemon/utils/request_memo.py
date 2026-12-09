"""A memo for pure helpers, alive for one hook request only (Plan 00652 H5).

On one Bash event dozens of handlers parse the same command string with the same
shell helpers: per request, about a hundred ``split_unquoted_spans`` calls and forty
``scan_heredocs`` calls over a handful of distinct inputs. A helper decorated with
:func:`request_memoised` runs once per distinct argument tuple while a
:func:`request_memo_scope` is open on the calling thread, and on every call outside one.

The scope is opened by ``HandlerChain`` around one event's handler loop and closed
when the loop returns, so no value outlives the request that computed it: a later
request, a CLI call or a test outside a dispatch always recomputes. Only helpers
whose result is a function of their arguments and of state that is fixed for the
whole request (the event's cwd) may be decorated.

A mutable result is handed out as a copy (``copy``), so a caller that edits what it
was given cannot change what the next caller sees. An exception is not memoised, and
an argument that cannot be hashed makes that call run unmemoised.
"""

from __future__ import annotations

import contextvars
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from functools import wraps
from typing import Any, ParamSpec, Protocol, TypeVar, overload

P = ParamSpec("P")
R = TypeVar("R")
T = TypeVar("T")

# The memo maps (helper, positional arguments, sorted keyword arguments) to a result
# of that helper's own type; a mapping keyed across helpers cannot name one type.
_MemoKey = tuple[Callable[..., Any], tuple[Any, ...], tuple[tuple[str, Any], ...]]
_ACTIVE: contextvars.ContextVar[dict[_MemoKey, Any] | None] = contextvars.ContextVar(
    "request_memo", default=None
)


@contextmanager
def request_memo_scope() -> Iterator[None]:
    """Memoise the decorated helpers on this thread until the block ends.

    A nested scope starts empty and the outer one is restored when it ends.
    """
    token = _ACTIVE.set({})
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def _identity(value: T) -> T:
    return value


def copy_list(value: list[T]) -> list[T]:
    """A new list holding the same (immutable) items."""
    return list(value)


def copy_dict(value: dict[str, T]) -> dict[str, T]:
    """A new dict holding the same (immutable) values."""
    return dict(value)


class _MemoDecorator(Protocol):
    """A decorator that keeps the decorated helper's own signature, whatever it is.

    The no-argument form cannot bind the result type when it is called, only when
    it decorates; a generic ``__call__`` lets the type checker bind it there.
    """

    def __call__(self, helper: Callable[P, R], /) -> Callable[P, R]:
        """Return the memoised helper."""
        ...


@overload
def request_memoised() -> _MemoDecorator: ...


@overload
def request_memoised(copy: Callable[[R], R]) -> Callable[[Callable[P, R]], Callable[P, R]]: ...


def request_memoised(
    copy: Callable[[R], R] = _identity,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Memoise a pure helper for the length of one :func:`request_memo_scope`.

    Args:
        copy: Applied to every result handed out, so each caller owns a mutable one.
            The default hands out the stored value itself: only for immutable results.

    Returns:
        The decorator.
    """

    def decorate(helper: Callable[P, R]) -> Callable[P, R]:
        @wraps(helper)
        def memoised(*args: P.args, **kwargs: P.kwargs) -> R:
            memo = _ACTIVE.get()
            if memo is None:
                return helper(*args, **kwargs)
            key: _MemoKey = (helper, args, tuple(sorted(kwargs.items())))
            if not _hashable(key):
                return helper(*args, **kwargs)
            if key in memo:
                return copy(memo[key])
            result = helper(*args, **kwargs)
            memo[key] = result
            return copy(result)

        return memoised

    return decorate


def _hashable(key: Hashable) -> bool:
    try:
        hash(key)
    except TypeError:
        return False
    return True
