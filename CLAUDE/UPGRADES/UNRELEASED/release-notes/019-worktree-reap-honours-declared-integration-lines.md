# Fix: worktree-reap honours a declared integration line when it deletes the branch

**Audience**: operators

`hooks-daemon worktree-reap --reap` removed a worktree whose branch was merged into a pushed, declared integration line (`branches.integration_lines`, owner ruling Q33), but then kept the branch with "no holder proves it". The branch delete was not given the remote, so it could not read the line's live head and name it as the holder, which `delete-branch` does. The reap now offers the remote to the same delete engine, so a branch merged into a pushed, declared line goes with its worktree. A line that is not declared, one the remote has moved past this clone's copy, one that is not pushed, and a dirty worktree all still keep their branch and worktree.
