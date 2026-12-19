"""The defender prompt carries each earlier keep review once (Plan 00667, GitHub #880).

The downstream case (lts-infra.2): four branches of one stack, each voted on in turn and
kept. Each later branch shares the earlier commits, so every earlier keep record is the same
work, and each record repeats the reasons for the shared commits. The prompts grew 12, 18,
22 and 29 KB with the same text up to four times.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

from claude_code_hooks_daemon.core.branch_reject import (
    EARLIER_REVIEWS_MAX_CHARS,
    KeepRecord,
    compose_prompt,
)

NOW = 1_800_000_000.0
_REASONS = (
    "commit aaaa keeps the parser rewrite plan 00042 still references in Task 3.1",
    "commit bbbb carries the migration the release checklist lists as pending",
    "commit cccc is the only copy of the fixture the integration suite needs",
    "commit dddd holds the config surface walker that no merged commit replaces",
)


def _stack_keeps() -> list[KeepRecord]:
    """Four keeps over one stack; keep N repeats the reasons of keeps 1..N-1, plus its own."""
    keeps = []
    for index in range(4):
        keeps.append(
            KeepRecord(
                verdict_id=f"{index + 1:02d}" + "f" * 30,
                branch=f"stack-{index + 1}",
                tip=str(index + 1) * 40,
                commits=tuple(str(n + 1) * 40 for n in range(index + 1)),
                reasons=_REASONS[: index + 1],
                recorded_at=NOW - 3600 * (4 - index),
            )
        )
    return keeps


def _prompt(earlier: Sequence[KeepRecord]) -> str:
    return compose_prompt(
        nonce="0" * 32,
        branch="stack-5",
        tip="5" * 40,
        default_sha="9" * 40,
        commits=(("5" * 40, "add the fifth layer"),),
        paths=("src/fifth.py",),
        earlier=earlier,
        reasons="superseded by the merged rewrite",
    )


def test_every_earlier_reason_is_quoted_exactly_once() -> None:
    prompt = _prompt(_stack_keeps())
    for reason in _REASONS:
        assert prompt.count(reason) == 1, reason


def test_every_earlier_review_is_named_once_by_reference() -> None:
    prompt = _prompt(_stack_keeps())
    for keep in _stack_keeps():
        assert prompt.count(keep.verdict_id) == 1
        assert f"{keep.branch} at {keep.tip[:12]}" in prompt


def test_a_review_whose_reasons_are_all_quoted_is_listed_by_reference_only() -> None:
    first = _stack_keeps()[0]
    repeat = KeepRecord(
        verdict_id="99" + "e" * 30,
        branch="stack-1b",
        tip="7" * 40,
        commits=first.commits,
        reasons=first.reasons,
        recorded_at=first.recorded_at + 60,
    )
    prompt = _prompt([first, repeat])
    assert prompt.count(_REASONS[0]) == 1
    assert repeat.verdict_id in prompt
    assert "its reasons are quoted in this list" in prompt


def test_the_reviews_are_listed_oldest_first() -> None:
    keeps = _stack_keeps()
    prompt = _prompt(list(reversed(keeps)))
    positions = [prompt.index(keep.verdict_id) for keep in keeps]
    assert positions == sorted(positions)


def test_the_prompt_grows_by_a_reference_line_not_a_record_per_vote() -> None:
    keeps = _stack_keeps()
    sizes = [len(_prompt(keeps[: n + 1])) for n in range(4)]
    growth = [later - earlier for earlier, later in pairwise(sizes)]
    # Each later vote adds one reference line and one new reason, never the earlier text again.
    for step, added in enumerate(growth, start=1):
        assert added < len(_REASONS[step]) + 200, (step, added)


def test_the_section_stays_inside_its_bound_and_counts_what_it_leaves_out() -> None:
    many = [
        KeepRecord(
            verdict_id=f"{index:02d}" + "a" * 30,
            branch=f"layer-{index}",
            tip=f"{index:02d}" * 20,
            commits=(f"{index:02d}" * 20,),
            reasons=(f"reason {index} " + "x" * 400,),
            recorded_at=NOW - 60 * (40 - index),
        )
        for index in range(40)
    ]
    prompt = _prompt(many)
    start = prompt.index("Earlier reviews judged this work worth keeping")
    end = prompt.index("A concede verdict must answer")
    assert end - start <= EARLIER_REVIEWS_MAX_CHARS
    assert "more earlier keep reason" in prompt
    assert "Doubt means keep: do not concede" in prompt


def _section(prompt: str) -> str:
    start = prompt.index("Earlier reviews judged this work worth keeping")
    return prompt[start : prompt.index("A concede verdict must answer")]


def test_one_large_review_still_quotes_reasons_up_to_the_bound() -> None:
    big = KeepRecord(
        verdict_id="b" * 32,
        branch="big",
        tip="b" * 40,
        commits=("b" * 40,),
        reasons=tuple(f"reason {index:02d} " + "y" * 190 for index in range(20)),
        recorded_at=NOW - 60,
    )
    prompt = _prompt([big])
    section = _section(prompt)
    quoted = [index for index in range(20) if f"reason {index:02d} " in section]
    assert len(quoted) >= 10
    assert big.verdict_id in section
    assert len(section) <= EARLIER_REVIEWS_MAX_CHARS
    assert f"{20 - len(quoted)} more earlier keep reason" in section
    assert "Doubt means keep" in section


def test_a_long_reason_is_clipped_not_dropped() -> None:
    keep = KeepRecord(
        verdict_id="c" * 32,
        branch="long",
        tip="c" * 40,
        commits=("c" * 40,),
        reasons=("start of a very long reason " + "z" * 5000,),
        recorded_at=NOW - 60,
    )
    section = _section(_prompt([keep]))
    assert "start of a very long reason" in section
    assert "(clipped; the rest stands)" in section
    assert len(section) <= EARLIER_REVIEWS_MAX_CHARS


def test_past_the_bound_the_newest_reviews_are_kept_and_every_omitted_one_named() -> None:
    many = [
        KeepRecord(
            verdict_id=f"{index:02d}" + "d" * 30,
            branch=f"layer-{index}",
            tip=f"{index:02d}" * 20,
            commits=(f"{index:02d}" * 20,),
            reasons=(f"reason {index} " + "x" * 400,),
            recorded_at=NOW - 60 * (12 - index),
        )
        for index in range(12)
    ]
    section = _section(_prompt(many))
    assert len(section) <= EARLIER_REVIEWS_MAX_CHARS
    assert f"reason 11 {'x' * 10}" in section
    for keep in many:
        assert keep.verdict_id in section, keep.verdict_id


def test_long_branch_names_keep_the_section_inside_its_bound() -> None:
    many = [
        KeepRecord(
            verdict_id=f"{index:02d}" + "e" * 30,
            branch="feature/" + "n" * 200 + str(index),
            tip=f"{index:02d}" * 20,
            commits=(f"{index:02d}" * 20,),
            reasons=(f"reason {index}",),
            recorded_at=NOW - 60 * (40 - index),
        )
        for index in range(40)
    ]
    assert len(_section(_prompt(many))) <= EARLIER_REVIEWS_MAX_CHARS


def test_a_review_never_claims_reasons_are_quoted_when_they_are_not() -> None:
    old = [
        KeepRecord(
            verdict_id=f"{index:02d}" + "f" * 30,
            branch=f"s-{index}",
            tip=f"{index:02d}" * 20,
            commits=(f"{index:02d}" * 20,),
            reasons=(f"distinct reason {index} " + "q" * 470,),
            recorded_at=NOW - 60 * (20 - index),
        )
        for index in range(9)
    ]
    newest = KeepRecord(
        verdict_id="99" + "e" * 30,
        branch="s-new",
        tip="9" * 40,
        commits=("9" * 40,),
        reasons=old[0].reasons,
        recorded_at=NOW,
    )
    section = _section(_prompt([*old, newest]))
    # The reason every later keep repeats belongs to the newest review, so it is quoted.
    assert "distinct reason 0 " in section
    for keep in [*old, newest]:
        line = next((ln for ln in section.splitlines() if keep.verdict_id in ln), "")
        if "its reasons are quoted" in line:
            assert all(reason[:40] in section for reason in keep.reasons), keep.verdict_id


def test_no_earlier_section_on_a_first_review() -> None:
    assert "Earlier review" not in _prompt([])
