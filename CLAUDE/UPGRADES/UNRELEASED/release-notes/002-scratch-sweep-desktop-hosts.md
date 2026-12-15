# Callout: the scratch sweep frees space on desktop hosts again

**Plan**: 00627
**Audience**: everyone

On a desktop host the scratch sweep removed nothing: one of your own processes whose working directory cannot be read (a non-dumpable one such as `systemd --user`) marked every entry STUCK, and `scratch-sweep-apply` refused the whole run. Such a process is now named in the sweep's notes, and an entry only it could be working in is protected by its expiry age and idle window. A readable process still holds its entry. The bytes cap now counts real disk use, so sparse files no longer hold it at block over an almost empty disk (GitHub #617, #732).
