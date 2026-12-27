# Callout: a quoted pattern inside a quoted substitution is read as one text

**Plan**: 00672

**Audience**: everyone who prints a count with a line like
`echo "ok: $(grep -c "^ *(PASS|ok)" <<< "$out")"`

The secret file guard read the first quote inside the substitution as the end of the outer
text, so the grep pattern looked like a file pattern and the command was refused where a
protected file lies in the working folder (GitHub #1125). Quotes inside a substitution now
pair on their own, as in bash. A file pattern outside quotes in the same place is refused as
before.
