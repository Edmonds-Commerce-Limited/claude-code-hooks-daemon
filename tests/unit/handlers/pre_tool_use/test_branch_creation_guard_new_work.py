"""Over the open cap, starting new work is refused (Plan 00656 R3).

Only a new Agent/Task dispatch and a new plan (``mkplan.bash``) are judged here;
every other tool call passes, and under the cap nothing is refused.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.ladder_repo import add_open_branches, git, init_repo

from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    BranchParkedConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
    runs_new_plan,
)

# New work is refused at cap + creation_grace (11 open here), as a branch creation is (#763).
CONFIG = BranchesConfig(wip=BranchWipConfig(cap=10, creation_grace=1, count_remote=False))
DISPATCH: dict[str, Any] = {
    "session_id": "s1",
    "tool_name": "Agent",
    "tool_input": {"prompt": "do work", "subagent_type": "general-purpose"},
}
NEW_PLAN: dict[str, Any] = {
    "session_id": "s1",
    "tool_name": "Bash",
    "tool_input": {"command": 'CLAUDE/Plan/mkplan.bash "new-thing"'},
}
JOURNAL: dict[str, Any] = {
    "session_id": "s1",
    "tool_name": "Bash",
    "tool_input": {"command": "CLAUDE/Plan/mkplan.bash --journal 00656 note"},
}
OTHER: dict[str, Any] = {"session_id": "s1", "tool_name": "Read", "tool_input": {"file_path": "/x"}}


def _handler(tmp_path: Path, open_count: int) -> BranchCreationGuardHandler:
    root = init_repo(tmp_path)
    add_open_branches(root, open_count)
    handler = BranchCreationGuardHandler()
    handler._branches = CONFIG
    handler._project_root_override = root
    return handler


def _with_cwd(hook_input: dict[str, Any], handler: BranchCreationGuardHandler) -> dict[str, Any]:
    return {**hook_input, "cwd": str(handler._project_root_override)}


class TestNewWorkOverTheCap:
    def test_a_dispatch_over_the_cap_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(DISPATCH, handler)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert "new work" in (result.reason or "")

    def test_a_new_plan_over_the_cap_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(NEW_PLAN, handler)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_at_the_cap_a_dispatch_passes(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 10)
        hook_input = _with_cwd(DISPATCH, handler)
        assert not handler.matches(hook_input) or (
            handler.handle(hook_input).decision == Decision.ALLOW
        )

    def test_a_read_only_dispatch_over_the_cap_is_not_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(
            {**DISPATCH, "tool_input": {"prompt": "look", "subagent_type": "claude-code-guide"}},
            handler,
        )
        assert handler.matches(hook_input) is False

    def test_an_isolated_read_only_dispatch_over_the_cap_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        tool_input = {"prompt": "x", "subagent_type": "Explore", "isolation": "worktree"}
        hook_input = _with_cwd({**DISPATCH, "tool_input": tool_input}, handler)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_a_journal_entry_is_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        assert handler.matches(_with_cwd(JOURNAL, handler)) is False

    def test_any_other_tool_call_is_not_judged(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        assert handler.matches(_with_cwd(OTHER, handler)) is False


def _define_agent(handler: BranchCreationGuardHandler, name: str, tools: str) -> None:
    root = handler._project_root_override
    assert root is not None
    folder = root / ".claude" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text(f"---\nname: {name}\ntools: {tools}\n---\nbody\n")


def _dispatch_of(handler: BranchCreationGuardHandler, kind: str, **extra: str) -> dict[str, Any]:
    tool_input = {"prompt": "review it", "subagent_type": kind, **extra}
    return _with_cwd({**DISPATCH, "tool_input": tool_input}, handler)


class TestPoolReducersAreNeverCapped:
    """An action that can only reduce the open pool is not refused by the cap (#780)."""

    def test_a_reviewer_with_bash_and_no_isolation_is_not_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "code-reviewer", "Read, Glob, Grep, Bash")
        assert handler.matches(_dispatch_of(handler, "code-reviewer")) is False

    def test_a_writing_agent_with_no_isolation_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "implementer", "Read, Edit, Write, Bash")
        hook_input = _dispatch_of(handler, "implementer")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_an_isolated_reader_dispatch_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "code-reviewer", "Read, Glob, Grep, Bash")
        hook_input = _dispatch_of(handler, "code-reviewer", isolation="worktree")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_a_readers_own_branch_creating_command_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 13)  # past the cap plus its creation grace
        _define_agent(handler, "code-reviewer", "Read, Glob, Grep, Bash")
        assert handler.matches(_dispatch_of(handler, "code-reviewer")) is False
        command = _with_cwd(
            {
                "session_id": "s1",
                "tool_name": "Bash",
                "tool_input": {"command": "git switch -c reviewer-side-branch"},
            },
            handler,
        )
        assert handler.matches(command) is True
        assert handler.handle(command).decision == Decision.DENY


