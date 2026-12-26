# Callout: A search narrowed to one kind of file is judged by the files it reads

**Plan**: 00672

**Audience**: everyone

`grep -rn x --include='*.py' .` and `rg x -g '*.py'` were refused whenever a protected file lay under the searched folder, whatever its name. `secret_file_guard` now judges them by the files the filter lets through: with no protected file among them the search is allowed. In the other direction, `rg` reads a file its glob names even when that file is hidden or ignored, and the guard now counts it.

**Still judged as a search of every file:** an `--include` beside an `--exclude`, a glob with a bracket, a brace, a variable or a `/`, and an option the guard does not know. Nothing to do.
