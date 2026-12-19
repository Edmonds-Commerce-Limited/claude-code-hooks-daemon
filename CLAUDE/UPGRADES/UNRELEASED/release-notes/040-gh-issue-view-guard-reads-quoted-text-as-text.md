# Callout: the gh issue view guard reads quoted text as text, and no longer suggests --comments with --json

**Plan**: none (GitHub #967)
**Audience**: operators

`gh_issue_comments` (R-GH-ISSUE-VIEW-NO-COMMENTS) denied a command that only mentioned `gh issue view` inside a quoted argument, and its label and guidance still suggested `--comments`, which gh refuses together with `--json`.

- **A quoted mention is allowed.** `gh issue list --search 'gh issue view comments json'` runs no view, so it is no longer denied. The same holds for `gh pr list --search 'gh pr view ...'` under `gh_pr_comments`, which shares the reader.
- **Real views still deny.** `gh issue view N` without `comments` in `--json` is denied after `&&`, `;` and `|`, inside `$( )`, in a `bash -c` body or an `eval` operand, and behind wrappers such as `timeout 20` or a path prefix.
- **The label and guidance say what the fix says.** The blocked label and the generated CLAUDE.md section now tell the reader to use `--json` with body and comments, and no longer offer `--comments` as an allowed form. `gh_pr_comments` is changed the same way.
