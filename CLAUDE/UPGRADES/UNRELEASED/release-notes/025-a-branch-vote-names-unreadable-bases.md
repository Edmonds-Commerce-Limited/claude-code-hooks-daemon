# Callout: a branch removal vote says when it measured against the local default alone

**Plan**: none (GitHub #963)
**Audience**: operators

A branch removal vote measures the branch against the local default, the remote's copy of the default and every integration line. If those other refs could not be read, the vote used to fall back to the local default alone without saying so in its prompt, so work already held on the remote default or a release line could be listed as the branch's own. The defender and decider prompts now say the local default alone was used, why the other bases could not be read, and that such work may be listed.
