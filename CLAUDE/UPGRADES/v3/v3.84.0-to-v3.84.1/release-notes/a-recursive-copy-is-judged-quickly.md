# Callout: a recursive copy is judged quickly

**Plan**: 00672
**Audience**: everyone

**A recursive copy of several folders is judged in a fraction of a second in a large project (issue #1067).** For each folder it was given, and again for the next guard, the daemon checked its list of the project's links against the whole project. It now does so once for each command. In a project of 6,000 folders, the two guards concerned took 4 seconds for a copy of 12 small folders, and one of them stopped at its time limit; they now take 0.2 seconds.

Any other command that reads several folders and follows links gains in the same way. What is allowed and refused has not changed.
