# Callout: Two false matches in shell scripts are narrowed

**Plan**: 00672

**Audience**: everyone whose agents edit shell scripts

An Edit that puts the quotes of a script right is judged by the script as it then stands, and a quoted text below a marker line of a merge conflict is read as without that line. A read of a protected file in such a script stays refused.
