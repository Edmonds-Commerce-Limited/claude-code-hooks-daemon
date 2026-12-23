"""Plan 00652 H7: the handler config-key conversion is cached and unchanged.

``HandlersConfig.validate_handler_dependencies`` converted every handler class name for
every event type on every config load (about 6,500 regex pairs a load). It now shares the
registry's ``handler_config_key``, which is cached. A cached result must equal the uncached
conversion for every handler class the registry discovers.
"""

from __future__ import annotations

import re

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.handlers.registry import HandlerRegistry, handler_config_key


def _uncached(name: str) -> str:
    s1 = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub("([a-z0-9])([A-Z])", r"\1_\2", s1).lower().removesuffix("_handler")


def test_every_discovered_handler_converts_as_before() -> None:
    registry = HandlerRegistry()
    registry.discover()
    names = [cls.__name__ for cls in registry._handlers.values()]
    assert names
    for name in names:
        assert handler_config_key(name) == _uncached(name), name


def test_the_conversion_is_cached() -> None:
    handler_config_key.cache_clear()
    handler_config_key("ScratchUnownedEntryHandler")
    handler_config_key("ScratchUnownedEntryHandler")
    info = handler_config_key.cache_info()
    assert info.hits == 1 and info.misses == 1


def test_a_second_config_validation_converts_nothing_new() -> None:
    Config.model_validate({"version": "2.0"})
    misses = handler_config_key.cache_info().misses
    Config.model_validate({"version": "2.0"})
    assert handler_config_key.cache_info().misses == misses
