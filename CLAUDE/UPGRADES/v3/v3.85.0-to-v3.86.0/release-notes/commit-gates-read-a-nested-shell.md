# Callout: The commit gates judge a commit given to another shell

**Plan**: 00672

**Audience**: everyone

A `git commit` inside a string another shell runs (`bash -c 'git add a && git commit -m …'`, `sh -c`, `eval`), or in the text a shell reads as its input (`bash <<'EOF'`), is now judged by every gate that judges the same commit typed directly: the staged content and message checks, the documentation and plan checks, the staged syntax check, the vendored documents check and the pinned release check. A blocked term in a tag, a branch name or a git identity set there is found too.

The guard for host commands also reads text a shell takes as its input: `crontab -r` in `bash <<'EOF'` is refused like `bash -c 'crontab -r'`.
