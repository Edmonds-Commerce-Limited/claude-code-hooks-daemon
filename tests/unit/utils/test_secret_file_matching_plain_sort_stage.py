"""Text piped through ``sort`` or ``uniq`` stays text only while neither can write or run anything."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils import secret_file_matching as sfm

#: Prints a text that a later stage could write to a script or run.
_AWK = "awk '{ print \"cat !(x)\" }' f.txt"
#: Prints none of its own text, so no stage can get it.
_SILENT_AWK = "awk '{if(!(t in first)) first[t]=1}' f.txt"
_NEGATED_GROUP = "!("

_ONLY_PASSES_TEXT_ON = [
    "sort",
    "sort -u",
    "sort -rn",
    "sort -k2,2n",
    "sort -nrk 2",
    "sort -t, -k1",
    "uniq",
    "uniq -c",
    "sort | uniq -c | sort -rn | head -5",
]

_MAY_WRITE_OR_RUN = [
    "sort -o out.sh",
    "sort -oout.sh",
    "sort -uo out.sh",
    "sort --output=out.sh",
    "sort --outp out.sh",
    "sort --compress-program=./run.sh",
    "sort -T dir",
    "sort other.txt",
    "sort $OPTS",
    "sort '-oout.sh'",
    "uniq - out.sh",
    "uniq $OPTS",
    "sort | bash",
    "sort -u | tee out.sh",
    "uniq | xargs cat",
]


@pytest.mark.parametrize("stage", _ONLY_PASSES_TEXT_ON)
def test_a_program_piped_through_a_plain_sort_is_text(stage: str) -> None:
    assert _NEGATED_GROUP not in sfm._without_quoted_extglob_text(f"{_AWK} | {stage}")


@pytest.mark.parametrize("stage", _MAY_WRITE_OR_RUN)
def test_a_sort_that_may_write_or_run_keeps_the_program_judged(stage: str) -> None:
    assert _NEGATED_GROUP in sfm._without_quoted_extglob_text(f"{_AWK} | {stage}")


@pytest.mark.parametrize("stage", _MAY_WRITE_OR_RUN)
def test_a_program_that_prints_none_of_its_text_is_text_before_any_stage(stage: str) -> None:
    assert _NEGATED_GROUP not in sfm._without_quoted_extglob_text(f"{_SILENT_AWK} | {stage}")
