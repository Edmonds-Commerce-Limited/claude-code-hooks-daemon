# DESIGN: `hooks-daemon project-census` (Plan 00646, Task 4.1)

Status: awaiting coordinator sign-off. Applies the Q2, Q3 and Q4 rulings in
[PLAN.md](PLAN.md#owner-questions). Paths below are relative to
`src/claude_code_hooks_daemon/` unless they start with `CLAUDE/` or `tests/`.

## 1. Where the project list comes from (Q2)

**Config.** A new top-level block `project_census`, modelled on
`ReferenceReposConfig` (`config/models.py:3534-3603`: `roots: list[str]` with a
`field_validator` normalising each entry) and registered on the root `Config`
model (`config/models.py:3641`):

```yaml
project_census:
  roots: []            # absolute directories, or ~/-prefixed; empty = none declared
  teams: {}            # team name -> list of entries from `roots`
  max_depth: 3         # directory levels searched below a root
  per_project_budget_seconds: 10
```

- `roots` stays `list[str]` for consistency with `reference_repos.roots`, but
  the validator differs: an entry must be absolute or `~/`-prefixed (these are
  machine directories, not repository-relative ones), and `/` is rejected, as
  `.` is rejected there (`config/models.py:3596-3601`).
- `teams` maps a team name to the roots that team owns. Every listed root must
  appear in `roots`; a root in two teams is a validation error. A project takes
  the team of the root it was found under.
- Default is empty. With no roots the command prints `no census roots declared` and the exact `project_census.roots` snippet to add, and exits 0.

**Recognising an install.** A directory under a root is a project when it has
a `.git` directory (a main checkout, not a linked worktree:
`utils/git_repo.py:578` `is_linked_worktree` tells the two apart without a
subprocess) and either:

- a client install: `.claude/hooks-daemon/` exists, the layout
  `is_client_daemon_dir` keys on (`daemon/install_layout.py:34-41`); or
- a self-install: `is_self_install_mode` (`daemon/install_layout.py:25-31`,
  the `src/claude_code_hooks_daemon` marker) plus `.claude/hooks-daemon.yaml`.

The walk uses `os.scandir` without following symlinks, stops at `max_depth`,
does not descend into a found project, and is bounded by a `WalkBudget`
(`core/scratch_walk.py:83-110`). Linked worktrees are reported under their
main checkout, never as projects.

## 2. Team scoping (Q3)

The scope is decided once, before any project is read:

| Session                        | Detected by                                                                                            | Scope                                                                                                                                                  |
| ------------------------------ | ------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Human terminal                 | no `TEAMCHAT_RUNTIME` and `running_under_claude_code()` false (`utils/container_detection.py:115-127`) | every project                                                                                                                                          |
| Resolved seat                  | `probe_seat_context` state `RESOLVED` (`utils/teamchat_seat.py:714-732`)                               | projects whose team is in `SeatContext.teams_held()` (`utils/teamchat_seat.py:269-270`), compared with `normalise_name` (`utils/teamchat_seat.py:329`) |
| Runtime set, seat not resolved | `TEAMCHAT_RUNTIME` present but state `ABSENT` or `UNRESOLVED`                                          | nothing                                                                                                                                                |
| Agent with no team             | `running_under_claude_code()` true, no runtime                                                         | the project it runs from only (open question O1)                                                                                                       |

The probe is called as `team-seat` calls it: once, uncached, from the session's
own environment (`daemon/team_seat_cli.py:102`, `:127`). The cached
`SeatContextResolver` is not used: its D3 rule reads an unconfirmed team as
`ABSENT` (`utils/teamchat_seat.py:23-28`), which would wrongly open the
human-terminal scope to a seat whose probe failed.

**Fail closed.** A project whose root has no team in `teams` has no team. In
any seat scope it is excluded, and the output ends with `withheld: N projects outside this seat's teams or with no declared team`, with no name, path or
count per team. The seat's own team names are the only team names printed.

## 3. What is read per project

All git runs through `run_git` (`utils/git_repo.py:339-388`), which sets
`GIT_OPTIONAL_LOCKS=0` on every call by construction (`utils/git_repo.py:304-309`)
and strips relocating `GIT_*` variables (`utils/git_repo.py:86-88`, `:300-303`).
The census passes an `IsolatedGitEnv` (`utils/git_repo.py:91`) so nothing
inherited from the caller's own repository leaks in. Each project is read with
its own main checkout as cwd.

- **Worktrees**: `classify_worktrees(project)` (`core/worktree_side.py:559-569`):
  `git worktree list --porcelain` and `git rev-parse --git-common-dir`, then
  file reads of admin `gitdir` and origin-marker files. It writes nothing; the
  lock-placing code (`prune_sparing_other_side`, `core/worktree_side.py:361`)
  is never called. A `PermissionError` from `_path_is_missing`
  (`core/worktree_side.py:183-193`) reports the record `unreadable`, never gone.
- **Branch pools**: `build_inventory` (`core/branch_inventory.py:1131`) is
  read-only git (`for-each-ref`, `merge-base`, `config --get-regexp`), but it
  WRITES its cache to `<repo>/untracked/branch-inventory/cache.json`
  (`core/branch_inventory.py:90`, `:1191-1196`). Task 4.2 adds a
  `cache_path: Path | None` parameter; `None` loads an empty cache and skips
  `_save_cache`. The project's own `branches` block is read with
  `load_config_safe` (`daemon/validation.py:134-150`, a plain read). Counts come
  from `pool_count` (`core/branch_sweep.py:212`). `remote_refs` stays `None`, so
  no `ls-remote` (`core/branch_inventory.py:1147-1150`); only already-fetched
  remote-tracking refs are read.
- **Never run**: `fetch`, `ls-remote`, `worktree prune|lock|unlock|repair`,
  `remote set-head`, `gc`, and `git status`. `git status` refreshes and rewrites
  the index under `index.lock` (`utils/git_repo.py:53-58`); with optional locks
  declined it skips that write, but the census needs no dirty bit, so it does
  not run it at all. Dirty/unpushed verdicts stay with Phase 2 on the owning side.
- **Side verdicts (Q4)**: `live`, `foreign-side`, `truly-gone`, `unverifiable`
  (`core/worktree_side.py:57-63`) are printed as-is. A `foreign-side` record
  carries its `foreign_root` (`core/worktree_side.py:73-80`) as the side that
  owns it, with "judge and remove from that side"; the census proposes no
  removal for any record.

## 4. Output and budget

Text to stdout by default; `--json` for the same document; `--output FILE`
only when FILE resolves inside the running project's untracked directory
(`daemon/install_layout.py:44-57`), otherwise exit 2. Nothing is written to a
tracked path or into any scanned project.

```text
scope: seat (teams: <seat teams>)  roots: 2  projects: 5  withheld: 3
<project path>  worktrees 4 (live 2, foreign-side 1 [owner side <root>], unverifiable 1)
  branches open 3, merged 2, parked 0
  <worktree path>  foreign-side  owner side <root>  judge from that side
<project path>  SKIPPED: budget spent after worktrees (branches not read)
```

**Budget.** Each project runs inside `git_deadline(now + per_project_budget_seconds)`
(`utils/git_repo.py:319-336`), which bounds every `run_git` call, including
those inside `build_inventory`. A call past the deadline returns `GIT_TIMED_OUT`
and the step reports `SKIPPED: budget spent after <last completed step>`. One
slow project never stalls the next. Exit codes: 0 complete, 3 when any project
was skipped or unreadable.

## 5. Test plan for Task 4.2

All fixtures synthetic, built in `tmp_path`; no real project names.

1. **No write**: two fixture projects (client layout and self-install layout),
   each with a linked worktree, made read-only (`chmod -R a-w`). The census
   succeeds, and a recursive mtime+size snapshot is identical before and after.
   A second assertion makes `build_inventory(cache_path=None)` produce no cache
   file in a writable fixture.
2. **Foreign side**: a fixture whose worktree links are rewritten to a foreign
   root (the Task 1.1 fixture shape) reports `foreign-side` with that root as
   owner, never `truly-gone`.
3. **Seat scoping**: roots in teams `alpha` and `beta`; a stub runner returns a
   `whoami` resolving only `alpha`. Output names only `alpha` projects and
   contains no `beta` path or team name.
4. **Unknown team withheld**: a root in no team; the seat output omits its
   projects and reports `withheld: N`; the human-terminal scope lists them.
5. **Fail closed**: runtime set with whoami failing (UNRESOLVED) and with exit
   69 (ABSENT) both print no project.
6. **Budget**: a runner that stalls one project marks it `SKIPPED` and still
   reports the next.
7. **Config**: empty roots prints the declare-roots hint; relative, `/` and
   cross-team-duplicate roots are rejected.

## Open questions for sign-off

- **O1**: an agent session with no team. The design shows only its own project;
  the ruling covers seats and the human terminal, not this case.
- **O2**: team names and root paths live in `.claude/hooks-daemon.yaml`, which
  is tracked. If a team name is itself private, the block needs a gitignored
  per-machine home; the daemon has none today.
