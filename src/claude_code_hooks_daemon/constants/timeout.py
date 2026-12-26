"""Timeout constants - Single source of truth for all timeout values.

This module defines all timeout values used throughout the daemon.
Eliminates magic numbers for timeouts and makes them easy to adjust.

Usage:
    from claude_code_hooks_daemon.constants import Timeout

    # Don't use: timeout=120000
    # Do use:
    result = execute_command(timeout=Timeout.BASH_DEFAULT)
"""

from typing import ClassVar

from claude_code_hooks_daemon.constants.events import EventType


class Timeout:
    """Timeout constants in various units.

    All timeout values are defined here to avoid magic numbers.
    Units are indicated in constant names or comments.
    """

    # Bash command timeouts (milliseconds)
    BASH_DEFAULT = 120_000  # 2 minutes (default for most commands)
    BASH_MAX = 600_000  # 10 minutes (maximum allowed)
    BASH_SHORT = 30_000  # 30 seconds (for quick operations)
    BASH_LONG = 300_000  # 5 minutes (for slower operations)

    # Unit conversion. Named so that a constant declared in one unit can be
    # re-expressed in another without a bare 1000 tripping the magic-value gate.
    MILLISECONDS_PER_SECOND = 1_000
    SECONDS_PER_MINUTE = 60
    MINUTES_PER_HOUR = 60
    SECONDS_PER_HOUR = SECONDS_PER_MINUTE * MINUTES_PER_HOUR

    # Daemon timeouts (seconds, for daemon configuration)
    DAEMON_IDLE = 600  # 10 minutes (daemon idle before shutdown)
    DAEMON_STARTUP = 30  # 30 seconds (wait for daemon to start)
    DAEMON_SHUTDOWN = 10  # 10 seconds (wait for daemon to shutdown)
    # How long a stopping daemon waits for requests already in flight to
    # finish before it closes its socket (server.py's shutdown drain).
    DAEMON_ACTIVE_REQUEST_DRAIN = 5  # seconds
    DAEMON_ACTIVE_REQUEST_DRAIN_POLL = 0.1  # seconds between drain checks
    # After a stopping daemon unlinks its socket, the pause that lets
    # connections already queued on the listener be accepted before the drain
    # counts active requests (server.py's shutdown).
    DAEMON_BACKLOG_SETTLE = 0.1  # seconds
    # The SIGTERM grace `stop` gives a daemon before SIGKILL. Derived from the
    # drain (Plan 00533, issue #124): when the two were both 5s, a daemon
    # stopped under load was still draining when the grace ran out, so every
    # such stop was escalated to SIGKILL. The margin covers the shutdown work
    # after the drain (closing the server, removing the socket and PID files).
    DAEMON_SHUTDOWN_AFTER_DRAIN_MARGIN = 3  # seconds
    DAEMON_SIGTERM_GRACE = DAEMON_ACTIVE_REQUEST_DRAIN + DAEMON_SHUTDOWN_AFTER_DRAIN_MARGIN
    # The waits server.py's shutdown makes AFTER the active-request drain, one
    # term each. Their sum is DAEMON_SHUTDOWN_AFTER_DRAIN_MARGIN (a test proves
    # it), so the stop's SIGTERM grace covers them.
    # The debouncer's scheduler thread is joined this long at most.
    DAEMON_DEBOUNCER_STOP = 0.5  # seconds
    # Ending the relay repairs the daemon owns: one grace per phase (SIGTERM,
    # then SIGKILL), shared by ALL repairs, so the stop takes at most the
    # deadline however many there are.
    DAEMON_REPAIR_STOP_GRACE = 0.5  # seconds per phase
    DAEMON_REPAIR_STOP_DEADLINE = 2 * DAEMON_REPAIR_STOP_GRACE
    # After the listeners close, the most a stopping daemon waits for the
    # connections still open on them before it aborts those. Without it
    # `wait_closed()` waits on every client for as long as the client likes.
    DAEMON_CONNECTION_CLOSE_GRACE = 1  # seconds
    # After those connections are aborted, the most the listeners take to finish closing.
    DAEMON_ABORT_WAIT = 0.5  # seconds
    # The longest a shutdown drain can run, one term per step of server
    # shutdown: the backlog settle, the active-request drain with the one poll
    # it can overshoot by, then the debouncer stop, the repair stop, the
    # connection grace and the abort wait.
    DAEMON_DRAIN_BOUND = (
        DAEMON_BACKLOG_SETTLE
        + DAEMON_ACTIVE_REQUEST_DRAIN
        + DAEMON_ACTIVE_REQUEST_DRAIN_POLL
        + DAEMON_DEBOUNCER_STOP
        + DAEMON_REPAIR_STOP_DEADLINE
        + DAEMON_CONNECTION_CLOSE_GRACE
        + DAEMON_ABORT_WAIT
    )
    # Past this age a draining marker stops sparing its daemon. It must
    # outlast the drain, or enforcement would stop a daemon still answering
    # calls; the slack covers a marker's mtime preceding the drain's first step.
    DAEMON_DRAINING_MARKER_SLACK = 2  # seconds
    DAEMON_DRAINING_MARKER_MAX_AGE = DAEMON_DRAIN_BOUND + DAEMON_DRAINING_MARKER_SLACK
    # A process that ignores SIGTERM for the whole `DAEMON_SIGTERM_GRACE`
    # period (Plan 00466 N40 review 2 MA2) is escalated to SIGKILL, which a
    # process cannot catch, block or ignore -- this second, shorter budget is
    # only for the OS to actually reap it afterward.
    DAEMON_SIGKILL_GRACE = 2  # 2 seconds (wait after SIGKILL for the OS to reap)
    # A restart is a shutdown FOLLOWED BY a startup, so its budget is the sum.
    # Giving it DAEMON_SHUTDOWN alone asserts that stop-and-start fits inside
    # the stop budget -- structurally impossible whenever startup is the slower
    # half, which it is here by 3x.
    DAEMON_RESTART = DAEMON_SHUTDOWN + DAEMON_STARTUP

    # Request timeouts (seconds)
    REQUEST_DEFAULT = 30  # 30 seconds (client request timeout)
    REQUEST_LONG = 60  # 1 minute (for long-running requests)

    # The `timeout` the daemon registers in settings.json for its PreToolUse
    # and PostToolUse hooks (seconds). Claude Code cancels a command hook at
    # it, and a cancelled PreToolUse hook lets the tool call run unjudged.
    REGISTERED_HOOK_TIMEOUT = 60
    # Plan 00466 N126 round 2 (F3): how long hooks-relay waits for the
    # forwarder it hands a failed PreToolUse exchange to (seconds). Twin of
    # HANDOFF_TIMEOUT_MS in relay/hooks_relay.rs. A hand-off never starts or
    # asks the daemon, so this bounds a bash start-up and one python3 check.
    RELAY_HANDOFF_BUDGET = 10
    # Headroom left under REGISTERED_HOOK_TIMEOUT after the relay's wait and
    # its hand-off, for process start-up and writing the answer (seconds).
    RELAY_HOOK_TIMEOUT_MARGIN = 5
    # The most `transport.timeout_seconds` may be: the relay's wait plus its
    # hand-off plus the margin must end before Claude Code cancels the hook.
    RELAY_TIMEOUT_CAP = REGISTERED_HOOK_TIMEOUT - RELAY_HANDOFF_BUDGET - RELAY_HOOK_TIMEOUT_MARGIN

    # Hook dispatch timeouts (milliseconds)
    HOOK_DISPATCH = 5_000  # 5 seconds (max time for single handler)
    HOOK_TOTAL = 30_000  # 30 seconds (max time for all handlers in chain)
    # Daemon-side chain deadline (seconds; Plan 00466 N25). Well under
    # HOOK_TOTAL's 30s client budget: a client-side timeout fails the WHOLE
    # chain OPEN (`.claude/init.sh` reads it as an empty context, an ALLOW
    # for every non-Stop event), so a slow handler bypassed every guard
    # behind it. Enforced inside `HandlerChain.execute` instead, where a
    # SAFETY+BLOCKING handler can still be told from an advisory and denied
    # rather than silently skipped.
    CHAIN_DEADLINE_DEFAULT = 20

    # Minimum gap wanted (Plan 00466 N40 m6) between ChainConfig's
    # deadline_seconds and the client's own socket timeout
    # (SOCKET_DISPATCH_ROUNDTRIP below, or a shorter relay/nc
    # transport.timeout_seconds). With less, the client's timeout answers
    # before the daemon's deadline-triggered deny, which names the handler,
    # can be built and sent back. 5s covers serialising and flushing it.
    # A shortfall is reported in health, not rejected (review 2 mA4).
    CHAIN_DEADLINE_SOCKET_MARGIN_SECONDS = 5

    # SAFETY handler input-size cap in bytes (Plan 00466 N34 remedy 3),
    # defence in depth alongside CHAIN_DEADLINE_DEFAULT. Ordinary source
    # files are typically well under a few hundred KB; 2 MiB stays
    # comfortably above even a large generated asset while still catching a
    # payload far outside normal use BEFORE dispatch overhead is spent on it.
    SAFETY_INPUT_SIZE_CAP_BYTES = 2 * 1024 * 1024  # 2 MiB

    # Straggler health thresholds (Plan 00466 N40 M2): an abandoned handler
    # dispatch ("straggler") is one whose own BoundedDispatcher.run() call
    # already gave up waiting on it -- it is still running in the
    # background, consuming a thread (and, if CPU-bound, real CPU) with no
    # verdict ever coming. A handful is unremarkable; enough of them at once,
    # or one stuck long enough, means the daemon can no longer promise a
    # timely verdict at all.
    STRAGGLER_UNHEALTHY_COUNT = 4  # concurrent stragglers before DEGRADED health
    STRAGGLER_RESTART_AFTER_SECONDS = 120  # oldest straggler's age before self-restart

    # How many handler chains the shared dispatcher runs at once by default
    # (`daemon.chain.max_inflight`), across every session one daemon serves.
    DISPATCH_MAX_INFLIGHT = 16
    # Dispatch-pool saturation (Plan 00533, issue #124). A call that finds
    # every slot taken waits this long for one before it is refused: long
    # enough to ride out a burst one call over the limit, a tenth of
    # CHAIN_DEADLINE_DEFAULT so a refused call still answers well inside the
    # client's budget. The wait also counts against the call's own deadline.
    DISPATCH_SLOT_WAIT_SECONDS = 2.0
    # A call that wins a slot only after waiting is refused when less than
    # this is left of its budget: it could not be judged in that time.
    DISPATCH_MIN_RUN_SECONDS = 0.1
    # The daemon's own recovery commands bypass the pool above but share a
    # small one of their own, held until each call really finishes, so
    # routine `status` calls against a wedged handler cannot pile up.
    DISPATCH_EXEMPT_MAX_INFLIGHT = 2
    # Refusals that continue this long are one sustained episode, logged as a
    # WARNING naming its duration, and again at most once per interval. The
    # episode ends only after a quiet period with no refusal at all: under
    # overload some callers still win a slot, which is not recovery.
    DISPATCH_SATURATION_WARN_AFTER_SECONDS = 10.0
    DISPATCH_SATURATION_WARN_INTERVAL_SECONDS = 30.0
    DISPATCH_SATURATION_QUIET_SECONDS = 5.0

    # Network/IO timeouts (seconds)
    SOCKET_CONNECT = 5  # 5 seconds (Unix socket connection)
    FILE_LOCK = 10  # 10 seconds (file lock acquisition)
    # A full send-hook-and-await-response round-trip over the socket. This is
    # NOT the same budget as SOCKET_CONNECT and must never borrow it: connecting
    # to a local AF_UNIX socket is sub-millisecond, whereas the response is only
    # written after the whole handler chain has run -- an operation the daemon
    # itself bounds at HOOK_TOTAL. A test that puts a connect-sized budget on a
    # dispatch recv is silently asserting a latency budget it never meant to
    # assert, and fails under CPU contention rather than on any defect.
    SOCKET_DISPATCH_ROUNDTRIP = HOOK_TOTAL / MILLISECONDS_PER_SECOND

    # Retry timeouts (milliseconds)
    RETRY_DELAY_SHORT = 100  # 100ms (initial retry delay)
    RETRY_DELAY_MEDIUM = 500  # 500ms (medium retry delay)
    RETRY_DELAY_LONG = 2_000  # 2 seconds (long retry delay)

    # Handler-specific timeouts (seconds, used in subprocess calls)
    ESLINT_CHECK = 30  # 30 seconds (ESLint validation)
    LINT_CHECK = 15  # 15 seconds (generic lint validation)
    # 5 seconds for ALL files of one commit, however many. The chain refuses a commit it
    # could not judge in time, while this gate lets an unchecked file through, so it has
    # to end first, and to leave the handlers after it the margin below.
    STAGED_LINT_GATE: ClassVar[float] = 5
    STAGED_LINT_GATE_CHAIN_MARGIN = 2
    # 8 seconds (one `gh` call: identity, issue view/list, or the claim edit).
    # Short on purpose: a lookup that cannot answer in this time degrades to an
    # advisory, never a denial, so waiting longer buys nothing.
    GH_LOOKUP = 8
    # Plan 00631: one `teamchat whoami --json` call. It can sit on a hook's hot
    # path, and a probe that cannot answer in time degrades to "role unknown"
    # (guards stay armed), so a longer wait buys nothing.
    TEAMCHAT_WHOAMI = 2
    # Plan 00634: one `teamchat verify` call before a destructive act. A verify
    # that cannot answer in time is a deny, so a longer wait buys nothing.
    TEAMCHAT_VERIFY = 3
    # Plan 00656 R6: one `teamchat questions --waiting` call at an over-cap stop. A
    # reading that cannot answer in time is "unknown", which gives no exit.
    TEAMCHAT_QUESTIONS = 3
    GIT_STATUS_SHORT = 0.5  # 0.5 seconds (quick git status check)
    GIT_CONTEXT = 5  # 5 seconds (git context gathering)
    GIT_FETCH_BACKGROUND = 30  # 30 seconds (background git fetch in status line)
    GIT_FETCH_SESSION = 30  # 30 seconds (full fetch --all --prune on session start)
    # 300 seconds (the park push: git runs the repository's pre-push hook, often a QA
    # run, before sending anything, so the 30 second fetch bound killed a push whose
    # hook was merely slow). Scaled by host load up to GIT_PUSH_HOOK_MAX.
    GIT_PUSH_HOOK = 300
    GIT_PUSH_HOOK_MAX = 900
    GIT_PULL_SESSION = 30  # 30 seconds (git pull --ff-only in auto-pull mode)
    GIT_WORKTREE = 30  # 30 seconds (git worktree add/remove for WorktreeCreate/Remove)
    # Plan 00646 Task 1.3: the whole side classification a `git worktree prune|remove`
    # guard makes (two git calls per repository). It runs on the guard path (20 s chain
    # deadline), so it takes half of it; past it the command is denied as unverified.
    GIT_WORKTREE_SIDE_GUARD = 10
    # Plan 00512: one short git call around a `worktree add` -- the branch
    # pre-check before it, and on failure the three that undo it (remove the
    # worktree, prune its registration, delete its branch).
    GIT_WORKTREE_CLEANUP = GIT_CONTEXT
    # A host at a load average near 70 timed out a 30 s `worktree add`, and the
    # 5 s cleanup calls after it timed out too, leaving a half-populated
    # directory. Both budgets are therefore a base scaled by host load
    # (utils/load_scaling.py) and bounded by these ceilings, which the event
    # budget below is sized for. GIT_WORKTREE and GIT_WORKTREE_CLEANUP stay the
    # idle-host floors.
    GIT_WORKTREE_ADD_MAX = 120
    GIT_WORKTREE_CLEANUP_MAX = 10
    # N922: the ignored-file listing of a worktree-removal check, GIT_CONTEXT scaled by
    # host load up to this ceiling. A timeout still refuses the removal.
    GIT_WORKTREE_LISTING_MAX = 120
    # Plan 00661: before the add, the handler resolves the remote default branch,
    # fetches it and verifies the ref, to seed the new branch from it rather than
    # from local HEAD. The fetch is a network call with its own bound; the whole
    # step runs under ONE deadline (GIT_WORKTREE_SEED_BASE) so the probes cannot
    # add up past it. Past either, the handler falls back to local HEAD.
    GIT_WORKTREE_SEED_FETCH = 15
    GIT_WORKTREE_SEED_BASE = 20
    # The calls made at the cleanup budget. One branch pre-check, then per
    # failed add the undo: lock read, unlock, remove, prune, the second prune
    # after a partial directory is deleted, the branch-held check's worktree
    # list and git-dir read (branch_safety.checked_out_refusal, run at the
    # cleanup budget), branch delete, and the leftover probe's lock read and
    # branch read.
    GIT_WORKTREE_PRECHECK_CALLS = 1
    GIT_WORKTREE_UNDO_CALLS = 10
    # A timed-out add is undone and then retried ONCE, so the event can make
    # two adds and two undos. The event budget below is sized for both.
    GIT_WORKTREE_ADD_ATTEMPTS = 2
    GIT_WORKTREE_CLEANUP_CALLS = (
        GIT_WORKTREE_PRECHECK_CALLS + GIT_WORKTREE_ADD_ATTEMPTS * GIT_WORKTREE_UNDO_CALLS
    )
    # `worktree remove` deletes a whole checkout, so its budget scales with the
    # tree and the host (Plan 00474 N464); bounded so a wedged git still ends.
    GIT_WORKTREE_REMOVE_MAX = 1_200
    # Plan 00558 Task 4.2: the branch-cap verdict before the add -- one
    # for-each-ref, the --merged for-each-ref that splits the pools (Plan
    # 00571), and a worktree list when a deny or a warning names worktrees.
    GIT_BRANCH_CREATION_CALLS = 3
    # Plan 00665 G9b: the stub rule (a leftover agent stub is not open work) runs
    # inside that same verdict. It spends at most GIT_BRANCH_STUB_BUDGET seconds
    # of git, so the verdict can exceed GIT_BRANCH_METADATA_MAX *
    # GIT_BRANCH_CREATION_CALLS by at most this much, which the event margin
    # absorbs; a stub not judged in time stays counted.
    GIT_BRANCH_STUB_BUDGET = 4.0
    # Plan 00558 Task 4.2: the creator record after the add -- three git config
    # writes (creator, created, route).
    GIT_BRANCH_RECORD_CALLS = 3
    # Plan 00474 N623/N624: the branch-cap verdict's git calls and the creator
    # record's config writes run inside the WorktreeCreate event. Each is the
    # GIT_CONTEXT base scaled by host load (utils/load_scaling.py), bounded by
    # this ceiling, which the event budget below is sized for. A creator-record
    # key write also waits for `config.lock` up to GIT_CREATOR_LOCK_WAIT_MAX
    # (from the GIT_CONFIG_LOCK_WAIT base), and its last attempt may then run
    # to the metadata ceiling.
    GIT_BRANCH_METADATA_MAX = 10
    GIT_CREATOR_LOCK_WAIT_MAX = 10
    # Plan 00474 N956: WorktreeRemove's `worktree remove` deletes a whole checkout
    # on the GIT_WORKTREE base scaled by host load, bounded by this ceiling. Its
    # other git calls (worktree list, containment, creator record, merge probe,
    # prune) are metadata calls at GIT_BRANCH_METADATA_MAX. The event budget below
    # is sized for the ceiling plus that many metadata calls.
    GIT_WORKTREE_REMOVE_EVENT_MAX = 120
    GIT_WORKTREE_REMOVE_METADATA_CALLS = 5
    # The touch record runs on the guard path (20 s chain deadline), so its lock
    # wait is a fixed 2 s rather than load scaled.
    GIT_TOUCH_LOCK_WAIT = 2
    # The plan counter is written from PreToolUse handlers (plan allocation), so
    # its config-lock wait is likewise fixed and short.
    GIT_PLAN_COUNTER_LOCK_WAIT = 2
    # Plan 00474 N621: git never retries `.git/config.lock`, and every checkout
    # of a repository (parallel agents) shares the one config file. A config
    # write waits for the lock for a base scaled by host load
    # (utils/load_scaling.py), bounded by the ceiling, polling at the interval.
    GIT_CONFIG_LOCK_WAIT = 5
    GIT_CONFIG_LOCK_WAIT_MAX = 30
    GIT_CONFIG_LOCK_POLL = 0.05
    # A lock this old with no git process running is reported as stale.
    GIT_CONFIG_LOCK_STALE_AGE = 60
    # Plan 00558 Task 4.4: the Stop and SubagentStop branch guard spends at most
    # this many seconds on its own git calls (status, remote containment, ancestry
    # per judged branch); past it the branches left are reported as unjudged and
    # the stop is allowed. Held under CHAIN_DEADLINE_DEFAULT, which also has to
    # cover the inventory pass and every other Stop handler.
    GIT_STOP_GUARD_BUDGET = 8.0
    # GitHub #767: the ceiling host-load scaling may lengthen that budget to. Under
    # CHAIN_DEADLINE_DEFAULT with room left for the inventory and the other Stop
    # handlers, so a loaded host judges more branches without overrunning the chain.
    GIT_STOP_GUARD_BUDGET_MAX = 12.0
    # Plan 00474 N758: the stop guard keeps a branch "in flight" for a live
    # sub-agent only while that agent's transcript moved within this many
    # seconds. A tool call writes nothing to the transcript until it returns, so
    # the bound is the longest foreground Bash call plus a turn around it; an
    # agent silent for longer has died or been killed, and its branch is judged.
    STOP_GUARD_AGENT_SILENCE = BASH_MAX // MILLISECONDS_PER_SECOND + REQUEST_LONG
    # N758: the wall-clock seconds the stop guard spends reading sub-agent
    # transcripts; an agent left unread is not live, so the stop is judged.
    STOP_GUARD_LIVE_AGENT_READ_BUDGET = 2.0
    # Plan 00646 Task 3.1: the most the main-thread stop spends (once an hour) on
    # its informational worktree line. Small, because the whole Stop chain shares
    # one dispatch deadline; past it the line says "partial".
    STOP_WORKTREE_LINE_BUDGET = 1.0
    # GitHub #767: its ceiling under host-load scaling. The line's one `ls-remote`
    # runs inside this budget, so a fixed second left a loaded host's listing of
    # many worktrees with no time for the remote, and the line blamed the remote.
    STOP_WORKTREE_LINE_BUDGET_MAX = 3.0
    # N758: a transcript written up to this many seconds "in the future" is
    # clock skew; further ahead, a strict liveness reading does not trust it.
    TRANSCRIPT_CLOCK_SKEW = 5

    # Plan 00474 N753: one wall-clock bound on every git call of the proof that a
    # `git checkout <commit> -- <paths>` has nothing local to lose. Past it the
    # checkout is denied (fails closed), so a wedged git cannot stall the guard.
    GIT_CHECKOUT_RESTORE_PROOF = GIT_CONTEXT

    # GitHub #405: the `git status --porcelain` that decides whether a worktree
    # removal loses work. A large repository can need longer than GIT_CONTEXT, and
    # a timeout is not a dirty path; the status is retried once with this limit
    # before the removal is refused as "could not be checked".
    GIT_WORKTREE_STATUS_RETRY = 60

    # GitHub #1116: `git switch` in the worktree of a voted delete, for the detach
    # and its undo. It reads the whole index, as the status does, and one that is
    # cut leaves the worktree half way, so it has the long limit at once.
    GIT_WORKTREE_SWITCH = GIT_WORKTREE_STATUS_RETRY

    # A PreToolUse chain is cut at CHAIN_DEADLINE_DEFAULT (20 s). The destructive_git
    # force-removal judge opens ONE git deadline of this length over the whole command:
    # every removal, status (and its retry), ignored-file listing and containment proof
    # shares it, and git is killed when it ends. That leaves the rest of the chain
    # CHAIN_DEADLINE_DEFAULT - this. The status retry gets only what remains; the CLI
    # paths (`branch-sweep --clean --apply`, `worktree-reap`) run under no hook
    # deadline and keep the full GIT_WORKTREE_STATUS_RETRY.
    GIT_FORCE_REMOVAL_JUDGE_BUDGET = 15

    # Plan 00512 (issue #82): WorktreeCreate and WorktreeRemove are not guards.
    # They run git and report a path, and their git call (GIT_WORKTREE) is longer
    # than the guard chain deadline, so a slow `git worktree add` finished after
    # the hook had already answered with no path. These events get their own
    # budget, in three nested layers per event: the handler's worst-case git
    # time < the chain deadline < the client's socket wait. The chain deadline
    # leaves CHAIN_DEADLINE_HANDLER_MARGIN_SECONDS over the handler, the client
    # wait leaves CHAIN_DEADLINE_SOCKET_MARGIN_SECONDS over the chain deadline.
    # Every event absent from these tables keeps CHAIN_DEADLINE_DEFAULT and
    # SOCKET_DISPATCH_ROUNDTRIP. `.claude/init.sh` (`_event_socket_wait`) mirrors
    # EVENT_CLIENT_WAIT because that stdlib-only client cannot import this module;
    # test_event_budgets.py pins the two equal.
    CHAIN_DEADLINE_HANDLER_MARGIN_SECONDS = 5
    EVENT_HANDLER_BUDGET: ClassVar[dict[EventType, int]] = {
        # Every add attempt at its load-scaled ceiling, the pre-check and each
        # attempt's undo at theirs, then the branch-cap verdict and
        # creator-record calls.
        EventType.WORKTREE_CREATE: GIT_WORKTREE_ADD_ATTEMPTS * GIT_WORKTREE_ADD_MAX
        + GIT_WORKTREE_SEED_BASE
        + GIT_WORKTREE_CLEANUP_MAX * GIT_WORKTREE_CLEANUP_CALLS
        + GIT_BRANCH_METADATA_MAX * GIT_BRANCH_CREATION_CALLS
        + (GIT_CREATOR_LOCK_WAIT_MAX + GIT_BRANCH_METADATA_MAX) * GIT_BRANCH_RECORD_CALLS,
        # The removal at its load-scaled ceiling, then the metadata calls.
        EventType.WORKTREE_REMOVE: GIT_WORKTREE_REMOVE_EVENT_MAX
        + GIT_WORKTREE_REMOVE_METADATA_CALLS * GIT_BRANCH_METADATA_MAX,
    }
    EVENT_CHAIN_DEADLINE: ClassVar[dict[EventType, int]] = {
        EventType.WORKTREE_CREATE: EVENT_HANDLER_BUDGET[EventType.WORKTREE_CREATE]
        + CHAIN_DEADLINE_HANDLER_MARGIN_SECONDS,
        EventType.WORKTREE_REMOVE: EVENT_HANDLER_BUDGET[EventType.WORKTREE_REMOVE]
        + CHAIN_DEADLINE_HANDLER_MARGIN_SECONDS,
    }
    EVENT_CLIENT_WAIT: ClassVar[dict[EventType, int]] = {
        EventType.WORKTREE_CREATE: EVENT_CHAIN_DEADLINE[EventType.WORKTREE_CREATE]
        + CHAIN_DEADLINE_SOCKET_MARGIN_SECONDS,
        EventType.WORKTREE_REMOVE: EVENT_CHAIN_DEADLINE[EventType.WORKTREE_REMOVE]
        + CHAIN_DEADLINE_SOCKET_MARGIN_SECONDS,
    }
    # 30 seconds (CLAUDE.md auto-commit). Deliberately generous rather than
    # tight: a commit runs the repo's pre-commit hooks, and subprocess kills the
    # child when a timeout expires — killing git mid-commit is itself how
    # .git/index.lock gets orphaned. Long enough for a hook-running commit to
    # finish, short enough that a wedged git cannot hang daemon startup forever.
    GIT_COMMIT = 30
    # 120 seconds (branch-safety proof engine: `cherry`, `rev-list --objects`,
    # `ls-tree -r`). These are OBJECT WALKS, not context reads — a patch-id per
    # commit, or every tree and blob reachable from a ref — so their cost scales
    # with repository size, not with anything a hook budget models. Before Plan
    # 00246 centralised git spawning they ran UNBOUNDED; inheriting GIT_CONTEXT's
    # five seconds broke `delete-branch` on any large repo (Plan 00248 F1).
    # Bounded rather than unbounded, so a wedged git still cannot hang the CLI
    # forever, but generous enough that repository size alone never trips it.
    GIT_BRANCH_SAFETY = 120
    # 30 seconds (the one `git ls-remote <remote>` that `branch-sweep` and
    # `delete-branch` make to learn what the remote holds outside the refs the
    # clone fetches). A NETWORK call, so the hook-path GIT_CONTEXT five seconds
    # would time out on ordinary latency; bounded so a dead remote cannot hang
    # the CLI. A timeout is reported and never counts as proof.
    GIT_LS_REMOTE = 30
    # 5 seconds (the ONE `git ls-remote` a hook-time worktree check makes for every
    # worktree it judges). A hook is bound by a time budget, so a slow or dead remote
    # is given up on quickly: the check then proves nothing and says the remote was
    # unread, rather than spending the budget on a listing.
    GIT_HOOK_LS_REMOTE = 5
    # Issue #485: the remote-delete proof's one shared `git ls-remote` (branch tips,
    # the refs that proved them, and the default when a branch was judged unmerged)
    # runs on the GIT_CONTEXT base scaled by host load. This ceiling bounds each
    # 500-name chunk's listing, not the whole listing (a larger set runs several
    # chunks), so the proof times the listing and gives the ancestry probe only the
    # CHAIN_DEADLINE_DEFAULT that remains. A timeout is a failure: it confirms
    # nothing, and an unmerged branch then gets the last-fetch caveat.
    GIT_REMOTE_PROOF_LISTING_MAX = 10
    # 300 seconds (`git worktree remove` from `worktree-reap --reap`). Unlike
    # the metadata calls GIT_CONTEXT is sized for, this DELETES the whole tree,
    # and an agent worktree carries its own venv, so the runtime scales with the
    # tree. Killed at GIT_CONTEXT's five seconds it leaves a half-deleted,
    # `prunable` worktree that git then refuses to remove (Plan 00474 N464).
    GIT_WORKTREE_REMOVE = 300
    # 10 seconds (privileged setup/teardown subprocesses in tests: `mount`,
    # `umount`, `chattr`). Local kernel calls; bounded so a wedged mount cannot
    # hang the suite.
    TEST_PRIVILEGED_SETUP = 10
    VALIDATION_CHECK = 5  # 5 seconds (installation validation subprocess)
    INSTALL_IMPORT_CHECK = 60  # 60 seconds (first import from a fresh venv, slow under load)
    VERSION_CHECK = 5  # 5 seconds (git ls-remote for version check)
    # 10 seconds (`ps -eo ...` for the background harvester). A local process
    # table read returns in milliseconds; the ceiling exists so a wedged `ps` on
    # a loaded box cannot hang the hourly harvest tick rather than to model any
    # expected duration.
    PROCESS_SAMPLE = 10
    # 30 seconds (`gh run list` for CI state). This one reaches the NETWORK,
    # where slow is the normal weather rather than a fault, so it is the most
    # generous of the short bounds — but bounded, because an unbounded network
    # call in a CLI command is a hang with no error to read.
    GH_API_QUERY = 30
    # 30 seconds (waiting for a protected-file index build to finish, in tests
    # and at shutdown). A build is one `git ls-files`; the ceiling only stops a
    # wedged git holding the caller.
    INDEX_BUILD_WAIT = 30
    # 120 seconds (each `git ls-files` of a protected-file index build). The build
    # runs in a background thread, never on a hook call, so it is not held to the
    # 5 second GIT_CONTEXT bound; on a large working copy the `--ignored` listing
    # alone takes 3 to 7 seconds, and more while hooks run beside it. A build that
    # inherited GIT_CONTEXT timed out every time and the daemon never had an index.
    INDEX_BUILD_GIT = 120
    # Plan 00474 N622: each of these calls treats a timeout as a hard failure with
    # no retry, so it runs on its base above scaled by host load (or repository
    # size) and bounded by a ceiling its own caller can afford. None runs inside a
    # pinned event budget: the auto-commit is daemon startup, park/keep are CLI
    # commands, the safety walks are CLI or daemon work, the index build is a
    # background thread.
    GIT_COMMIT_MAX = 120
    GIT_FETCH_SESSION_MAX = 120
    GIT_BRANCH_SAFETY_MAX = 480
    INDEX_BUILD_GIT_MAX = 480

    # QA runner timeouts (seconds)
    QA_TEST_TIMEOUT = 120  # 2 minutes (mypy, individual tool checks)
    QA_LONG_TIMEOUT = 300  # 5 minutes (pytest, full test suite)

    # Process management timeouts (seconds)
    PROCESS_KILL_WAIT = 2  # 2 seconds (wait for SIGTERM before SIGKILL)
    PROCESS_DEATH_WAIT = 5  # 5 seconds (wait for a signalled process to exit)

    # Daemon startup polling (Plan 00100 Task 0.2)
    DAEMON_PID_POLL_INTERVAL_SEC = 0.1  # 100ms between PID-file checks
    # How long `cmd_start` waits on the daemon it launched (Plan 00466 N202):
    # it is given up on once it has made no progress for the stall window,
    # and in any case at the budget, which is wall-clock time however long a
    # probe takes. A hook never waits on this: init.sh launches `start` in
    # the background and stops at HOOK_START_DEADLINE_SEC below (review 8,
    # R8-1), because this budget, the start lock waits and the interpreter
    # together outlast REGISTERED_HOOK_TIMEOUT.
    DAEMON_START_STALL_SEC = 10.0
    DAEMON_START_BUDGET_SEC = 30.0
    # Headroom a hook that starts the daemon keeps under
    # REGISTERED_HOOK_TIMEOUT, for the interpreters it runs and writing its
    # answer (seconds).
    HOOK_START_MARGIN_SEC = 5
    # How far into a hook (seconds from its own start) init.sh waits for a
    # daemon it is starting before it denies "the daemon is starting; retry"
    # (review 8, R8-1). After it can come the one helper run a hook makes,
    # which may wait FILE_LOCK for the start lock, and the request the
    # daemon then answers, then the margin. Twin of init.sh's
    # _HOOKS_DAEMON_START_DEADLINE.
    HOOK_START_DEADLINE_SEC = int(
        REGISTERED_HOOK_TIMEOUT - SOCKET_DISPATCH_ROUNDTRIP - FILE_LOCK - HOOK_START_MARGIN_SEC
    )
    DAEMON_RESTART_VERIFY_TIMEOUT_SEC = 15  # Overall restart verification ceiling

    # Live-daemon socket-liveness probe (Plan 00127). Connect-timeout for
    # probing whether an existing Unix socket is owned by a live daemon before
    # unlinking it. Fast: a local AF_UNIX connect is sub-millisecond when a
    # listener is present; 0.5s tolerates a momentarily-busy accept queue
    # without stalling start. A live-but-slower-than-this daemon is treated as
    # unhealthy and replaced (Decision 1 fail-fast trade-off).
    SOCKET_LIVENESS_PROBE_SEC = 0.5
