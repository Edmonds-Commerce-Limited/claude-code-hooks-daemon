# Callout: A quarantine-guard deny that gave up now says so

**Plan**: none (GitHub #998)
**Audience**: client projects

For projects that enable the quarantine artefact read guard: when the quarantine artefact read guard cannot finish judging a call, it still fails closed and denies the call. That kind of deny now says why and states that no artefact was found: "This is a give-up deny". The cases are a path in the call that could not be placed, nesting past the scanner's bound, and a link-following read that could not be judged (for example, a directory it enters cannot be listed). Before this change, those denies showed only the matched glob and read exactly like a real match on a quarantined file (reported as issue #998). A real match is unchanged and still names only the glob.
