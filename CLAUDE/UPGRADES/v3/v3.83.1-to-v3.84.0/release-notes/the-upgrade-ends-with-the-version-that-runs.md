# Callout: The upgrade ends with the version that runs

**Plan**: 00672

**Audience**: client projects

**The last line of `upgrade.sh` now names the version the running daemon serves (issue #870).** The upgrade restarts the daemon, but when the old one kept running nothing at the end said so. The line now says that the new version is live, or that it is installed but not live, with the restart command. The exit status is unchanged.
