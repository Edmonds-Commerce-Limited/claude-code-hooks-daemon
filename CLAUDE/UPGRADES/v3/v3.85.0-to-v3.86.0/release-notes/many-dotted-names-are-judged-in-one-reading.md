# Callout: A command with many dotted names is judged faster

**Plan**: 00672

**Audience**: everyone

The secret file guard read the whole command again for each dotted name in it that has the shape of a protected file. It now reads the command once for all of them, so a line of several hundred such commands is judged in a fraction of a second instead of several. What is refused does not change. Nothing to do.
