# Callout: A link-out deny for Grep names the link relative to the working directory

**Plan**: none (GitHub #983)
**Audience**: everyone

The secret file guard's deny for a Grep, Read or other path tool that goes through a link to a directory outside the project now names the link relative to the working directory (`outlink`), as the Bash deny already did. A deny reason quotes at most 80 characters, so an absolute path under a deep checkout was cut and no longer showed which link was meant (reported as issue #983). A link outside the working directory is still named by its absolute path.
