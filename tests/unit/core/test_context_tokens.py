"""Tests for ``read_context_tokens``: the one reader of the context's token count."""

from typing import Any

import pytest

from claude_code_hooks_daemon.core.context_tokens import read_context_tokens

_SIZE_1M = 1_000_000


def _payload(
    *,
    total: object = None,
    pct: object = None,
    size: object = None,
    version: object = None,
) -> dict[str, Any]:
    ctx: dict[str, Any] = {}
    if total is not None:
        ctx["total_input_tokens"] = total
    if pct is not None:
        ctx["used_percentage"] = pct
    if size is not None:
        ctx["context_window_size"] = size
    payload: dict[str, Any] = {"context_window": ctx}
    if version is not None:
        payload["version"] = version
    return payload


class TestReadContextTokens:
    """The count comes from total_input_tokens, with a narrow older-payload fallback."""

    def test_reads_total_input_tokens(self) -> None:
        assert read_context_tokens(_payload(total=400_000, pct=40, size=_SIZE_1M)) == 400_000.0

    def test_total_wins_over_the_percentage(self) -> None:
        """Auto-compact on or off, the figure is the token count, never derived."""
        on = _payload(total=400_000, pct=100, size=_SIZE_1M, version="2.1.400")
        off = _payload(total=400_000, pct=40, size=_SIZE_1M, version="2.1.400")
        assert read_context_tokens(on) == read_context_tokens(off) == 400_000.0

    @pytest.mark.parametrize("version", ["2.1.131", "2.1.6", "2.0.9"])
    def test_cumulative_total_before_2_1_132_is_not_the_context(self, version: str) -> None:
        """Before 2.1.132 total_input_tokens held cumulative session totals."""
        payload = _payload(total=9_000_000, pct=40, size=_SIZE_1M, version=version)
        assert read_context_tokens(payload) == pytest.approx(400_000.0)

    @pytest.mark.parametrize("version", ["2.1.132", "2.1.200", "2.1.336"])
    def test_total_is_trusted_from_2_1_132(self, version: str) -> None:
        payload = _payload(total=123_000, pct=40, size=_SIZE_1M, version=version)
        assert read_context_tokens(payload) == 123_000.0

    def test_cumulative_total_without_a_usable_percentage_shows_nothing(self) -> None:
        payload = _payload(total=9_000_000, size=_SIZE_1M, version="2.1.100")
        assert read_context_tokens(payload) is None

    def test_zero_is_a_real_reading(self) -> None:
        assert read_context_tokens(_payload(total=0, pct=0, size=_SIZE_1M)) == 0.0

    @pytest.mark.parametrize("version", ["2.1.335", "2.0.9", "1.9.99", "2.1.90"])
    def test_older_payload_derives_tokens_from_the_percentage(self, version: str) -> None:
        payload = _payload(pct=42.5, size=_SIZE_1M, version=version)
        assert read_context_tokens(payload) == pytest.approx(425_000.0)

    @pytest.mark.parametrize("version", ["2.1.336", "2.1.400", "2.2.0", "3.0.0"])
    def test_current_payload_without_tokens_shows_nothing(self, version: str) -> None:
        """The percentage is then a share of the compact window: tokens cannot be known."""
        assert read_context_tokens(_payload(pct=71, size=_SIZE_1M, version=version)) is None

    @pytest.mark.parametrize("version", [None, "", "garbage", "2.1", 2.1, True, "2.1.x"])
    def test_unknown_version_without_tokens_shows_nothing(self, version: object) -> None:
        assert read_context_tokens(_payload(pct=71, size=_SIZE_1M, version=version)) is None

    @pytest.mark.parametrize("size", [None, 0, -1, "1000000", True])
    def test_older_payload_without_a_usable_window_shows_nothing(self, size: object) -> None:
        assert read_context_tokens(_payload(pct=50, size=size, version="2.1.90")) is None

    @pytest.mark.parametrize("pct", [None, "50", True, -1.0])
    def test_older_payload_without_a_usable_percentage_shows_nothing(self, pct: object) -> None:
        assert read_context_tokens(_payload(pct=pct, size=_SIZE_1M, version="2.1.90")) is None

    @pytest.mark.parametrize("bad", [True, "400000", -5, [1], {"a": 1}])
    def test_unusable_total_is_treated_as_absent(self, bad: object) -> None:
        payload = _payload(total=bad, pct=50, size=_SIZE_1M, version="2.1.400")
        assert read_context_tokens(payload) is None

    def test_unusable_total_on_an_older_payload_falls_back(self) -> None:
        payload = _payload(total=True, pct=50, size=_SIZE_1M, version="2.1.90")
        assert read_context_tokens(payload) == pytest.approx(500_000.0)

    @pytest.mark.parametrize("payload", [{}, {"context_window": None}, {"context_window": []}])
    def test_missing_context_window_shows_nothing(self, payload: dict[str, Any]) -> None:
        assert read_context_tokens(payload) is None
