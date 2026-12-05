"""``daemon.memory.rss_ceiling_mib``: the daemon's RSS ceiling option (Plan 00648 Task 3.1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import DaemonConfig, MemoryConfig

GENEROUS_DEFAULT_MIB = 768


def test_the_default_is_on_and_generous() -> None:
    assert MemoryConfig().rss_ceiling_mib == GENEROUS_DEFAULT_MIB
    assert DaemonConfig().memory.rss_ceiling_mib == GENEROUS_DEFAULT_MIB


def test_zero_disables_the_ceiling() -> None:
    assert MemoryConfig(rss_ceiling_mib=0).rss_ceiling_mib == 0


def test_a_negative_ceiling_is_refused() -> None:
    with pytest.raises(ValidationError, match="rss_ceiling_mib"):
        MemoryConfig(rss_ceiling_mib=-1)


def test_a_non_integer_ceiling_is_refused() -> None:
    with pytest.raises(ValidationError, match="rss_ceiling_mib"):
        MemoryConfig.model_validate({"rss_ceiling_mib": "lots"})


def test_the_option_loads_from_the_daemon_section() -> None:
    config = DaemonConfig.model_validate({"memory": {"rss_ceiling_mib": 2048}})
    assert config.memory.rss_ceiling_mib == 2048
