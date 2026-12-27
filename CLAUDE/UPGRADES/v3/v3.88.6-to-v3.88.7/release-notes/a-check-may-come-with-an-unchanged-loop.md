# Callout: an edit may carry an unchanged line along while it adds a check

**Plan**: 00672

**Audience**: everyone whose agents edit shell scripts

This narrows a false match. An `Edit` of a shell script that repeats a line already in the file, and
adds a line that only tests, prints or returns, is no longer refused for the repeated line. A line
that sets, reads or runs anything is judged as before. The strict tests are in
`test_secret_file_guard_moved_lines_1203.py`. Nothing to do.
