# Callout: `branch-keep --lift` lifts a keep that no longer has a reason to stand

**Plan**: 00646
**Audience**: everyone

- **`hooks-daemon branch-keep <name> --lift --reason "<why>"` lifts a keep.** A stale keep used to hold a merged-pool slot until the branch went dormant. A lift works on a branch in any state, prints `Lifted the keep on <name>: <reason>`, and pushes like a keep (a failed push is reported with its retry command). It exits 2 when the branch is not kept and 1 on any other error. `--reason` is still required.
- **A lift is recorded, not a deletion.** The note gains `Lifted-Reason`/`Lifted-By`/`Lifted-At` lines and the keep stays as history, because deleting the note would let the remote's copy bring the keep back. Keeps and lifts are events: the newest by timestamp decides (a lift wins a tie), across the local ref and the remote's tracking ref, so a re-keep after a lift stands.
- **Safe for an agent to run.** A lifted branch becomes eligible for `branch-sweep --clean` again, which deletes only what its proof shows loses nothing.
