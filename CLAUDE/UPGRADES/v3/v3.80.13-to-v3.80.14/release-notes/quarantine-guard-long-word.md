# Callout: A long argument no longer makes the quarantine guard deny a command (GitHub #1023)

**Plan**: none (GitHub #1023)
**Audience**: everyone

`quarantine_artefact_read_guard` denied any command with an argument holding more than 255 bytes without a slash, such as a long `--reasons` text, because checking it as a path failed. A path component past the file system's name limit names no file, so such a word is now judged as missing and the command goes ahead.
