# Callout: The installer stops when a download does not succeed

**Plan**: 00672

**Audience**: everyone

**`/hooks-daemon install` stops with its own error text when one of its downloads does not succeed.** Nothing is run and nothing in the project is changed in that case. The download commands in the installation and troubleshooting guides behave in the same way.
