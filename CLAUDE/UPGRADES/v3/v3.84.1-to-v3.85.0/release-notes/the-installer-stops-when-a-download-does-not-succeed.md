# Callout: The installer stops when a download does not succeed

**Plan**: 00672

**Audience**: everyone

**`/hooks-daemon install` stops with its own error text when one of its downloads does not succeed.** The installer is not run in that case, and an existing installation is left as it was. The download commands in the installation and troubleshooting guides behave in the same way.
