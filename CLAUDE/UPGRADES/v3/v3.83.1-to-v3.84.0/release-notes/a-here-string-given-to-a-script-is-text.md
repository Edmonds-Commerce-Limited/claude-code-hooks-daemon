# Callout: A here-string given to a script is text, and a script behind an unknown `cd` gets a warning

**Plan**: 00672

**Audience**: everyone

**The quarantine guard no longer warns about the text of a here-string in `bash run.sh <<< "$TEXT"` (issue #990).** The word behind `<<<` is text on standard input, not a path the script is handed. A here-string that is itself the script, as in `bash <<< "$TEXT"`, is judged as before.

After a `cd` whose target only the running shell knows, a script that is handed a relative folder now gets a warning when that word could name a folder with a quarantined file. `cd "$DIR" && bash scan.sh Plan` passed without a word. Other words, as in `cd "$DIR" && python3 manage.py migrate`, stay without one. Nothing new is refused.
