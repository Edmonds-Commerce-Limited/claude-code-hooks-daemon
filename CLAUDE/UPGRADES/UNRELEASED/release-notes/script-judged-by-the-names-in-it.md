# Callout: A script that cannot be read in full is judged by the names in it

**Plan**: 00672

**Audience**: everyone whose agents write shell scripts

The secret file guard now judges a script that it cannot read in full by the protected names written out in it. Such a script was allowed with a note before and can be refused now. A script that the guard allows when it reads it in full is not refused for this. Anything else in it that could not be judged still gets the note, and the note says that the names were judged. Where the full judgement runs into its time limit, the second look adds time to that Write: 0.17 s at 20 KB, about 0.9 s at 100 KB and 3.5 s at 400 KB, measured on a shared machine at a load of 3 to 6.
