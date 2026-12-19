# Callout: a branch-reject dispatch whose Agent call fails can be dispatched again

**Plan**: none (GitHub #753)
**Audience**: operators

The branch removal vote admits each printed reviewer or decider prompt once, recording its nonce as dispatched when the Agent call is admitted. When the harness then rejected that call (for example "agent type not found"), nothing released the record, so the same prompt was refused for good and the vote could not go on. A new silent PostToolUseFailure handler, `branch_reject_dispatch_releaser`, on by default, releases the record of a dispatch whose Agent call failed, so the same printed prompt is admitted again. A dispatch whose agent did start (bound to an agent id, or whose reviewer has stopped) keeps its one-agent-per-nonce guarantee. A PostToolUse result that carries no agent id still leaves its record alone, as before, because it may be a reviewer that is still running.

Nothing to do: the handler is added to the default configuration.
