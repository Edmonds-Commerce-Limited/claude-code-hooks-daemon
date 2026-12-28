# Callout: a quoted text that a script hands to its own function

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

A quoted text in a shell script that looks like a file pattern, but is only an argument of a function
the same script writes out, is no longer refused when no protected file fits it. The guard says so in
one line. When such a file is there, the script is refused as before.

Judged as before: a text that is a protected name but for its pattern letters, a text whose bracket
groups could stand for more than 256 names, a text with a word of more than 256 letters, a text
without quotes, a text with a slash, a tilde, a dollar sign or a backtick, a script that changes the
folder or how patterns are read, a text that stands in an assignment, a list or a comparison, a text
with a bracket right behind one of `?`, `*`, `+`, `@` or `!`, and a script with more than 64
different texts of this kind or with texts that could stand for more than 1024 names in all. So is
every such text while the guard does not know which protected files there are.

**This rule refuses less than the release before.** That release refused such a text whether a file
fitted or not, so it had none of these known gaps, which are new with this change:

- The guard looks when the script is written. A protected file that is made later is not seen when
  the script runs.
- In the project's root, the current folder and the folder of the script a new file counts at once.
  In other folders it counts once the guard's list of protected files has been renewed, which happens
  in the background.
- What a function reads after it has changed the text itself is not seen.
- The guard knows the files of this project only. What the function reads outside of it, or on
  another machine, is not seen.
