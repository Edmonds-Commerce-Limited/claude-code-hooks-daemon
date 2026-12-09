# Callout: single-branch repositories can say so in config

**Plan**: 00654
**Audience**: client projects

A new setting, `branches.mode: single-branch`, states that a repository works on its default branch only (no pull requests, push after every commit). In that mode a coordinator team seat's push of the default branch to `branches.remote` needs no human-approval cite, and the merge that lands a daemon-made sub-agent worktree branch needs none either. Deletes, world-writable chmod and every other push are still gated, and force push, history rewrite and the secret guards are unchanged. The default, `feature-branch`, behaves exactly as before. The mode cannot be combined with `worktree.merge_to_main_requires_human_approval: true`.
