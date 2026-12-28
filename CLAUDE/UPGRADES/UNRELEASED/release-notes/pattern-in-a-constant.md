# Callout: a file pattern in a constant of a Python program

**Plan**: 00672

**Audience**: everyone whose agents write scripts with a Python program in them

The secret file guard judges a file pattern that a Python program keeps in a constant like the same pattern in the call that uses it. A command or a script that was allowed before may be refused now if the pattern reaches a protected file. A constant that is only compared or printed, or whose pattern reaches no protected file, is allowed as before.
