# Callout: a folder that a script keeps in a variable is judged like one written out

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

A shell script that reads every file of a folder is now judged the same way whether the folder stands
in the command or in a variable that the script sets to a plain text. Such a script can be refused
now where it was let pass before, but never where the same command with the folder written out is
allowed.

Not followed: a value handed on through a second variable or as an argument of a function, a value
that is read in or that printf puts into a variable, a value that is added to, an expansion that
changes the value, and a read inside a here-document.
