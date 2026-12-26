# Callout: A list of tracked files is judged by the files git tracks

**Plan**: 00672

**Audience**: everyone

`git ls-files | xargs grep -n x`, `git ls-files '*.py' | xargs wc -l` and `git diff --name-only | xargs cat` were refused whenever a protected file lay in the working folder, tracked or not. `secret_file_guard` now judges them by the files git tracks, so a protected file that is ignored or untracked does not refuse them. A protected file that is tracked still does.

**Still judged as a read of the whole folder:** `git ls-files --others` (without a name pattern), a comparison that may name deleted files (`git diff --name-only HEAD`; add `--diff-filter=d`), another repository's list, a list made after a command that may add files (a script, a commit), and a reader that searches folders.

**After `git add` in the same command:** a list of tracked files, and `git grep`, are judged by every file git does not ignore, since those are tracked by then. A protected file that is ignored refuses neither. Nothing to do.
