"""Remote holder namespaces beyond branches (Plan 00656, fedora-desktop archive refs)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.holder_refs import (
    extra_namespaces,
    local_patterns,
    to_local,
    to_remote,
)


def test_the_default_namespaces_are_branches_and_archives() -> None:
    assert BranchesConfig().holder_namespaces == ["refs/heads/*", "refs/archive/*"]
    assert extra_namespaces(BranchesConfig()) == ["refs/archive/*"]


def test_a_remote_ref_maps_to_a_private_local_copy_and_back() -> None:
    local = to_local("origin", "refs/archive/feat")
    assert local == "refs/hooks-daemon/holders/origin/archive/feat"
    assert to_remote("origin", local) == "refs/archive/feat"


def test_local_patterns_name_each_configured_namespace() -> None:
    assert local_patterns(BranchesConfig()) == ["refs/hooks-daemon/holders/origin/archive"]
    config = BranchesConfig.model_validate({"holder_namespaces": ["refs/heads/*"]})
    assert local_patterns(config) == []


@pytest.mark.parametrize("bad", ["archive/*", "refs/archive", "refs/*/x/*", "refs/../x/*"])
def test_a_malformed_namespace_is_refused(bad: str) -> None:
    with pytest.raises(ValidationError):
        BranchesConfig.model_validate({"holder_namespaces": [bad]})
