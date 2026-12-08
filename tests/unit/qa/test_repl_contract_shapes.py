"""Tests for the measured Code Mode (REPL) shapes in the vendored hooks contract.

Plan 00650 Task 1.3. The shapes are MEASURED on a live Claude Code run, not
lifted from the docs, so they live under their own key
(``measured_tool_shapes``) and never touch the verbatim ``input_example``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.tools import ToolName

CONTRACT_DIR = Path(__file__).resolve().parents[3] / "contracts" / "claude-code-hooks"
SHAPES_KEY = "measured_tool_shapes"
REPL_EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure", "PostToolBatch")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _contract(event: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((CONTRACT_DIR / f"{event}.json").read_text("utf-8"))
    return data


def _shape(event: str, name: str) -> dict[str, Any]:
    shape: dict[str, Any] = _contract(event)[SHAPES_KEY][name]
    return shape


class TestToolNameRepl:
    def test_repl_constant(self) -> None:
        assert ToolName.REPL == "REPL"

    def test_repl_in_literal(self) -> None:
        from typing import get_args

        from claude_code_hooks_daemon.constants.tools import ToolNameLiteral

        assert "REPL" in get_args(ToolNameLiteral)

    def test_repl_is_not_open_during_usage_pause(self) -> None:
        from claude_code_hooks_daemon.utils.usage_pause_gate import PAUSE_ALLOWED_TOOLS

        assert ToolName.REPL not in PAUSE_ALLOWED_TOOLS


class TestReplContractShapes:
    @pytest.mark.parametrize("event", REPL_EVENTS)
    def test_event_file_still_parses_with_event_key(self, event: str) -> None:
        assert _contract(event)["event"] == event

    @pytest.mark.parametrize("event", REPL_EVENTS)
    def test_every_shape_declares_provenance(self, event: str) -> None:
        for name, shape in _contract(event)[SHAPES_KEY].items():
            assert shape["status"] == "MEASURED", name
            assert shape["claude_code_version"], name
            assert shape["notes"].strip(), name
            assert isinstance(shape["input_example"], dict), name

    @pytest.mark.parametrize("event", REPL_EVENTS)
    def test_examples_use_placeholder_ids_only(self, event: str) -> None:
        text = json.dumps(_contract(event)[SHAPES_KEY])
        for match in UUID_RE.findall(text):
            assert len(set(match.replace("-", ""))) == 1, f"non-placeholder UUID {match}"
        assert not re.search(r"toolu_0[0-9A-Za-z]{20,}", text)

    def test_pre_tool_use_repl_carries_code(self) -> None:
        example = _shape("PreToolUse", "REPL")["input_example"]
        assert example["tool_name"] == ToolName.REPL
        assert isinstance(example["tool_input"]["code"], str)
        assert example["hook_event_name"] == "PreToolUse"

    def test_pre_tool_use_inner_call_has_repl_prefix(self) -> None:
        example = _shape("PreToolUse", "REPL inner call")["input_example"]
        assert example["tool_name"] == ToolName.BASH
        assert example["tool_use_id"].startswith("repl_")

    def test_post_tool_use_repl_response_keys(self) -> None:
        shape = _shape("PostToolUse", "REPL")
        response = shape["input_example"]["tool_response"]
        assert {"code", "result", "stdout", "stderr", "refusedCalls"} <= set(response)
        assert "toolsUsed" not in response
        assert "toolsUsed" in shape["optional_tool_response_fields"]

    def test_post_tool_use_inner_call_has_repl_prefix(self) -> None:
        example = _shape("PostToolUse", "REPL inner call")["input_example"]
        assert example["tool_use_id"].startswith("repl_")

    def test_denied_inner_call_has_no_post_event_is_documented(self) -> None:
        notes = _shape("PostToolUse", "REPL")["notes"]
        assert "refusedCalls" in notes

    def test_failure_inner_call_shape(self) -> None:
        example = _shape("PostToolUseFailure", "REPL inner call")["input_example"]
        assert example["tool_use_id"].startswith("repl_")
        assert {"error", "is_interrupt", "duration_ms"} <= set(example)

    def test_batch_repl_entry_is_dispatch_receipt(self) -> None:
        example = _shape("PostToolBatch", "REPL")["input_example"]
        entry = example["tool_calls"][0]
        assert entry["tool_name"] == ToolName.REPL
        assert entry["tool_response"].startswith("(dispatched #")
