# Callout: Only remotes that are configured are asked for their branches

**Plan**: 00672
**Audience**: everyone

Refs under `refs/remotes/<name>/` with no remote of that name are left over from
earlier fetches. A worktree removal, prune or rescue no longer tries to contact a remote for
them. They still never count as holding work (#803).

One verdict changes: the refs of a remote whose own name holds a slash, such as `team/a`, are
now read as that remote's. Work it really holds counts as held; it was refused before.
