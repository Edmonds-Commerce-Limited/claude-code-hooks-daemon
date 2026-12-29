# Callout: A commit whose paths stand in a variable is judged on those paths

**Plan**: 00672

**Audience**: everyone who commits with a path list

A commit whose paths stand in a variable is judged on those paths. A plan or a document that is moved as a whole may be committed with its paths in a variable: the plan and document gates read a plain value that the same command sets. A commit that they passed because its path was not read can now be refused for a real finding in that file. A path that cannot be known before the command runs is judged as before. A command with a here-document is judged as before. Such a commit takes about 12 ms more processor time in the two gates than in v3.88.12, 37 ms instead of 25 (medians of 7 runs per text, measured on a shared machine).
