# Callout: the branches.home_commit deprecation notice appears only when your config sets it

**Plan**: none (GitHub #782)
**Audience**: client projects

The notice "branches.home_commit is deprecated and has no effect … Remove it from .claude/hooks-daemon.yaml." was printed during upgrades, deploys and restarts for projects whose config never set that key. The cause was the defaults the daemon merges under a project's config: they carried the key, so every merged config looked as if it had set it. The defaults no longer carry it, so the notice appears only for a config that really does set `branches.home_commit`.
