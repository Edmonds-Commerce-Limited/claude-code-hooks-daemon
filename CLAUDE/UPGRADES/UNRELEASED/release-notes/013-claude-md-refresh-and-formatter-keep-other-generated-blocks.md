# Callout: CLAUDE.md refreshes and markdown formatting keep other tools' generated blocks

**Plan**: none (GitHub #920)
**Audience**: operators

The daemon used to run mdformat over the whole of CLAUDE.md each time it refreshed its own block. `markdown_table_formatter` did the same to any `.md` file after an edit. Both reflowed blocks that other generators own, so those tools' staleness checks failed until their block was regenerated, and broke again at the next restart or edit.

- On a restart, the daemon formats only its own `<hooksdaemon>` block. Every byte outside that block is left as it is.
- `markdown_table_formatter`, `format-markdown` and the injector keep another tool's generated block byte for byte. Such a block starts at a line holding only an HTML comment that names `begin` or `start` as a word, such as `<!-- BEGIN_TF_DOCS -->` or `<!-- kotlin-qa:begin -->`. It ends at the next comment naming `end`. A `<!-- name -->` … `<!-- /name -->` pair counts too. The rest of the file is formatted as before.

A marker inside a code fence, or an opener with no closer, protects nothing.
