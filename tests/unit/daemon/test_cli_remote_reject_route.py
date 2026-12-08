"""The remote delete route is built once and shared (Step 10 review N2)."""

from pathlib import Path
from unittest.mock import MagicMock

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.daemon import cli


def test_has_remote_verdict_is_false_without_a_route() -> None:
    assert cli._has_remote_verdict(None, BranchesConfig(), "x") is False


def test_has_remote_verdict_reads_the_given_route_store() -> None:
    route = MagicMock()
    route.store.verdicts_named.return_value = ["v"]
    assert cli._has_remote_verdict(route, BranchesConfig(), "x") is True
    route.store.verdicts_named.assert_called_once()


def test_unavailable_route_refuses_each_name_with_the_reason() -> None:
    removed, refused = cli._delete_rejected_remotes(
        Path(), BranchesConfig(), "main", ["a", "b"], (None, "no main checkout")
    )
    assert removed == {}
    assert len(refused) == 2
    assert all("no main checkout" in line for line in refused)
