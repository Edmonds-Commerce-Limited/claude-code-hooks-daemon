# Callout: an echoed star beside an input redirection stays text

**Plan**: 00672

**Audience**: everyone who reads a file or a command's output with `<` and then prints a line
with a star in quotes, as in `read -r a < in.txt; echo "all * done"`

The secret file guard took every `<` for a redirection that may write the echoed text into a
script, so the star was judged as a file pattern and the command was refused where a protected
file, or a link to one, lies in the working folder (GitHub #1125). A file or a process
substitution that is only read no longer counts. Text echoed into a file, or into a program
that may run it, is judged as before.
