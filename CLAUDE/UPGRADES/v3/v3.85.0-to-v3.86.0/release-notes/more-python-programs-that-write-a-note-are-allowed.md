# Callout: More Python programs that write a note are allowed

**Plan**: 00672

**Audience**: everyone

A Python program that only writes a note (issue #1107) is now also allowed where Python has options that narrow or quieten it, as in `python3 -I - <<'EOF'`, and where the line that opens the here-document goes on with a command that runs no file, as in `python3 - <<'EOF' && grep -n 'a' note.md | cut -c1-90`. A command there that could run the note, or that writes a file, keeps the program judged as before.
