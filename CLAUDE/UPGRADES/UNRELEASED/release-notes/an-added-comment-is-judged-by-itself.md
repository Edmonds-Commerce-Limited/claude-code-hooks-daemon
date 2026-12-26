# Callout: A comment added to a shell script is allowed whatever else the script holds

**Plan**: 00672

**Audience**: everyone

An Edit that added a comment with a star, such as a bullet list, was refused when the script already held a line that `secret_file_guard` refuses. The added text is now read as it stands in the edited file: in a comment a star opens nothing. An added read is refused as before, also beside an older one, and so is text that looks like a comment inside a string or here-document that a shell runs. Nothing to do.
