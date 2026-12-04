# Callout: a slash command you type now counts as being at the keyboard

**Plan**: 00632
**Audience**: operators

Under unattended mode, `AskUserQuestion` is allowed through only when a human prompt reached the session in the last `human_presence_minutes`, and a slash command the owner typed (`/release`, for one) did not count, so the very next question was denied as unjustified. A typed slash command now counts when Claude Code recorded it as human-originated and its record holds nothing but the command tags; a skill the model starts through the Skill tool, meta records, local commands with no origin, supervisor-marked arguments and prose that merely quotes the tags still do not.
