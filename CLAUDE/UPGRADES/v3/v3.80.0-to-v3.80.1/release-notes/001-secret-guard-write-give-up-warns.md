# Callout: secret_file_guard warns instead of denying a write it could not finish judging

**Plan**: 00474
**Audience**: everyone

A `Write` or `Edit` the guard could not finish judging is allowed again: the scan deadline passed, a size limit was reached, text could not be read or parsed, the scan failed internally, or a word could not be placed (after a computed change of directory, behind a link that could not be followed, at an uncertain recursive-read root, or inside spans nested too deep). It is allowed with a "could NOT fully judge" warning that names what went unjudged. It was denied before: a script as `R-SECRET-SCRIPT-AUTHOR`, any other file as `R-SECRET-READ`. For a script, the warning adds that its content is not judged again when it runs, so read it before running it. The guard exists to stop accidental misuse, and a deny that depended on host load blocked ordinary scripts. A write in which the guard finds a protected path is still denied. Writes the guard does judge in full, and Bash commands, are unchanged (GitHub #516).
