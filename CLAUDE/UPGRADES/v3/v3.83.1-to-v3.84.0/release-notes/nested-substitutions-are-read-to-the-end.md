# Callout: nested substitutions are read to the end

**Plan**: 00672
**Audience**: client projects

**A command with substitutions nested three or more deep in double quotes is read whole, so what stands behind them is judged (issue #1172).** Before, JSON in the innermost one ended the reading, and a `cat *` on the next line that opens a protected file passed with a warning. Nesting of ten levels and more can still be too deep to read; the guard then says so.

An Edit whose text starts behind an odd apostrophe is no longer refused because several of its lines, read as one quoted word, contain a protected word such as the name of a function.
