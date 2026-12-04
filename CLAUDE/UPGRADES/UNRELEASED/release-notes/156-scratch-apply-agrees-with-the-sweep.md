# Callout: `scratch-sweep --apply` judges a session's siblings as the report does

**Plan**: 00646
**Audience**: operators

- **What was wrong.** When a live process named one child of a session directory, the sweep report held only that child, but `--apply` also held every sibling (it treated a path under the session as naming the whole session), so the report offered entries that apply then refused. Separately, the rule that a `..` in a command line pins every sibling matched any `..` anywhere in the text, and `--apply` re-read the process table for every entry.
- **What changed.** The report and `--apply` now use one shared judgement of what holds every child of a session directory: a process working directory at the session, or a command or live process naming the session itself. Work inside one child holds that child only, in both. A `..` pins the siblings only when it is a path component that may resolve through the session path (after it in the same path, or in a relative path); an unrelated absolute path such as `/usr/lib/../share` no longer does. `--apply` reads the process table once and reuses it for entries checked in the same moment; a reading is read again once it is a second old, so the re-check before each pack still sees a recent process.
- **Cost.** A relative `..` path in a command that names a session child still pins that session's siblings, because it resolves against a directory the command does not give.
