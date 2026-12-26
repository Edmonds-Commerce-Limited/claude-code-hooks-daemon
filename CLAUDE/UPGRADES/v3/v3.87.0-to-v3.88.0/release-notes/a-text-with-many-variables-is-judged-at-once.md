# Callout: A printed text with many variables no longer keeps the daemon busy

**Plan**: 00672

**Audience**: everyone

Two patterns took longer by a factor with each further word, so one command could keep the daemon busy for seconds or longer: an `echo` that prints a kept text with a star beside eight or more variables, and a `case` command with twenty or more words joined by `|` (#1198). Both are now read in a time that grows with their length only. Nothing to do.
