# A held stack bottom is handed over unless an open pull request names it

One rule now decides whether the bottom of a stack can be removed: its tip is held by
its child's remote branch, and no open pull request names it as head or base. Hand-over
removal, `worktree-reap` and `branch-sweep` all ask that one rule, so they agree.

- Branch hygiene removes a stack bottom held by its child's remote branch. Before, it
  kept the bottom whenever the only holder was another work branch.
- `worktree-reap` clears a worktree whose branch is held by a remote branch (a
  `remote-held` or held-by-remote-branch proof) only while no open pull request names
  that branch.
- `branch-sweep` lists such a bottom under "Handed over" instead of live work, and the
  rest of the stack is shown without it.
- When the open pull requests cannot be read (gh missing, network, authentication,
  timeout), the branch is kept and the report or log gives the reason.

A branch at the very same tip as another remote branch is a twin, not a child, and is
still kept.
