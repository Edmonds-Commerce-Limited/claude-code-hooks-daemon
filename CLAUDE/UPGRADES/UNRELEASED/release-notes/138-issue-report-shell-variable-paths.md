# Callout: issue-report accepts shell-variable paths and refuses absolute paths hidden behind `=`

**Plan**: 00474
**Audience**: everyone

The reproduction field of `hooks-daemon issue-report` no longer reads a path built on a shell variable as absolute. `${script_dir}/lib.bash`, `"$d"/x` and a walk-up loop such as `d="$d/.."` are accepted, because the variable stands where a project root would and names nobody. What follows the variable is still judged: a single name or `..` walk passes, while a deeper tree must be a daemon path or it is refused as client code. The same change closes a redaction gap. An absolute path after `=` or inside a colon path list (`d=/home/alice/project`, `--config=/srv/x`, `PATH=/opt/a:/home/bob/bin`) used to pass unexamined and is now refused, and an internal URL inside an option is refused as a URL. Addresses issue 517.
