# Callout: A message with an apostrophe in single quotes is one text

**Plan**: 00672

**Audience**: client projects

**A title, body or commit message written as `'it'\''s ready'` is read as one text.** The parts between single quotes and the apostrophes that join them hold nothing the shell runs, so words and backticks in them no longer count as commands.

A part in double quotes, or outside quotes, that holds a substitution is judged as before.
