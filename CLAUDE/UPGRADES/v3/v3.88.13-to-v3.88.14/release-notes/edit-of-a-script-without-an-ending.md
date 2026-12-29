# Callout: An edit of a script without a file ending is judged like a write of it

**Plan**: 00672

**Audience**: everyone whose agents edit shell scripts

A shell script that is known only by its first line is now judged as a script when it is edited, too. An edit that puts a read of a protected file into it was allowed before and is refused now, as a write of the same script is. Such an edit can also get the note that a script was not judged in full.
