# Callout: the scratch guard reads brace groups, `touch` and a variable you set

**Plan**: 00672
**Audience**: everyone

**Several scratch entries made with one brace group are no longer refused when each name is valid.** `mkdir -p untracked/scratch/ttl-60m/{<unix time>-a,<unix time>-b}` was refused as "no valid stamp" because the group was read as part of the name. Each name is now judged on its own, and a refusal names the one that is wrong.

- **A `touch` counts as making an entry.** `touch untracked/scratch/f` is now refused, as `echo x > untracked/scratch/f` already was. `touch -c` makes nothing and is not judged.
- **A variable the command sets is read as its value** in `mkdir` and the other commands that make a folder: `D=untracked/scratch/d; mkdir "$D"` is refused. A variable set elsewhere is not judged.
