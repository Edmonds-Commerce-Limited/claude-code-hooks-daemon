# Callout: a name that lives in a submodule is answered as one

**Plan**: 00665
**Audience**: projects with git submodules

**`delete-branch` and `branch-reject request` say when the branch is a submodule's** (issue #644). They read only the project itself, and answered "does not resolve to a local branch" for a branch that exists in a submodule. The answer now names the submodule and says that no daemon route covers its branches yet.

`worktree-reap --only <name>` does the same for a linked worktree of a submodule. It also gives the command that removes it once its work has landed, with `--project-root` set to the submodule.

Only submodules listed in `.gitmodules` and checked out are asked. A nested clone that is not a submodule is not found this way.
