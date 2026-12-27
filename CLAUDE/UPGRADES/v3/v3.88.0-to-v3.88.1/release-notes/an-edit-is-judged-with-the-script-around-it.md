# Callout: An edit of a shell script is judged with the lines it changes around it

**Plan**: 00672

**Audience**: everyone

`secret_file_guard` judged an Edit of a shell script by the text it adds. An Edit that turns a protected file pattern from plain text into something the script reads is now refused too, as a Write of the resulting script already was (GitHub #1205). Taking away the opening line of a here-document that holds such a line is one example.

Only the lines the edit changes are judged, so an Edit elsewhere in a script that holds such a pattern stays allowed, and so does removing a mention. Nothing to do.
