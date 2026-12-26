# Callout: What a here-document program prints is judged when a shell runs it

**Plan**: 00672

**Audience**: everyone

Where a command keeps what a Python here-document prints in a variable and gives it to a second shell, `secret_file_guard` now judges the printed text, as it does for `python3 -c`. Nothing to do.
