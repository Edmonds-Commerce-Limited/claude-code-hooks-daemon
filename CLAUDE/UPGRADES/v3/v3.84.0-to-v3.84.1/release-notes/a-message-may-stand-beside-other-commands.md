# Callout: a message that quotes a git command may stand beside other commands

**Plan**: 00672
**Audience**: everyone

**A teamchat message that quotes a refused git command is allowed when another command stands beside it, such as a `cd` before it or a pipe that shortens the answer (issue #830).** Until now the message was free only when it was the whole command.

The commands beside it are judged as before. The words of the message stay judged when something can run them: a shell that receives them, or a `$( )` inside them. The same now holds for a `gh` title or body held in a variable, when a shell receives what `gh` prints.
