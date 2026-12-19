## 02:46 · decision · — — Unmounted hybrid checkout: behaviour and decisions

Task 2.3 on-branch half: what an unmounted hybrid checkout does, and the calls made.

Probe: a clone whose config says `storage: hybrid`, with plan 00209 already on `origin/plans`, and `plans mount` never run.

Before the change:

- `mkplan.bash NAME`: worked (it mounts on demand before taking a number) and numbered past the other seat's plan.
- `mkplan.bash --journal 209 ...`: died with "no plan folder found", naming no command, because the scan ran before any mount.
- `mkplan.bash` with a hybrid config and no daemon CLI at all: silently created the plan in the tree and took a counter number. Wrong store, and the number is then unusable on `plans`.
- `plans commit`, `plans push`, `plans index-check`: a git error about a missing directory. `plans index-add`: a FileNotFoundError traceback.
- `find-plan`, plan numbering, `plans query highest`, `plans state`, plan QA, the stop guard: already fine (they read `origin/plans` or the tree and touch no worktree).
- SessionStart: silent, so a seat would not learn that other seats' plans were invisible.

Decisions:

1. `mkplan.bash --journal` mounts on demand, only when no plan matched and the meta worktree directory is absent. Same behaviour as creating a plan; DESIGN.md already has mkplan call `plans mount`.
2. A hybrid config with no CLI now refuses, naming where it looked. The old "no CLI means tree" rule exists for tree projects and stays for them. The text check of the config still runs first, so a tree project never starts the CLI.
3. The verbs that need the worktree (`commit`, `push`, `index-add`, `index-check`) refuse with one line naming `hooks-daemon plans mount`. They do not mount themselves: a verb that creates a branch and a worktree as a side effect of a commit would hide a misconfigured checkout.
4. SessionStart gets an advisory naming `plans mount`, not a mount. The design lets SessionStart mount, but a session start would then run `git worktree add` and a possible fetch unasked; an advisory is the safer choice and costs one command.
