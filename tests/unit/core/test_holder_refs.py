"""Remote holder namespaces beyond branches (Plan 00656, fedora-desktop archive refs)."""

from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.holder_refs import (
    extra_namespaces,
    local_patterns,
    to_local,
    to_remote,
)


def test_the_default_namespace_is_branches_only() -> None:
    """No tag or archive ref holds commits by default: only a remote branch does (O2)."""
    assert BranchesConfig().holder_namespaces == ["refs/heads/*"]
    assert extra_namespaces(BranchesConfig()) == []


def test_an_explicit_archive_namespace_loads_with_a_deprecation_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        config = BranchesConfig.model_validate(
            {"holder_namespaces": ["refs/heads/*", "refs/archive/*"]}
        )
    assert config.holder_namespaces == ["refs/heads/*", "refs/archive/*"]
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("refs/archive/*" in m and "deprecated" in m for m in warned)


def test_branches_alone_draw_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        BranchesConfig.model_validate({"holder_namespaces": ["refs/heads/*"]})
        BranchesConfig.model_validate({})
    assert not [r for r in caplog.records if "holder_namespaces" in r.getMessage()]


def test_a_remote_ref_maps_to_a_private_local_copy_and_back() -> None:
    local = to_local("origin", "refs/archive/feat")
    assert local == "refs/hooks-daemon/holders/origin/archive/feat"
    assert to_remote("origin", local) == "refs/archive/feat"


def test_local_patterns_name_each_configured_namespace() -> None:
    assert local_patterns(BranchesConfig()) == []
    config = BranchesConfig.model_validate(
        {"holder_namespaces": ["refs/heads/*", "refs/archive/*"]}
    )
    assert local_patterns(config) == ["refs/hooks-daemon/holders/origin/archive"]


@pytest.mark.parametrize("bad", ["archive/*", "refs/archive", "refs/*/x/*", "refs/../x/*"])
def test_a_malformed_namespace_is_refused(bad: str) -> None:
    with pytest.raises(ValidationError):
        BranchesConfig.model_validate({"holder_namespaces": [bad]})
