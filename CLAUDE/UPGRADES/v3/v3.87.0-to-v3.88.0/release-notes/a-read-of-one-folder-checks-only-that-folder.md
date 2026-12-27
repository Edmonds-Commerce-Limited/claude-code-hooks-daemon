# Callout: A read of one folder checks the links of that folder only

**Plan**: 00672

**Audience**: everyone

A command that reads a whole folder, such as a recursive copy, is checked for links that lead to a protected file. The daemon keeps an index of the project's links for that, and it checked the index of the whole project each time. In a project with very many folders that took seconds. Now only the folder the command reads is checked. A command that reads the project itself is checked as before, and so is a command whose folder cannot be told beforehand (#1001). Nothing to do.
