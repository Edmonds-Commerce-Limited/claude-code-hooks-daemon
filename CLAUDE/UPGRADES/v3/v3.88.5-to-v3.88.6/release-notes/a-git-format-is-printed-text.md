# Callout: the format of a git listing is printed text

**Plan**: 00672

**Audience**: everyone who protects files with `secret_file_guard`

`git log --format='* %s'` is no longer refused because of the star: git prints the format and opens
no file by it. The same holds for `git show`, `git branch`, `git tag` and `git for-each-ref`. A
format that is handed on, for example to a shell, is judged as before. Nothing to do.
