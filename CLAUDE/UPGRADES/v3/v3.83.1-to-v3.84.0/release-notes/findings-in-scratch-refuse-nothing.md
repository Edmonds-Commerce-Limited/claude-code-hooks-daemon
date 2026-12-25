# Callout: a lint finding in a scratch file is shown and refuses nothing

**Plan**: 00672

**Audience**: everyone

**`lint_on_edit` no longer refuses a file in the scratch folder (issue #1080).** A script copied there often lacks the files it stands beside in the project, so the linter reported faults the original does not have. The findings are now shown as a note. The same text is refused as before once it is written to a project path, also through a link in the scratch folder, and in a worktree or clone that stands inside the scratch folder. When one command writes several files, a note on the first no longer keeps the next ones from being checked.
