# Callout: a dotted id inside a diagnostic label in source is not a path

**Plan**: none (GitHub #969)
**Audience**: operators

`secret_file_guard` refused a Write or Edit of source code holding a compiler-style diagnostic string such as `"error[<tool>.<word>.found]"`, where `<word>` is a protected word, as R-SECRET-SCRIPT-AUTHOR. The bare id and the id after a space were already allowed. The word before the bracket kept the token from being read as an identifier, so the whole bracketed text was judged as a file name. An identifier label followed by `[` is now set aside, and the id inside it is judged exactly as the bare id would be. `"error[<tool>.<word>.found]"`, `"warning[<id>]: ..."` and `"error[<id>.]"` are allowed.

A label never changes the verdict: a name that denies on its own, such as a protected file name that exists in the project, an extension-shaped protected name, or a path with a separator, denies inside the label too. A literal handed to a file-open or path-building call is still judged as a path.
