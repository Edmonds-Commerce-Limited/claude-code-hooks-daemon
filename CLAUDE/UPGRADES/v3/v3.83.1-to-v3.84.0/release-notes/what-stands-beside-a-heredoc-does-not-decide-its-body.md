# Callout: what stands beside a here-document does not decide how its body is read

**Plan**: 00672
**Audience**: everyone

**A script written with `cat > "$f/a" <<'EOF'` stays text when the word `exec` stands elsewhere in the command** (issue #842). `secret_file_guard` refused a pattern in it, such as the `case` arm `--name=*)`, as soon as the command also held `exec real "$@"`, `docker exec`, `exec 3>&1` or a comment with the word. Now only an `exec` that opens a file (`exec 3>"$pipe"`) counts, beside `coproc` and a process substitution.

**A body without quotes around its end word is read as the text it becomes** when it only fills in plain variables and is only stored or printed: `\$*` in it is the parameter `$*` of the written script, and `case "\$1" in --x=*)` a `case` arm. A body with a command substitution, or one given to a shell, is judged as before, and so is a protected name written out in any body.
