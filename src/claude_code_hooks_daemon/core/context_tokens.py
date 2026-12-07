"""The token count a session's context holds, read from a Status payload.

The status line, the context sidecar and the pre-limit compaction trigger all
measure the context in tokens, never as a percentage: ``used_percentage`` is a
share of the auto-compact window since Claude Code v2.1.336 (400K by default on
a 1M model, or whatever the user set), so it means something different with
auto-compact on or off, whereas ``total_input_tokens`` does not.
"""

from collections.abc import Mapping

_FULL_PERCENT = 100

# First Claude Code version whose ``total_input_tokens`` is the tokens the context
# holds; before it the field was a cumulative session total.
_CONTEXT_TOTAL_FROM_VERSION = (2, 1, 132)

# First Claude Code version whose ``used_percentage`` is a share of the
# auto-compact window rather than of ``context_window_size``. A payload from an
# older version carries the full-window share, so tokens can be derived from it.
_COMPACT_RELATIVE_PCT_FROM_VERSION = (2, 1, 336)


def _numeric(value: object) -> float | None:
    """``value`` as a float when it is a real number (not a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _parse_version(version: object) -> tuple[int, ...] | None:
    """``version`` as a ``major.minor.patch`` tuple, or None when it does not parse."""
    if not isinstance(version, str):
        return None
    parts = version.split(".")
    if len(parts) != len(_COMPACT_RELATIVE_PCT_FROM_VERSION) or not all(
        part.isascii() and part.isdigit() for part in parts
    ):
        return None
    return tuple(int(part) for part in parts)


def read_context_tokens(hook_input: Mapping[str, object]) -> float | None:
    """Tokens the context holds, or None when they cannot be known.

    ``context_window.total_input_tokens`` is the figure: it is a plain token
    count and does not depend on the auto-compact setting. Booleans, strings and
    negative numbers are not a count. Before Claude Code v2.1.132 the field held
    a cumulative session total, so it is not used for a payload older than that.

    Otherwise the tokens are derived as
    ``used_percentage * context_window_size / 100``, but ONLY for a payload whose
    ``version`` is older than v2.1.336, where ``used_percentage`` is still a
    share of the full window. From v2.1.336 it is a share of the auto-compact
    window, which the payload does not name, so the product would be wrong; with
    no version, or an unparseable one, that cannot be ruled out either. In those
    cases the answer is None: showing nothing beats showing a wrong figure.
    """
    ctx_data = hook_input.get("context_window")
    if not isinstance(ctx_data, Mapping):
        return None
    version = _parse_version(hook_input.get("version"))
    total = _numeric(ctx_data.get("total_input_tokens"))
    cumulative_total = version is not None and version < _CONTEXT_TOTAL_FROM_VERSION
    if total is not None and total >= 0 and not cumulative_total:
        return total
    if version is None or version >= _COMPACT_RELATIVE_PCT_FROM_VERSION:
        return None
    pct = _numeric(ctx_data.get("used_percentage"))
    window = _numeric(ctx_data.get("context_window_size"))
    if pct is None or pct < 0 or window is None or window <= 0:
        return None
    return pct * window / _FULL_PERCENT
