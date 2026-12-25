# Callout: reading CI with the address in a variable is no longer taken for a branch delete

**Plan**: 00672
**Audience**: everyone

**`gh api "$base/jobs?page=1"` is allowed** (issue #851). An address that began with a variable, or that named a ref with a variable in it, was refused as a remote branch delete, although a call with no method, field or input only reads.

It is allowed when the call is a GET for certain: one address, every variable in it in double quotes, and beside it only options that read (`--jq`, `--paginate`, `--template`, an `Accept:` header, `-X GET`). Saving it with `n=$(gh api "$u")`, a loop, a pipe and a redirect to a plain file name are fine too. So is a substitution in the quoted address, such as `$(git rev-parse v1)`; the command in it is judged on its own.

**Still refused:** `-X DELETE "$u"`, a method in a variable, a variable without quotes, `"$@"`, a field or an `--input`.
