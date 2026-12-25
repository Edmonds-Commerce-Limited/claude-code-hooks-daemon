# Callout: a folder handed to a script is not a read

**Plan**: 00672

**Audience**: client projects

**A script or program that is handed a folder holding a quarantined file is allowed with a warning instead of refused (issue #1082).** `python3 look.py <repo>` and `./run.sh <repo>` were refused in a repository with such a file, though nothing showed that the program prints it. The warning names the folder. The value of a long option (`--root DIR`) already worked this way.

Refused as before: a quarantined file written out in the command, a wildcard that names one, and a search the command itself runs over such a folder (`grep -r x DIR`). The refusal of a search now names the folder that led to it.
