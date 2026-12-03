# Callout: stale background-command records no longer pin scratch for ever

**Plan**: 00646
**Audience**: client projects

- **What changed.** A tracked background command used to keep every scratch entry it named LIVE for ever, because the tracker recorded no pid and no time. A record now holds only while it may still be running: while its pid is alive (a reused pid with another start time does not count), or, when no pid is known, for `scratch.background_record_max_age_hours` (new, default 24). An unreadable `/proc` entry still counts as running. Records written before this release are dated by the next dated record after them, or by the records file's last change.
- **Whole path components.** A command naming `untracked/scratch/rv-p625b` no longer holds `rv-p625`. A command writing `<session dir>/out.txt` holds only that child, not every child of the session directory. Only a command naming the session directory itself holds all of its children.
- **Caps count once.** The scratch inventory counted a session directory twice, once whole and once as its children, which doubled the bytes and directories the caps saw. It is now counted once, including in an inventory file written before the upgrade. The cap guard's advisory no longer names the session directory as something to end, and it says how to find what holds a LIVE entry.
- **Maximum lifetime applies.** The sweep now reads each entry's birth time from the filesystem (`statx`), so `scratch.max_lifetime_hours` makes an entry due however fresh its mtimes. Where the filesystem has no birth time, the report still says the backstop was not evaluated.
- **No-loss guarantee unchanged.** Removal is still archive-first and restorable with `scratch-sweep restore`. An entry with a process working in it, a file held open, or a live recorded process stays.
- **Expect** the next `scratch-sweep` run to list many more entries as due. Nothing is removed until `scratch-sweep --apply`, or the standing `housekeeping --run scratch-sweep-apply` step, runs.
