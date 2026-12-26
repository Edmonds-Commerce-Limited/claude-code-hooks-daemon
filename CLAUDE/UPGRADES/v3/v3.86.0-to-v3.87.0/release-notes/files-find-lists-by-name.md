# Callout: Files `find -name` lists are judged by their names

**Plan**: 00672

**Audience**: everyone

`find . -name '*.py' | xargs wc -l` and `find . -name '*.py' -exec grep -n x {} +` were refused whenever a protected file lay under the searched folder. `secret_file_guard` now reads the name tests, also joined with `-o` and grouped with `\( … \)`, and allows the command when no protected file has one of those names. A link with such a name that leads to a protected file is still found.

**Still judged as a read of the whole folder:** a program that may open other files than the ones it is handed (a shell, `python3`, `xargs -I`), a list another stage may change, and a `find` test the guard does not know.

**Judged by everything it lists:** a group of several `find` commands, `(find a; find b) | xargs cat`. Nothing to do.