def _record_release(handler: BranchCreationGuardHandler, state: str) -> None:
    root = handler._project_root_override
    assert root is not None
    (root / "untracked").mkdir(exist_ok=True)
    (root / "untracked" / "release-state.json").write_text(state, encoding="utf-8")


class TestAnAuthorisedReleaseIsNeverCappedOnItsDispatches:
    """#780: the release that would relieve the pool must dispatch its own agents."""

    def test_with_no_release_recorded_a_writing_dispatch_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(DISPATCH, handler)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_with_a_release_recorded_a_writing_dispatch_passes(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, '{"version": "9.9.9", "last_completed_step": "8a"}')
        assert handler.matches(_with_cwd(DISPATCH, handler)) is False

    def test_with_a_release_recorded_an_isolated_dispatch_is_still_refused(
        self, tmp_path: Path
    ) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, '{"version": "9.9.9"}')
        hook_input = _dispatch_of(handler, "general-purpose", isolation="worktree")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_an_unreadable_release_state_exempts_nothing(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, "{nope")
        assert handler.matches(_with_cwd(DISPATCH, handler)) is True

    def test_a_new_plan_is_still_refused_during_a_release(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, '{"version": "9.9.9"}')
        assert handler.matches(_with_cwd(NEW_PLAN, handler)) is True


def _bash(command: str) -> dict[str, Any]:
    return {"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": command}}


