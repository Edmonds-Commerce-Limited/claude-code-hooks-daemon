# Callout: A hook that starts during an upgrade never reads half a script

**Plan**: 00672

**Audience**: client projects

**An upgrade, a repair and a rollback now swap each hook script for a complete new file (issue #1049).** Before, they emptied the script and wrote it again. A tool call in that moment ran a broken hook: it failed with a line such as `syntax error near unexpected token 'then'`, and the next call was fine.

The same holds for `.claude/init.sh` and `.claude/provision.sh`. A script keeps its mode, and a script that is a link stays a link.

The upgrade **to** this release already works this way, because the new release's own scripts do the deployment. A script that is a link is still written in place.
