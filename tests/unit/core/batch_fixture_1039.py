"""The Plan 00671 Task 1.1 fixture: an 18-branch batch over 39 admitted holders.

Built from the helpers of ``test_branch_delete_decision`` (``World``, ``git``). Names are
synthetic. The batch holds four chains of two rebuilt merges, five plain superseded
branches, three not-merged branches on a path no holder touched and two not-merged
branches on ``shared.txt``, which every holder edited.
"""

from __future__ import annotations

from tests.unit.core.test_branch_delete_decision import World, git

HOLDER_COUNT = 30
TOPIC_COUNT = 8

CHAINS = tuple(f"ci/chain-{n}{side}" for n in range(4) for side in "ab")
SUPERSEDED = tuple(f"sup-{n}" for n in range(5))
NOT_MERGED_NEW = tuple(f"nm-new-{n}" for n in range(3))
NOT_MERGED_SHARED = tuple(f"nm-shared-{n}" for n in range(2))
BATCH = tuple(sorted((*CHAINS, *SUPERSEDED, *NOT_MERGED_NEW, *NOT_MERGED_SHARED)))


def _write_commit(world: World, filename: str, text: str, message: str) -> None:
    (world.work / filename).write_text(text)
    git(world.work, "add", filename)
    git(world.work, "commit", "-m", message)


def build_batch_world(world: World) -> World:
    """Fill ``world`` with the fixture; every branch is pushed except the batch."""
    work = world.work
    old_main = git(work, "rev-parse", "HEAD")
    for index in range(TOPIC_COUNT):
        git(work, "checkout", "-b", f"topic-{index}", old_main)
        _write_commit(world, f"topic-{index}.txt", f"topic {index}\n", f"topic {index}")
        git(work, "push", "-u", "origin", f"topic-{index}")
        git(work, "checkout", "main")
    for chain in range(4):
        first, second = f"ci/chain-{chain}a", f"ci/chain-{chain}b"
        git(work, "checkout", "-b", first, old_main)
        git(work, "merge", "--no-ff", "-m", f"merge {first}", f"topic-{2 * chain}")
        git(work, "checkout", "-b", second)
        git(work, "merge", "--no-ff", "-m", f"merge {second}", f"topic-{2 * chain + 1}")
        git(work, "checkout", "main")
    for index in range(TOPIC_COUNT):
        git(work, "merge", "--no-ff", "-m", f"land topic {index}", f"topic-{index}")
    for index, name in enumerate(SUPERSEDED):
        git(work, "checkout", "-b", name, old_main)
        _write_commit(world, f"sup-{index}.txt", f"sup {index}\n", f"sup {index}")
        git(work, "checkout", "main")
        git(work, "cherry-pick", name)
    git(work, "push", "origin", "main")
    for index in range(HOLDER_COUNT):
        git(work, "checkout", "-b", f"holder-{index}", "main")
        _write_commit(world, "shared.txt", f"holder {index}\n", f"holder {index}")
        git(work, "push", "-u", "origin", f"holder-{index}")
        git(work, "checkout", "main")
    for index, name in enumerate(NOT_MERGED_NEW):
        git(work, "checkout", "-b", name, "main")
        _write_commit(world, f"nm-new-{index}.txt", f"new {index}\n", f"nm new {index}")
        git(work, "checkout", "main")
    for index, name in enumerate(NOT_MERGED_SHARED):
        git(work, "checkout", "-b", name, "main")
        _write_commit(world, "shared.txt", f"not held {index}\n", f"nm shared {index}")
        git(work, "checkout", "main")
    git(work, "fetch", "origin", "--prune")
    return world
