# Callout: a repository that commits straight to its default branch is told before a push is refused

**Plan**: 00672

**Audience**: client projects

**A new session now says when the next direct push to the default branch will be refused (issue #993).** The daemon lets work reach the default branch only by merge commit. A repository that never used pull requests learned of it from the refused push. `forge_settings_advisor` now reads the last 20 first-parent commits of the default branch. When at least five of them, and more than the merges, were committed directly, it names the rule and the setting for such a repository, `branches.mode: single-branch`. Choosing that setting is the owner's decision.

It says nothing in single-branch mode, when `ancestry_preserving_merge` is disabled, and when its `allow_direct_commits` option is on.
