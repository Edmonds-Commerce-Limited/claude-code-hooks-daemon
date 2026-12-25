# Callout: a file pattern in a Python, Ruby or Node program is matched against the protected files

**Plan**: 00672
**Audience**: everyone

**`python3 -c "import glob; print(glob.glob('dem*'))"` is now refused when the pattern reaches a protected file, as `cat dem*` is** (issue #1160). The secret guard compared such a pattern only with the spelling of the protected patterns, and in escaped double quotes not even that. The note of v3.82.0 said the strings of a program that expands patterns stay judged; for these patterns that is true from this version on.

It reads the quoted pattern given to `glob`, `iglob`, `rglob`, `globSync` and `Dir[…]`, in Python, Ruby, Node, Perl and PHP, on the command line and in a heredoc, with the folder of a `Path('…')` before it.

Where the command names an interpreter, everything in it counts except known text: what `grep`, `rg`, `git` and `gh` are given, what `echo` or `printf` only prints, and a heredoc that is only written or recorded. Text that is piped to another program, kept in a variable, or written to a file the same command then uses still counts.

**Still allowed:** a pattern of stars alone, such as `glob('*')` or `rglob('*')`. It lists a folder as `os.listdir` and `find` do and names no file. **Not seen:** a pattern the program puts together itself, a program that `echo` writes to a file which the same command then names only by a pattern, a variable or its folder (`python3 *.py`), and a program in git's `-c core.pager`.

**Refused though it opens nothing:** such a pattern in an argument that is only text to the program, as in `python3 x.py --note "glob('dem*')"`, or in a variable that is printed beside a Python command.
