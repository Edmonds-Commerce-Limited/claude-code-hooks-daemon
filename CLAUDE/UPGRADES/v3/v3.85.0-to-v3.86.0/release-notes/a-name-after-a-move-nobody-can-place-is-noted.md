# Callout: A protected file name read after a computed directory change gets a note

**Plan**: 00672

**Audience**: client projects

**A bare word such as `app.<protected ending>`, given to a command after a directory change only the running shell can place, now gets a note that it was not judged.** The call still passes. The same note comes after `source` or `.` of a script that changes directory itself.

A directory change inside `function NAME { … }` is now followed like one inside `NAME() { … }`, so a protected file it leads to is refused.

There is no note for words given to `echo`, `git`, `gh` or a search command. To have the word judged, write its folder out in the command.
