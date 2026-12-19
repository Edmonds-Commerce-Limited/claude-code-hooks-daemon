## 18:34 · finding · — — Sub-agent writes bind to the dispatcher cwd; M1 committed

Phase 2 dispatch: M1 and M2 each went to a developer sub-agent, in its own worktree off release/3.80.0. Both were denied by the sub-agent cross-worktree write guard. The guard binds a sub-agent to the dispatching session's current directory, not to the worktree named in its brief. This is the binding half of gap F1.

Workaround used: the coordinating session moves into the unit's worktree before resuming that unit's agent. That makes the units serial; running them in parallel would need the binding to follow the brief.

The M2 agent had already edited source through Bash python heredocs, which the content guards never saw, before the guard stopped it. The edits were reviewed in the main thread before the agent resumed, and it was told to use Write/Edit only. A Bash-authored write slipping past a Write-keyed guard is a recorded limitation of those guards.

M1 landed as 66ba4e6a0 on fix/m1-merged-remote-delete-tests: 5 tests, 72 passing in the neighbouring files, no source change, no defect found.
