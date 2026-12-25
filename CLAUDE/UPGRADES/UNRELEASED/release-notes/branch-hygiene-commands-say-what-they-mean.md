# Callout: Branch hygiene commands say what they mean

**Plan**: 00672
**Audience**: projects that use the branch and worktree commands

**A declared integration line is a base by its plain name, also when only the remote has it** (issue #1083). `worktree-reap --base-branch <line>` and `delete-branch --protected-ref <line>` refused it unless it was written as `origin/<line>`. Both forms work, and `worktree-reap --reap --whole` takes the second one too. A line that is not declared is still refused.

**The dry run of `branch-sweep --clean` says "would delete the branch …"** (issue #1093). An agent's worktree has the name of the branch it was made on, so "would delete agent-demo" could be read as the worktree. When a worktree of that name is on another branch, the line says so and that it is not touched. A script that looks for the old words needs the new ones.

**`delete-branch` waits for a locked git config** (issue #1110). Two runs at the same time could leave the settings of a deleted branch behind, for the next branch of that name to inherit. The removal of the settings is tried again for a second and a half. If the lock stays, the message gives the command that removes them.
