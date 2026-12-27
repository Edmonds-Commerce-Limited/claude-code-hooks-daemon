# Callout: An edit of a shell script is judged with the script around it

**Plan**: 00672

**Audience**: everyone

`secret_file_guard` judged an Edit of a shell script by the text it adds. An Edit that turns a protected file pattern from plain text into something the script reads is now refused too, as a Write of the resulting script already was (GitHub #1205). Taking away the opening line of a here-document that holds such a line is one example.

An Edit elsewhere in a script that was refused before is not refused for that, and removing a mention is always allowed. Nothing to do.
