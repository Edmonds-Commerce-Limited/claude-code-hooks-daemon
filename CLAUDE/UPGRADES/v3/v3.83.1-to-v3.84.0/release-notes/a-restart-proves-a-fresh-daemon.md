# Callout: a restart succeeds only with a fresh daemon

**Plan**: 00672
**Audience**: operators

**`restart` fails when the daemon that answers was already running before it (issue #954).** The start step reuses any live daemon and reports success, so a restart could end with old code still running. A daemon that a hook started after the old one stopped is a fresh one and still counts. A new daemon that exits right after its start now fails the restart too.
