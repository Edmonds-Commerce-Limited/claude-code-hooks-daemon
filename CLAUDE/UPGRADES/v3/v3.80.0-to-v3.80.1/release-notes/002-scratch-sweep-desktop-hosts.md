# Callout: the scratch sweep frees space on desktop hosts again

**Plan**: 00627
**Audience**: everyone

On a desktop host the scratch sweep removed nothing: one of your own processes whose working directory cannot be read (a desktop agent that makes itself non-dumpable) marked every entry STUCK, and `scratch-sweep-apply` refused the whole run. Such a process, when every uid it runs with is yours and it holds no capability, is now named in the sweep's notes, and an entry only it could be working in is removed once its inactivity TTL expires; an entry due only because its maximum lifetime ran out is held while such a process exists, so an entry still being written to is never removed. An unreadable process that may hold more than your privileges (under sudo, a setuid program or a file-capability tool) still leaves liveness unknown, because its children can run as root only, where nothing else shows the entry live. A readable process still holds its entry. The bytes cap now counts real disk use, so sparse files no longer hold it at block over an almost empty disk; the filing hint still judges the apparent size, which is what git would store (GitHub #617, #732).