class TestOnlyRunningTheHelperIsNewWork:
    """#1058: the helper's file name in a message or argument is not a run of the helper.

    At the cap a commit whose message names the helper was refused, so the plan records
    whose pull request would free a slot could not be committed: a deadlock.
    """

    def test_a_commit_message_naming_the_helper_is_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        command = (
            "git add -- CLAUDE/Plan/00221-x/PLAN.md && git commit -m 'Plan 00221: records' "
            "-m 'made with CLAUDE/Plan/mkplan.bash' -- CLAUDE/Plan/00221-x/PLAN.md && git push"
        )
        assert not _is_refused(handler, _bash(command))

    def test_the_same_commit_inside_bash_c_is_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        command = (
            'bash -c \'set -euo pipefail; cd /workspace && git commit -m "subject" '
            '-m "body naming mkplan.bash" -- PLAN.md && git push\''
        )
        assert not _is_refused(handler, _bash(command))

    def test_a_wrapped_commit_naming_the_helper_is_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        for command in (
            "timeout 28 git commit -m 'made with CLAUDE/Plan/mkplan.bash' -- PLAN.md",
            "sudo git commit -m 'made with CLAUDE/Plan/mkplan.bash' -- PLAN.md",
            "git commit -m \"$(printf '%s' 'made with CLAUDE/Plan/mkplan.bash')\" -- PLAN.md",
        ):
            assert not _is_refused(handler, _bash(command)), command

    def test_a_run_inside_a_substitution_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        assert _is_refused(handler, _bash('echo "$(CLAUDE/Plan/mkplan.bash new-thing)"'))

    def test_a_message_body_naming_the_helper_is_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        command = "printf '%s\\n' 'run CLAUDE/Plan/mkplan.bash next' | teamchat reply '$x'"
        assert not _is_refused(handler, _bash(command))

    def test_the_helper_s_help_is_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        for flag in ("--help", "-h"):
            command = f"CLAUDE/Plan/mkplan.bash {flag} 2>&1 | grep usage | awk '{{print $1}}'"
            assert not _is_refused(handler, _bash(command)), flag

    def test_a_real_run_is_still_refused_at_the_cap(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        assert _is_refused(handler, _bash('CLAUDE/Plan/mkplan.bash "new-thing"'))

    def test_a_real_run_after_cd_env_or_in_bash_c_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        for command in (
            'cd /workspace && CLAUDE/Plan/mkplan.bash "new-thing"',
            'env FOO=1 ./CLAUDE/Plan/mkplan.bash "new-thing"',
            "bash -c 'set -euo pipefail; CLAUDE/Plan/mkplan.bash new-thing'",
            'bash CLAUDE/Plan/mkplan.bash "new-thing"',
            'git status && CLAUDE/Plan/mkplan.bash "new-thing"',
        ):
            assert _is_refused(handler, _bash(command)), command

    def test_every_other_route_to_running_it_is_still_refused(self, tmp_path: Path) -> None:
        """A review found these run the helper; an unknown route must fail closed."""
        handler = _handler(tmp_path, 11)
        for command in (
            "bash -o pipefail CLAUDE/Plan/mkplan.bash p",
            "bash -O extglob CLAUDE/Plan/mkplan.bash p",
            "source CLAUDE/Plan/mkplan.bash p",
            ". CLAUDE/Plan/mkplan.bash p",
            "echo p | xargs CLAUDE/Plan/mkplan.bash",
            "echo p | xargs -I{} CLAUDE/Plan/mkplan.bash {}",
            "find . -maxdepth 0 -exec CLAUDE/Plan/mkplan.bash p \\;",
            "find . -maxdepth 0 -execdir mkplan.bash p \\;",
            "echo 'CLAUDE/Plan/mkplan.bash p' | bash",
            "printf '%s' 'CLAUDE/Plan/mkplan.bash p' | sh",
            "bash < CLAUDE/Plan/mkplan.bash",
            "env -S 'CLAUDE/Plan/mkplan.bash p'",
            "watch -n1 CLAUDE/Plan/mkplan.bash p",
            "parallel CLAUDE/Plan/mkplan.bash ::: p",
            "git -c alias.x='!CLAUDE/Plan/mkplan.bash p' x",
            "sh -c '\"$0\" p' CLAUDE/Plan/mkplan.bash",
            "awk 'BEGIN{system(\"CLAUDE/Plan/mkplan.bash p\")}'",
        ):
            assert _is_refused(handler, _bash(command)), command

    def test_a_program_handed_to_git_gh_or_a_searcher_is_still_refused(
        self, tmp_path: Path
    ) -> None:
        """Round 2 of the review: a mention is harmless only in a known text position."""
        handler = _handler(tmp_path, 11)
        helper = "CLAUDE/Plan/mkplan.bash"
        for command in (
            f"git -c core.pager={helper} log",
            f"git -c core.sshCommand={helper} fetch",
            f"git -c core.editor={helper} commit",
            f"git rebase --exec {helper} main",
            f"git bisect run {helper} p",
            f"git submodule foreach {helper} p",
            f"git difftool -x {helper} HEAD",
            f"GIT_EDITOR={helper} git commit",
            f"PAGER={helper} git log",
            f"rg --pre {helper} x .",
            f"rg --pre={helper} x .",
            f"ugrep --filter='*:{helper}' x .",
            f"gh alias set --shell x '{helper} p'",
            f"cat {helper} | sh -s p",
            f"echo '{helper} p' | tee f && bash f",
        ):
            assert _is_refused(handler, _bash(command)), command

    @pytest.mark.parametrize(
        "command",
        [
            "git diff abc1234 HEAD -- docs/a.md HELPER",
            "git status --short && git ls-files | awk '/mkplan.bash/ {print}'",
            "git ls-files | awk -F/ '$NF == \"mkplan.bash\" || /x/ {n++} END {print n}'",
            "git diff --numstat abc1234 def5678 -- HELPER; git ls-files | grep mkplan.bash",
            "git ls-files '*mkplan.bash'",
            "git -C /repo diff --stat main...HEAD -- HELPER",
            "git show HEAD:HELPER | awk 'NR<40'",
            "git log --oneline -5 -- HELPER",
            "git blame HELPER",
            "git grep -n lock -- HELPER",
            "git add HELPER && git commit -m 'x' -- HELPER",
            "bash -n HELPER",
            "shellcheck -x HELPER",
            "diff HELPER other.bash",
            "sha256sum HELPER",
            "[[ -x HELPER ]] && echo there",
            'n=$(git diff --stat -- HELPER | wc -l) && echo "$n"',
        ],
    )
    def test_reading_reviewing_and_staging_the_helper_is_not_new_work(self, command: str) -> None:
        """At a full pool a change to the helper itself is still reviewed and landed."""
        assert not runs_new_plan(command.replace("HELPER", "CLAUDE/Plan/mkplan.bash"))

    @pytest.mark.parametrize(
        "command",
        [
            "git diff abc1234 HEAD -- HELPER && HELPER p",
            "git show HEAD:HELPER | bash -s p",
            "git show HEAD:HELPER > f && bash f p",
            "git -c diff.external=HELPER diff",
            "git -c core.pager=HELPER diff -- docs",
            "git grep --open-files-in-pager=HELPER x",
            "git grep -OHELPER x",
            'git log --format=%H | awk \'{print "HELPER p" | "sh"}\'',
            "awk 'BEGIN{\"HELPER p\" | getline x}'",
            'awk \'BEGIN{print "HELPER p" |& "sh"}\'',
            "awk -v c='HELPER p' 'BEGIN{system(c)}'",
            "awk -v c='HELPER p' -f run.awk",
            "sort --compress-program=HELPER big",
            "bash -n other.bash; bash HELPER p",
            "bash -n -c 'x' && HELPER p",
            "bash +n HELPER p",
            "f=$(git ls-files '*mkplan.bash') && $f p",
            'f=$(ls HELPER); "$f" p',
            "f=`ls HELPER`; ${f} p",
            "$(git ls-files '*mkplan.bash') p",
            "f=$(ls HELPER) && timeout 5 $f p",
            'for f in HELPER; do timeout -k 5 60 "./$f" p; done',
            'f=$(ls HELPER) && nice "$f" p',
            '"$(ls HELPER)" p',
            "git ls-files '*mkplan.bash' | while read -r f; do $f p; done",
            "for f in HELPER; do ./$f p; done",
            "for f in $(git ls-files '*mkplan.bash'); do \"$f\" p; done",
        ],
    )
    def test_a_run_beside_or_through_a_reader_is_still_new_work(self, command: str) -> None:
        assert runs_new_plan(command.replace("HELPER", "CLAUDE/Plan/mkplan.bash"))

    def test_an_exempt_flag_counts_only_where_the_helper_reads_it(self, tmp_path: Path) -> None:
        """The helper reads -h/--help only as its sole argument, --journal only as its first."""
        handler = _handler(tmp_path, 11)
        for command in (
            "CLAUDE/Plan/mkplan.bash p --title -h",
            "CLAUDE/Plan/mkplan.bash p --help",
            "CLAUDE/Plan/mkplan.bash p --journal",
        ):
            assert _is_refused(handler, _bash(command)), command

    def test_a_journal_run_after_cd_is_still_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        command = "cd /workspace && CLAUDE/Plan/mkplan.bash --journal 00656 note"
        assert not _is_refused(handler, _bash(command))


class TestTheDenyNamesTheReadOnlyRoute:
    """#780: a diagnosis at the cap is told which dispatches still pass."""

    def test_the_deny_names_the_read_only_dispatches_that_pass(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(DISPATCH, handler)
        assert handler.matches(hook_input) is True
        reason = handler.handle(hook_input).reason or ""
        assert "claude-code-guide" in reason
        assert "Read, Glob, Grep, WebFetch, WebSearch and Bash" in reason
        assert "isolation" in reason


def _handler_with(tmp_path: Path, open_count: int, config: BranchesConfig) -> Any:
    handler = _handler(tmp_path, open_count)
    handler._branches = config
    return handler


def _is_refused(handler: BranchCreationGuardHandler, hook_input: dict[str, Any]) -> bool:
    hook_input = _with_cwd(hook_input, handler)
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


class TestTheGraceBoundary:
    """With cap 10 and grace 2, new work is refused at 12 open and not at 11 (#763)."""

    CONFIG_G2 = BranchesConfig(wip=BranchWipConfig(cap=10, creation_grace=2, count_remote=False))

    def test_eleven_open_is_not_refused(self, tmp_path: Path) -> None:
        handler = _handler_with(tmp_path, 11, self.CONFIG_G2)
        assert not _is_refused(handler, DISPATCH)
        assert not _is_refused(handler, NEW_PLAN)

    def test_twelve_open_is_refused(self, tmp_path: Path) -> None:
        handler = _handler_with(tmp_path, 12, self.CONFIG_G2)
        assert _is_refused(handler, DISPATCH)
        assert _is_refused(handler, NEW_PLAN)


class TestNewWorkIsJudgedByTheOpenPoolAlone:
    """Only the open pool refuses a dispatch or a plan; a branch creation has more reasons."""

    def test_a_full_parked_pool_does_not_refuse_new_work(self, tmp_path: Path) -> None:
        config = BranchesConfig(
            wip=BranchWipConfig(cap=10, creation_grace=1, count_remote=False),
            parked=BranchParkedConfig(cap=1),
        )
        handler = _handler_with(tmp_path, 0, config)
        root = handler._project_root_override
        assert root is not None
        message = "park\n\nParked-Reason: waiting\nParked-By: t\n"
        tree = git(root, "rev-parse", "main^{tree}")
        for name in ("held", "held2"):
            work = git(root, "commit-tree", tree, "-p", "main", "-m", f"work {name}")
            parked = git(root, "commit-tree", tree, "-p", work, "-m", message)
            git(root, "update-ref", f"refs/heads/{name}", parked)
        assert not _is_refused(handler, DISPATCH)
        assert not _is_refused(handler, NEW_PLAN)

    def test_warn_mode_over_the_cap_does_not_refuse_new_work(self, tmp_path: Path) -> None:
        config = BranchesConfig(
            wip=BranchWipConfig(cap=10, creation_grace=1, mode="warn", count_remote=False)
        )
        handler = _handler_with(tmp_path, 14, config)
        assert not _is_refused(handler, DISPATCH)
        assert not _is_refused(handler, NEW_PLAN)

    def test_an_unreadable_pool_refuses_nothing(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 14)
        with patch(
            "claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard"
            ".new_work_verdict",
            side_effect=RuntimeError("git failed"),
        ):
            assert not _is_refused(handler, DISPATCH)
            assert not _is_refused(handler, NEW_PLAN)
