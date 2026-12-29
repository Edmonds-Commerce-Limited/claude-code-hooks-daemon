# Callout: a file pattern in a constant of a Python program

**Plan**: 00672

**Audience**: everyone whose agents write scripts with a Python program in them

The secret file guard judges a file pattern that a Python program keeps in a constant like the same pattern in the call that uses it. This also covers a pattern given by keyword, and one given as an argument to a text that a shell runs. A command or a script that was allowed before may be refused now if the pattern reaches a protected file. This holds also where the program never comes to that call, as with a pattern written in the call. A constant that is only compared or printed, or whose pattern reaches no protected file, is allowed as before. A name that is given more than one value is judged as before. A pattern from a name is judged as before where the program does not show the folder. Python programs only: constants in programs of other languages are not followed. Reading a command that calls Python takes a little longer than in v3.88.11: in our measurements a few thousandths of a second on an ordinary one, less than a tenth of a second on a program of 20,000 characters, and about 1.4 seconds of processor time more on 200,000 characters made of many small programs. It adds judgements and takes none away: the tests of this guard that v3.88.11 had all pass unchanged.
