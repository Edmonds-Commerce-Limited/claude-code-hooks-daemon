# Callout: A branch-reject vote requested in another repository reaches its own store

**Plan**: none (GitHub #895)
**Audience**: operators

A `branch-reject request` run in repository B and dispatched from a session whose project is repository A was refused ("no outstanding request carries nonce"), because the dispatch gate, binder, releaser and verdict recorder all looked in A's store. The request now names its store on the prompt's second line, and all four handlers use that store once it checks out: an absolute canonical path, in a main checkout whose TRACKED project config leaves the dispatch gate on, equal to that repository's own configured state directory. A duplicated, misplaced or unverifiable store line is refused, never a fallback. The binder files a pointer in the session's own store so the recorder finds the requesting store from the stopping agent's id, never from the reviewer's transcript.

A vote stranded this way (the pointer deleted by the reviewer, or B's config changed mid-vote) records nothing and stays dispatched until the dispatched-request age limit tracked as #1048 lands; that is the backstop. The recorder logs such a vote at WARNING with the nonce and the named store.

**Version skew, stated plainly**: the fix needs repository B's CLI at this version, because only a new CLI writes the store line. An older B writes prompts with no store line; those still go to the session's own store and are refused as before when the session is in another repository. A new B prompt seen by an older session daemon is refused (fails closed). A pinned older B is not fixed by this change.
