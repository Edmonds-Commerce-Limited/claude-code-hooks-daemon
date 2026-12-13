# Callout: Recursive reads are judged with certainty, or refused

**Plan**: 00664
**Audience**: everyone

The secret-file guard now refuses a recursive read (`grep -r`, `rg`, `find` and similar, including script text written into a shell within the same command) when it cannot place the read's roots with certainty, instead of allowing it. Very large commands that cannot be judged within the time limit are now refused rather than allowed. An ordinary recursive search with plain, literal roots that reach no protected file is still allowed; if one is refused, name narrower literal roots.
