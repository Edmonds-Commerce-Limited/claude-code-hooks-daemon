"""Issue #897: the introduction-release record covers every opt-in handler.

Kept apart from the behavioural restore tests so that this import of the
private map cannot stop those collecting.
"""

from __future__ import annotations

from claude_code_hooks_daemon.handlers.registry import iter_builtin_handler_classes
from claude_code_hooks_daemon.install.effective_handlers import _ADDED_IN_RELEASE


def test_every_opt_in_handler_has_a_recorded_introduction_release() -> None:
    opt_in = {
        ref.config_key
        for ref in iter_builtin_handler_classes()
        if not ref.handler_cls.default_enabled
    }

    assert opt_in <= set(_ADDED_IN_RELEASE), (
        "a new default-off handler must be recorded in _ADDED_IN_RELEASE, "
        "or the upgrade restore will never keep it running"
    )
