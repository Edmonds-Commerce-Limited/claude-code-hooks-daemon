# Callout: delete-branch --remote-only says "authentication failed" for a missing credential

**Audience**: operators

When `delete-branch --remote-only` proves a branch and the delete push then fails because git has no credential for the remote (an https origin with no credential helper, or an ssh key the remote does not accept), the skip line now says `authentication failed` and names the fix: a credential helper (for example `git config --local credential.helper '!gh auth git-credential'`) or an ssh remote. Before, it read `git refused the remote delete` followed by git's raw prompt text.

The paragraph about the voted route (`branch-reject request`) now prints only when the proof refused a name. A name that passed the proof and whose push failed, for any reason, no longer gets it. The proof rules are unchanged.
