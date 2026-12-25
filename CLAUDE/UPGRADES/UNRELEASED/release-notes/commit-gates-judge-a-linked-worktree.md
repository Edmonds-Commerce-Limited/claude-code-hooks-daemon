# Callout: Two commit gates now judge a commit in a linked worktree

**Plan**: 00672

**Audience**: client projects

**`staged_lint_gate` and `remote_docs_commit_gate` now judge a commit made in a linked worktree of the project, by that worktree's own index (issue #1088).** Before, both let such a commit through without a word, so most commits of agents in worktrees were never checked. It makes no difference whether the session stands in the worktree or the command gets there with `cd` or `git -C`.

**What you may notice:** a commit in a worktree can now report a file with a syntax error. `staged_lint_gate` only warns unless its `mode` is `block`. `remote_docs_commit_gate` refuses a document without its source, as it does in the main checkout.

A commit into another repository is still left alone, because this project's rules are not its rules. A commit that names another git location (`--git-dir`, `GIT_INDEX_FILE` and the like) is judged from where it runs, with a note that it may record something else.
