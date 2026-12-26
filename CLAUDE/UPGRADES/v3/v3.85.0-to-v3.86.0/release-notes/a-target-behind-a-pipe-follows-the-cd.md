# Callout: A target behind a pipe follows the `cd` before it

**Plan**: 00672

**Audience**: client projects

**`cd sub/dir && make | tee ../log.txt` is now placed from `sub/dir`.** The guard that keeps writes inside the project placed a target behind a pipe from the session's folder as well, and refused the command when that place was outside the project.

Where the `cd` may not have taken effect (`cd sub/dir; make | tee ../log.txt`), both places are judged as before.
