"""The record of holder checks a superseded proof saves between runs (Plan 00671)."""

from __future__ import annotations

import json
from pathlib import Path

from claude_code_hooks_daemon.core.superseded_proof_records import (
    HolderRecord,
    ProofRecords,
)

CONTEXT = "v1:2.50.0:local:abc"


def _records(path: Path, context: str = CONTEXT) -> ProofRecords:
    return ProofRecords.load(path, context)


def test_a_record_survives_a_flush_and_a_reload(tmp_path: Path) -> None:
    path = tmp_path / "proofs.json"
    first = _records(path)
    first.put("tip1", "holder-a", "h1", HolderRecord(considered={"c1", "c2"}, covered={"c1"}))
    first.flush(live_tips={"tip1"})
    second = _records(path)
    record = second.get("tip1", "holder-a", "h1")
    assert record == HolderRecord(considered={"c1", "c2"}, covered={"c1"})
    assert second.progress("tip1") == 1


def test_another_context_never_reads_the_record(tmp_path: Path) -> None:
    path = tmp_path / "proofs.json"
    first = _records(path)
    first.put("tip1", "holder-a", "h1", HolderRecord(considered={"c1"}, covered={"c1"}))
    first.flush(live_tips={"tip1"})
    other = _records(path, "v1:2.50.0:remote:abc")
    assert other.get("tip1", "holder-a", "h1") is None
    assert other.progress("tip1") == 0


def test_a_moved_holder_or_branch_tip_misses(tmp_path: Path) -> None:
    records = _records(tmp_path / "proofs.json")
    records.put("tip1", "holder-a", "h1", HolderRecord(considered={"c1"}, covered=set()))
    assert records.get("tip1", "holder-a", "h2") is None
    assert records.get("tip2", "holder-a", "h1") is None


def test_flush_drops_entries_whose_branch_tip_is_gone(tmp_path: Path) -> None:
    path = tmp_path / "proofs.json"
    records = _records(path)
    records.put("old", "holder-a", "h1", HolderRecord(considered={"c1"}, covered=set()))
    records.put("new", "holder-a", "h1", HolderRecord(considered={"c1"}, covered=set()))
    records.flush(live_tips={"new"})
    reread = _records(path)
    assert reread.get("old", "holder-a", "h1") is None
    assert reread.get("new", "holder-a", "h1") is not None


def test_two_writers_keep_each_others_entries(tmp_path: Path) -> None:
    path = tmp_path / "proofs.json"
    one, two = _records(path), _records(path)
    one.put("tip1", "holder-a", "h1", HolderRecord(considered={"c1"}, covered=set()))
    two.put("tip1", "holder-b", "h2", HolderRecord(considered={"c1"}, covered=set()))
    one.flush(live_tips={"tip1"})
    two.flush(live_tips={"tip1"})
    merged = _records(path)
    assert merged.progress("tip1") == 2


def test_a_damaged_file_reads_as_empty(tmp_path: Path) -> None:
    path = tmp_path / "proofs.json"
    for text in ("{ torn", json.dumps({"version": -1, "entries": {"x": 1}}), "[]", ""):
        path.write_text(text, encoding="utf-8")
        assert _records(path).progress("tip1") == 0
    path.write_bytes(b"\x00\xff\xfe")
    assert _records(path).progress("tip1") == 0


def test_a_malformed_entry_is_ignored_not_trusted(tmp_path: Path) -> None:
    path = tmp_path / "proofs.json"
    key = f"{CONTEXT}:tip1:holder-a:h1"
    document = {"version": 1, "entries": {key: {"considered": "nope", "covered": [1]}}}
    path.write_text(json.dumps(document), encoding="utf-8")
    assert _records(path).get("tip1", "holder-a", "h1") is None


def test_flush_leaves_no_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "proofs.json"
    records = _records(path)
    records.put("tip1", "holder-a", "h1", HolderRecord(considered={"c1"}, covered=set()))
    records.flush(live_tips={"tip1"})
    assert sorted(p.name for p in path.parent.iterdir()) == ["proofs.json", "proofs.json.lock"]
