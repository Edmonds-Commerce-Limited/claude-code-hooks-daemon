# Callout: mkplan.bash --journal now finds a legacy 3-digit plan folder

**Plan**: none (issue 554)
**Audience**: everyone

`mkplan.bash --journal` zero-padded the plan number to five digits and only matched folders named that way, so a legacy folder such as `022-old` could not take a journal entry. The plan is now matched by numeric value: `22`, `022`, `00022`, `022-old` and `00022-old` all resolve it. A full folder name must match its name exactly. If two folders share a number in different widths, the command refuses and lists both. The not-found error names the accepted forms. Re-run the deploy so `CLAUDE/Plan/mkplan.bash` picks up the change.
