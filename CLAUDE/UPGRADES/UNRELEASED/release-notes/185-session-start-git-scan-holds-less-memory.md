# Callout: the SessionStart git scan holds far less memory

**Plan**: 00648
**Audience**: operators

- **What was wrong.** The two SessionStart sweeps (`secret_file_hygiene_checker`, `gitignore_safety_checker`) listed every ignored file of the working copy with `git ls-files`, kept every path in four sets plus a union of them, and kept that scan alive until the next event. In a working copy with large ignored trees the daemon retained about 53 MB (peak about 84 MB) for it (issue 401).
- **What changed.** The sweeps judge only protected files, so their scan now asks git for the ignored files a protected glob can select, the way the protected-file index build already did. The union set of all paths is no longer stored. Verdicts are unchanged: the same protected files are found, with the same tracked and ignored state, and a failed listing is still "unknown", never "nothing ignored". An ignored symlink whose own name matches no protected glob but whose target does is still found: the narrowed scan, the SessionStart sweeps and the protected-file index build also stream the full ignored listing and keep only its symlinks (a link inside a virtualenv or `node_modules` is still dropped). That closes the gap the index build used to document. Measured on a large working copy (228k ignored files, event scan): retained 53 MB down to 1.6 MB, peak 84 MB down to 2.5 MB, wall time 2.3 s before and 2.2 s after (the symlink pass runs beside the other listings).
- **Action.** None.
