# Callout: `delete-branch` names each verdict as it falls

**Plan**: 00672

**Audience**: everyone

**A `delete-branch` run that a time limit ends has said what it reached (issue #818).** The first line stands before the first check. Every progress line then names the branches it settled, with their verdict, on the error output; the list at the end is as before. With `--format json` the standard output still holds only the JSON.
