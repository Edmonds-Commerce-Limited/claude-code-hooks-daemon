# Callout: An assignment in front of a line filter changes nothing

**Plan**: 00672

**Audience**: everyone

`secret_file_guard` judges a text that goes through a line filter into a shell (GitHub #1107). With an assignment in front of the filter, as in `LC_ALL=C sort`, the text was let pass with a note that it was not judged. It is now judged like the same command without the assignment, so a text that names a protected file is refused there too. Nothing to do.
