"""``branches.delete.slice_ceiling_seconds``: how long one ``delete-branch`` slice may grow (Plan 00671)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout


def test_the_ceiling_defaults_to_sixty_seconds() -> None:
    assert BranchesConfig().delete.slice_ceiling_seconds == 60


def test_the_ceiling_can_be_raised() -> None:
    config = BranchesConfig.model_validate({"delete": {"slice_ceiling_seconds": 300}})
    assert config.delete.slice_ceiling_seconds == 300


def test_the_ceiling_may_equal_the_hook_budget() -> None:
    config = BranchesConfig.model_validate(
        {"delete": {"slice_ceiling_seconds": Timeout.CHAIN_DEADLINE_DEFAULT}}
    )
    assert config.delete.slice_ceiling_seconds == Timeout.CHAIN_DEADLINE_DEFAULT


@pytest.mark.parametrize("value", [0, 5, 19.9, -1])
def test_a_ceiling_below_the_hook_budget_is_rejected_at_load(value: float) -> None:
    with pytest.raises(ValidationError, match="slice_ceiling_seconds"):
        BranchesConfig.model_validate({"delete": {"slice_ceiling_seconds": value}})


def test_an_unknown_delete_key_is_rejected() -> None:
    with pytest.raises(ValidationError):
        BranchesConfig.model_validate({"delete": {"slice_ceiling": 60}})
