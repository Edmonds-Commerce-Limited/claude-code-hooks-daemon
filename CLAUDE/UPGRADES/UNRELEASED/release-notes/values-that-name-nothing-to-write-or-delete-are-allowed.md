# Callout: values that name nothing to write or delete are allowed

**Plan**: 00672
**Audience**: everyone

**`composer require 'ext-dom:*'` and `pytest --cov=src` are no write to a protected path** (issue #829, issue #720). `write_protected_paths` read the star behind the colon as "every file here", and the folder that is only measured as one to write. Only a quoted value of stars alone is left out: `ext-dom:*` without quotes, `'x:src/*'` and a whole `'*'` are judged as before.

**An apostrophe in a comment changes nothing on the next line** (issue #984). `write_protected_paths` read `# it's` as an open quote. Text in quotes on a later line was then refused, and a delete behind a substitution there (`rm $(…) <protected>`) could be missed.

**`gh pr merge <n> --delete-branch=false` is no branch delete** (issue #738). It asks `gh` to keep the branch. `destructive_git` still refuses every form that deletes one, and a value it cannot read.
