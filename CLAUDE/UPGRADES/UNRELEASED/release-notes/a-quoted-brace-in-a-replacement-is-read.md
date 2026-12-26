# Callout: A script with a quoted brace in a replacement is judged in full

**Plan**: 00672

**Audience**: everyone

A script with a line such as `r="${a/$'f() {'/x}"` was allowed with the note that it could not be parsed, so `secret_file_guard` checked only literal names in it. The quoted text is now read as bash reads it, and the script is judged in full. Nothing to do.
