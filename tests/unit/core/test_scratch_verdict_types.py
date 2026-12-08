"""The scratch verdict vocabulary lives in a module light enough for handler discovery.

``core.scratch_verdict`` pulls in the walk, repository and reference readers to judge an
entry. Handlers that only name a verdict or the keep marker import
``scratch_verdict_types``; ``scratch_verdict`` re-exports the same objects, so there is
one definition.
"""

from claude_code_hooks_daemon.core import scratch_verdict, scratch_verdict_types


class TestVerdictTypes:
    """The vocabulary has one definition, shared by both modules."""

    def test_scratch_verdict_reexports_the_same_objects(self) -> None:
        for name in ("KEEP_MARKER", "Verdict", "Proof", "RepositoryMarker", "Judgement"):
            assert getattr(scratch_verdict, name) is getattr(scratch_verdict_types, name)

    def test_keep_marker_is_the_scratch_keep_file(self) -> None:
        assert scratch_verdict_types.KEEP_MARKER == ".scratch-keep"

    def test_judgement_defaults_carry_no_hold(self) -> None:
        judgement = scratch_verdict_types.Judgement(
            verdict=scratch_verdict_types.Verdict.LIVE,
            reasons=("busy",),
            proofs=(),
            repository=scratch_verdict_types.RepositoryMarker.NONE,
            git_markers=(),
        )
        assert judgement.ttl_hold is None
        assert judgement.uncovered == ()
        assert judgement.uncovered_count == 0
