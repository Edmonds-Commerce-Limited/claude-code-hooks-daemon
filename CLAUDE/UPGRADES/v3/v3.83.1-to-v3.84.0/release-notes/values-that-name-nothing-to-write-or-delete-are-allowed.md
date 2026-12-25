# Callout: values that name nothing to write or delete are allowed

**Plan**: 00672
**Audience**: everyone

**`composer require 'ext-dom:*'` and `pytest --cov=src` are no write to a protected path** (issue #829, issue #720). `write_protected_paths` read the star behind the colon as "every file here", and the folder that is only measured as one to write. Only a quoted value of stars alone is left out: `ext-dom:*` without quotes, `'x:src/*'` and a whole `'*'` are judged as before.

**An apostrophe in a comment changes nothing on the next line** (issue #984). `write_protected_paths` read `# it's` as an open quote. Text in quotes on a later line was then refused, and a delete behind a substitution there (`rm $(…) <protected>`) could be missed.

**A `#` that bash reads as text hides nothing** (issue #1171). In `${x% #*}`, `[[ $a =~ (#|b) ]]`, `(( ))` and `@(#|b)` the sign starts no comment. The rest of the line was skipped, so `echo ${x% #*} && echo a > <protected>` was allowed; it is refused now.

**An apostrophe in a here-document hides nothing after it** (issue #982). After `cat <<EOF` with `it's` in its body, a delete behind a substitution on a later line was allowed. A quote the body leaves open ends with the body now.

**A quoted pattern in a command line for `ssh` names no local file** (issue #736). `ssh h 'grep -o "[0-9]+" f'` was refused by `write_protected_paths` inside a protected tree, because the whole line was read as one name with a wildcard. Its words are judged one by one now. A wildcard without quotes of its own (`ssh h 'rm x*'`) is judged as before.

**A chain of branch switches is no discard** (issue #815). `git -C a checkout main && git -C b checkout master` and `git fetch origin && git checkout --detach <full commit id>` are read as each switch alone is. A name that may mean something else by then (`HEAD~1`, a branch the fetch may bring) stays refused, and the refusal names `git switch`, which never restores a path. `git switch main && git merge --ff-only origin/main` in a detached worktree is a merge on `main`, and `detached_head_commit_guard` allows it.

**`gh pr merge <n> --delete-branch=false` is no branch delete** (issue #738). It asks `gh` to keep the branch. `destructive_git` still refuses every form that deletes one, and a value it cannot read.

**A `gh api` method written with a wildcard counts as unknown** (issue #837). `gh api -X DEL[E]TE …/git/ref[s]/heads/b` was not read as a branch delete, because neither word stood there in full. No method has a wildcard in its name, so nothing else is refused by this.
