## 12:23 · action · —

v3.80.1 published 2026-12-16: tag v3.80.1 on merge 7f2e19d6f (PR #772), Release gate run 49784880372 green on 3a998c64d.

Stray authorisation spent on purpose. At 10:52Z a release-authorise on the standing grant $owqVM0AMqFeazXIw_JSeeG46oFyyTxUrYshK4XvT6tI (patch,minor accept-wip, uses 10) wrote a pending authorisation that v3.80.1 never needed: its Stage 0 had already consumed $pzImGXPkhpcV_D7tRVw8db8LUmHsRR8S3DwMe3xyeLw on 15 Dec. The coordinator had asked for that authorise before anyone checked the need. While pending, the record would have refused the owner's hotfix approval until 2026-12-17T10:52Z, about an hour before that approval's own window closed.

After the v3.80.1 tag was verified, and with the coordinator's yes (12:22Z), it was voided with `release-slate-check --accept --consume 'teamchat:$owqVM...'`. That is the form invoke.sh runs for an accept-wip authorisation, and accept-wip is in the grant. The run spent 1 of the grant's 10 uses. The same command without --accept had refused first (slate not clean) and consumed nothing.

Hotfix authorised: the owner's "/release hotfix" ($LSDEScXQL13ianQVp4Jvek9GBa7-ebVsotrgt1c39Lg, Q28, sent 11:58:39Z, verified human) was accepted by release-authorise. Run line: `bash .claude/skills/release/invoke.sh hotfix 'teamchat:$LSDEScXQL13ianQVp4Jvek9GBa7-ebVsotrgt1c39Lg'`. Its window ends 2026-12-17T11:58:39Z, so Stage 0 must run before then.
