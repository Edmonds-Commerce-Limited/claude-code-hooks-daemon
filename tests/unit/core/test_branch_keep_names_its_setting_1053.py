"""A branch kept for its name is refused with the setting and the entry that keep it.

GitHub #1053 and #808: the refusal said "is protected or exempt" and nothing told the
reader which setting decided it.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import (
    never_a_candidate,
    never_candidate_patterns,
)

_CONFIG = BranchesConfig(default="prod", exempt=["dependabot/*"])


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("prod", "is the default branch"),
        ("main", "is protected or exempt: `main` in branches.protected_names"),
        ("dependabot/a", "is protected or exempt: `dependabot/*` in branches.exempt"),
    ],
)
def test_the_refusal_names_the_setting_and_the_entry(name: str, said: str) -> None:
    assert never_a_candidate(name, _CONFIG, "prod") == said


@pytest.mark.parametrize("name", ["work", "release/1.0"])
def test_any_other_name_is_a_candidate(name: str) -> None:
    config = BranchesConfig(default="prod", protected_names=["main", "release/*"])
    assert never_a_candidate(name, config, "prod") is None


def test_the_patterns_for_a_glob_list_are_as_before() -> None:
    assert never_candidate_patterns(_CONFIG, "prod") == (
        "prod",
        "main",
        "master",
        "develop",
        "trunk",
        "dependabot/*",
    )
