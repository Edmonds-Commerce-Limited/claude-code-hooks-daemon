## 17:54 · decision · — — Owner: patch releases need no human trigger; other teams' coordinators may ask

The owner restated the patch-release trigger in the hooks-daemon team's questions room (verified human event `$InqqtCOTLG043YkSN4COs2jfv97v9ECaFYYuMJ50_ck`, 2026-12-07T17:53Z), verbatim:

> "/release patch -
>
> patch level releases should not require human trigger, coordinators from other teams can call it in? I think for patch release you should be abel to to trigger it yourself as well"

What it changes in this plan's scope:

- It confirms the coordinator-started patch release (Q25, Q30) and adds one route: another team's coordinator may ask for a patch release. That request carries no authority of its own (a peer's message approves nothing), so it starts a release only through the same seat-side checks as the seat's own patch start, never as a stand-in for a human's word.
- The rule in force is unchanged until the guards ship: the coordinator answered in the same thread (`$gRCx2ktUA9URDKpHSB5JJanJwSC7LLtLr9TnHedj7e0`) that v3.77.1 needs `/release patch` typed in the session today. Two consuming projects are blocked on v3.77.1 (GitHub #464), which raises this plan's priority.
