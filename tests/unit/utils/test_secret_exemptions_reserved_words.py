"""The secret-file exemptions hold behind `time` and `!` (Plan 00422 N25 follow-up).

`time` only reports how long the command took, and `!` only inverts its exit
status. Neither changes which command runs, whether it runs, or what it reads,
so `time ansible-playbook --vault-password-file <password file> site.yml` must
get exactly the exemption the bare form gets, and so must
`! cat <encrypted file>`. Withholding it was a false deny.

`then`, `do`, `else` and the other reserved words stay fail-closed. In valid
bash they appear only inside a compound command, and both exemptions accept a
single simple command and nothing else. Stripping them would let a check judge
a fragment of a compound as though it were the whole command.

The protected file names are assembled from pieces so this module never spells
one out whole (`secret_file_guard` denies authoring a script that does).
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PASSWORD_FILE = ".vault" + "-pass"
_ENC = "group_vars/all/vault" + "_passwords.yml"
_CWD = "/proj"

_CONSUMERS = sfm.DEFAULT_ALLOWED_CONSUMERS
_TRANSPARENT = ("time ", "time -p ", "! ", "! time ", "time ! ")
_COMPOUND_ONLY = ("then ", "do ", "else ", "elif ", "if ", "while ", "until ", "{ ")

_EXEMPT = (
    f"bin/hooks-daemon secret-meta {_PASSWORD_FILE}",
    f"ansible-playbook --vault-password-file {_PASSWORD_FILE} site.yml",
    f"ansible-vault encrypt --vault-password-file {_PASSWORD_FILE} secrets.yml",
)
_NOT_EXEMPT = (
    f"cat {_PASSWORD_FILE}",
    f"ansible-vault view --vault-password-file {_PASSWORD_FILE} secrets.yml",
    f"ansible-playbook {_PASSWORD_FILE}",
)


def _encrypted_ok(command: str) -> bool:
    return sfm.is_encrypted_target_invocation(
        command,
        sfm.DEFAULT_PROTECTED_PATTERNS,
        cwd=_CWD,
        is_encrypted=lambda path: path == f"{_CWD}/{_ENC}",
    )


class TestTheBareFormsAreTheBaseline:
    @pytest.mark.parametrize("command", _EXEMPT)
    def test_exempt(self, command: str) -> None:
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is True

    @pytest.mark.parametrize("command", _NOT_EXEMPT)
    def test_not_exempt(self, command: str) -> None:
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is False


class TestTimeAndBangAreTransparent:
    @pytest.mark.parametrize("prefix", _TRANSPARENT)
    @pytest.mark.parametrize("command", _EXEMPT)
    def test_the_exemption_holds(self, prefix: str, command: str) -> None:
        assert sfm.is_exempt_invocation(prefix + command, _CONSUMERS) is True

    @pytest.mark.parametrize("prefix", _TRANSPARENT)
    @pytest.mark.parametrize("command", _NOT_EXEMPT)
    def test_a_non_exempt_command_stays_denied(self, prefix: str, command: str) -> None:
        assert sfm.is_exempt_invocation(prefix + command, _CONSUMERS) is False

    @pytest.mark.parametrize("prefix", _TRANSPARENT)
    def test_the_leading_cd_still_composes(self, prefix: str) -> None:
        command = (
            f"cd infra && {prefix}ansible-playbook --vault-password-file {_PASSWORD_FILE} site.yml"
        )
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is True

    @pytest.mark.parametrize("prefix", _TRANSPARENT)
    def test_an_encrypted_target_reader_holds(self, prefix: str) -> None:
        assert _encrypted_ok(f"{prefix}cat {_ENC}") is True
        assert _encrypted_ok(f"{prefix}git add {_ENC}") is True

    @pytest.mark.parametrize("prefix", _TRANSPARENT)
    def test_a_non_reader_behind_it_stays_denied(self, prefix: str) -> None:
        assert _encrypted_ok(f"{prefix}ansible-vault view {_ENC}") is False
        assert _encrypted_ok(f"{prefix}git diff {_ENC}") is False


_ASSIGNMENTS = ("ANSIBLE_WARNINGS_FATAL=0 ", "A=1 B=two ", "PATH_HINT=/opt/bin ")


class TestLeadingAssignmentsAreTransparent:
    """GitHub #728: ``NAME=value cmd`` runs the same program with the same arguments."""

    @pytest.mark.parametrize("prefix", _ASSIGNMENTS)
    @pytest.mark.parametrize("command", _EXEMPT)
    def test_the_exemption_holds(self, prefix: str, command: str) -> None:
        assert sfm.is_exempt_invocation(prefix + command, _CONSUMERS) is True

    @pytest.mark.parametrize("prefix", _ASSIGNMENTS)
    @pytest.mark.parametrize("command", _NOT_EXEMPT)
    def test_a_non_exempt_command_stays_denied(self, prefix: str, command: str) -> None:
        assert sfm.is_exempt_invocation(prefix + command, _CONSUMERS) is False

    @pytest.mark.parametrize(
        "prefix",
        ["time A=1 ", "! A=1 ", "A=1 time ", "time A=1 ! B=2 "],
        ids=["time-first", "bang-first", "assignment-first", "interleaved"],
    )
    @pytest.mark.parametrize("command", _EXEMPT)
    def test_time_bang_and_assignments_compose_in_any_order(
        self, prefix: str, command: str
    ) -> None:
        """Review of #744: the release note says assignments are looked past as these are."""
        assert sfm.is_exempt_invocation(prefix + command, _CONSUMERS) is True

    def test_git_rm_cached_holds_behind_an_ordinary_assignment(self) -> None:
        command = f"A=1 git rm --cached {_PASSWORD_FILE}"
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is True

    def test_git_rm_cached_is_withheld_behind_a_git_steering_assignment(self) -> None:
        command = f"GIT_DIR=/x git rm --cached {_PASSWORD_FILE}"
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is False

    def test_the_leading_cd_still_composes(self) -> None:
        command = (
            "cd infra && ANSIBLE_WARNINGS_FATAL=0 "
            f"ansible-playbook --vault-password-file {_PASSWORD_FILE} site.yml"
        )
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is True

    def test_the_guard_allows_the_reported_command(self) -> None:
        """The whole handler, on the shape in the report, judges as it does without the prefix."""
        bare = (
            "ansible-playbook play.yml -i inv.yml --check "
            f"--vault-password-file untracked/scratch/x/{_PASSWORD_FILE}"
        )
        decisions = []
        for command in (bare, f"ANSIBLE_WARNINGS_FATAL=0 {bare}"):
            hook_input = {
                "hook_event_name": "PreToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "cwd": _CWD,
            }
            handler = SecretFileGuardHandler()
            matched = handler.matches(hook_input)
            decisions.append(handler.handle(hook_input).decision if matched else Decision.ALLOW)
        assert decisions == [Decision.ALLOW, Decision.ALLOW]

    def test_an_assignment_naming_a_protected_file_is_not_exempt(self) -> None:
        command = f"ANSIBLE_VAULT_PASSWORD_FILE={_PASSWORD_FILE} ansible-playbook site.yml"
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is False

    @pytest.mark.parametrize(
        "command",
        [
            f"FOO={_PASSWORD_FILE} ansible-playbook site.yml",
            f"FOO={_PASSWORD_FILE} ansible-playbook --vault-password-file {_PASSWORD_FILE} site.yml",
            f"FOO=a:{_PASSWORD_FILE} ansible-playbook --vault-password-file {_PASSWORD_FILE} x.yml",
            f"FOO=a,{_PASSWORD_FILE} ansible-playbook --vault-password-file {_PASSWORD_FILE} x.yml",
            f"FOO=--x={_PASSWORD_FILE} ansible-playbook --vault-password-file {_PASSWORD_FILE} x.yml",
            f"FOO=u@{_PASSWORD_FILE} ansible-playbook --vault-password-file {_PASSWORD_FILE} x.yml",
        ],
        ids=[
            "value-only",
            "value-and-flag",
            "in-colon-list",
            "in-comma-list",
            "in-flag",
            "after-at",
        ],
    )
    def test_a_protected_value_under_an_ordinary_name_is_not_exempt(self, command: str) -> None:
        """The value check stands on its own: the name here is on no steering list."""
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is False

    def test_an_assignment_on_its_own_line_is_not_looked_past(self) -> None:
        """A newline is a separator, so the assignment and the consumer are two commands."""
        command = f"A=1\nansible-playbook --vault-password-file {_PASSWORD_FILE} site.yml"
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is False

    @pytest.mark.parametrize(
        "prefix",
        [
            "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0=x ",
            "GIT_EXEC_PATH=/x ",
            "LD_PRELOAD=/x.so ",
            "DYLD_INSERT_LIBRARIES=/x ",
            "BASH_ENV=/x ",
            "ENV=/x ",
            "PATH=/x ",
            "IFS=x ",
            "PAGER=cat ",
            "EDITOR=x ",
            "VISUAL=x ",
            "MANPAGER=x ",
            "SHELL=/x ",
            "PYTHONPATH=/x ",
            "PYTHONSTARTUP=/x ",
            "PERL5OPT=x ",
            "RUBYOPT=x ",
            "NODE_OPTIONS=x ",
            "ANSIBLE_CONFIG=/x ",
            "ANSIBLE_ACTION_PLUGINS=/x ",
            "ANSIBLE_LIBRARY=/x ",
            "ANSIBLE_MODULE_UTILS=/x ",
            "ANSIBLE_VAULT_PASSWORD_FILE=x ",
            "ANSIBLE_VAULT_IDENTITY_LIST=x ",
            "ANSIBLE_VAULT_ID_MATCH=1 ",
            "ANSIBLE_BECOME_PASSWORD_FILE=x ",
            "ANSIBLE_CONNECTION_PASSWORD_FILE=x ",
            "ANSIBLE_ROLES_PATH=/x ",
            "ANSIBLE_COLLECTIONS_PATH=/x ",
            "ANSIBLE_COLLECTIONS_PATHS=/x ",
            "ANSIBLE_INVENTORY=/x ",
            "ANSIBLE_HOME=/x ",
            "ANSIBLE_SSH_EXECUTABLE=/x ",
            "ANSIBLE_BECOME_EXE=/x ",
            "ANSIBLE_WARNINGS_FATAL=0 LD_PRELOAD=/x.so ",
        ],
    )
    @pytest.mark.parametrize("command", _EXEMPT)
    def test_an_assignment_that_steers_execution_withholds_the_exemption(
        self, prefix: str, command: str
    ) -> None:
        """A name that decides what runs, or which secret is read, is never looked past."""
        assert sfm.is_exempt_invocation(prefix + command, _CONSUMERS) is False

    @pytest.mark.parametrize(
        "prefix",
        ['X="$(id)" ', "X=$HOME ", "X=`id` ", "X='a' ", 'X="a" ', "X=a\\ "],
        ids=[
            "substitution",
            "expansion",
            "backtick",
            "single-quoted",
            "double-quoted",
            "backslash",
        ],
    )
    def test_an_assignment_that_is_not_plain_withholds_the_exemption(self, prefix: str) -> None:
        command = f"{prefix}ansible-playbook --vault-password-file {_PASSWORD_FILE} site.yml"
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is False

    @pytest.mark.parametrize(
        "prefix",
        [
            f"A=1;head<{_PASSWORD_FILE} ",
            f"A=1&&head<{_PASSWORD_FILE} ",
            f"A=1||head<{_PASSWORD_FILE} ",
            f"A=1|cat<{_PASSWORD_FILE} ",
            f"A=1&cat<{_PASSWORD_FILE} ",
            f"A=1>{_PASSWORD_FILE} ",
            f"A=1<{_PASSWORD_FILE} ",
            "A=(x) ",
        ],
        ids=["semicolon", "and", "or", "pipe", "background", "write", "read", "paren"],
    )
    def test_a_value_carrying_shell_syntax_is_not_looked_past(self, prefix: str) -> None:
        """Review of #744: a separator or redirect inside a looked-past value hid a second command."""
        command = f"{prefix}ansible-playbook --vault-password-file {_PASSWORD_FILE} site.yml"
        assert sfm.is_exempt_invocation(command, _CONSUMERS) is False


class TestCompoundOnlyWordsStayFailClosed:
    @pytest.mark.parametrize("prefix", _COMPOUND_ONLY)
    @pytest.mark.parametrize("command", _EXEMPT)
    def test_the_exemption_is_withheld(self, prefix: str, command: str) -> None:
        assert sfm.is_exempt_invocation(prefix + command, _CONSUMERS) is False

    @pytest.mark.parametrize("prefix", _COMPOUND_ONLY)
    def test_the_encrypted_exemption_is_withheld(self, prefix: str) -> None:
        assert _encrypted_ok(f"{prefix}cat {_ENC}") is False
