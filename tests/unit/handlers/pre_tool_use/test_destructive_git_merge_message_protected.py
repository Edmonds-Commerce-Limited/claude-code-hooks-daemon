"""The mid-merge side-checkout proof never reads a merge message the protected set covers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.utils import secret_file_matching


def _git_text(directory: Path, *arguments: str) -> str:
    if arguments[:2] == ("rev-parse", "--git-path"):
        return str(directory / "MERGE_MSG")
    return "a" * 40


def test_a_protected_merge_message_is_not_read(tmp_path: Path) -> None:
    with (
        patch.object(destructive_git, "_git_text", side_effect=_git_text),
        patch.object(secret_file_matching, "path_is_protected", return_value=True) as protected,
        pytest.raises(destructive_git._CheckoutUnproven),
    ):
        destructive_git._merge_labels(tmp_path, diff3=False)
    protected.assert_called_once()
    assert protected.call_args.args[0] == str(tmp_path / "MERGE_MSG")


def test_a_configured_glob_covering_the_merge_message_refuses(tmp_path: Path) -> None:
    (tmp_path / "MERGE_MSG").write_text("Merge branch 'topic'\n", encoding="utf-8")
    with (
        patch.object(destructive_git, "_git_text", side_effect=_git_text),
        patch.object(
            secret_file_matching, "resolve_configured_patterns", return_value=("**/MERGE_MSG",)
        ),
        pytest.raises(destructive_git._CheckoutUnproven),
    ):
        destructive_git._merge_labels(tmp_path, diff3=False)


def test_an_unprotected_merge_message_is_read(tmp_path: Path) -> None:
    (tmp_path / "MERGE_MSG").write_text("Merge branch 'topic'\n", encoding="utf-8")
    with (
        patch.object(destructive_git, "_git_text", side_effect=_git_text),
        patch.object(secret_file_matching, "path_is_protected", return_value=False),
    ):
        assert destructive_git._merge_labels(tmp_path, diff3=False)[1] == "topic"
