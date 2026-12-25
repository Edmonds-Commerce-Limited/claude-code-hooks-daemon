# Callout: A comment opener inside a string opens no comment

**Plan**: 00672

**Audience**: client projects

**A path such as `"src/*"` in a string no longer makes the code after it count as one long comment (issue #1159).** The comment size and changelog guards read a block-comment opener in a string as a comment when a closer came anywhere later in the file. They did the same for one on an inner line of a string over several lines. So a Go test file without a single comment was refused as an over-long comment.

- A string on one line is recognised in every language with block comments.
- A string over several lines is recognised in Go (backticks), JavaScript and TypeScript (template literals), and Java, Kotlin, C#, Swift and Dart (three double quotes).
- A `//` or `#` inside a string on one line can still be taken for a comment.
