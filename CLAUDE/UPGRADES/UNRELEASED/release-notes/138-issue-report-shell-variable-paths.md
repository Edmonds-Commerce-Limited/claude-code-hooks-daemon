# Callout: issue-report accepts shell-variable paths and refuses absolute paths hidden behind `=`

**Plan**: 00474
**Audience**: everyone

The reproduction field of `hooks-daemon issue-report` no longer reads a path built on a shell variable as absolute. `${script_dir}/lib.bash`, `"$d"/x` and a walk-up loop such as `d="$d/.."` are accepted, because the variable stands where a project root would and names nobody. What follows the variable is still judged, with or without a file extension and across every variable in the token: a single name or `..` walk passes, while two or more names (`${HOME}/acme/x`, `a$d/b/c`, `$a/acme/$b/private`) must be a daemon path or they are refused as client code. The same change closes a redaction gap. An absolute path after `=` or inside a colon path list (`d=/home/alice/project`, `--config=/srv/x`, `PATH=/opt/a:/home/bob/bin`) or in a parameter default (`${X:-/home/joe/x}`, also `:=`, `:+`, `:?`) used to pass unexamined and is now refused. An internal URL inside an option is refused as a URL, and a `file://` URL's refusal quotes the path it names. Addresses issue 517.
