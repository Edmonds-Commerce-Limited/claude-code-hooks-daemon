# Callout: backups of replaced skills stay out of git

**Plan**: 00672

**Audience**: client projects

**The folder `.claude/hooks-daemon-backups/` carries an ignore file of its own (issue #891).** In a project whose ignore file does not name that folder, `git add -A` after an upgrade committed the backup of a changed skill. Backups that are committed already stay tracked: remove them with `git rm --cached -r .claude/hooks-daemon-backups`.
