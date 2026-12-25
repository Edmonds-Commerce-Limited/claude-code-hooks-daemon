# Callout: a commit of a large-file pointer says that the content was not scanned

**Plan**: 00672

**Audience**: client projects

**`sensitive_content` now says so when a commit records a Git LFS pointer (issue #1086).** The commit holds only the pointer's few lines, and the content is stored elsewhere, so the guard cannot read it from the commit. Before, such a commit passed without a word. It still passes, with a note that names the file. Check its content by hand if a term could be in it.
