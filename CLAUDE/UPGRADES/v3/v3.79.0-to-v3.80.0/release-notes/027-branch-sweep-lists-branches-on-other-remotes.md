# Callout: `branch-sweep` lists branches held on other remotes

**Plan**: 00665
**Audience**: everyone

Branches kept on a remote other than `branches.remote` (a second remote such as `upstream`, or a fork) were invisible to the pools and to hygiene. `hooks-daemon branch-sweep` now ends its report with an "On other remotes" section naming each `<remote>/<branch>`, its age and whether it is merged into the default branch; `--format json`/`--json` carries the same under `other_remotes`.

The section is report only: those branches are in no pool, are never deleted and are never fetched (it reads the remote-tracking refs already in the clone). A merge state that cannot be judged says so, and a failed listing is reported as a warning rather than hidden.
