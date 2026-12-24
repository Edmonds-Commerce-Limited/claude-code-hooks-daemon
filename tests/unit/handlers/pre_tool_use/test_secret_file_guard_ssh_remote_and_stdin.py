"""secret_file_guard: a remote `cd` stays remote; stdin-fed interpreter input is judged."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.indexed_project import index_project
from tests.not_judged import warning_for

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_P = "id_" + "rsa"
_PROJECT = "/tmp/proj"
#: The cause named for a fed program the guard could not read.
_FED = "the command runs text the guard did not see"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A throwaway project the guard serves."""
    root = tmp_path.resolve()
    (root / "untracked" / "scratch").mkdir(parents=True)
    protected_file_index.reset_index_cache()
    monkeypatch.setattr(guard_module, "resolve_project_root", lambda: str(root))
    index_project(root, SecretFileGuardHandler()._patterns())
    yield root
    protected_file_index.reset_index_cache()


def _decision(command: str, cwd: str | None = None) -> Decision:
    hook_input: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        hook_input["cwd"] = cwd
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _warning(command: str) -> str:
    """The warning for a command the guard could not judge; fails on any other verdict."""
    return warning_for(
        SecretFileGuardHandler(), {"tool_name": "Bash", "tool_input": {"command": command}}
    )


_REMOTE_CD_SHAPES = [
    "ssh -o BatchMode=yes agent@box1 \"bash -lic \\\"cd '/srv/seats/app1' "
    '&& ccy --teams --token prof1\\"" < /dev/null > /tmp/proj/x.log 2>&1; echo "exit $?"',
    "ssh -o BatchMode=yes agent@box1 'env -C /srv/seats/app1 CLAUDE_PROJECT_DIR=/srv/seats/app1 "
    'bash -lic "pwd; ccy --teams --token prof1"\' < /dev/null > /tmp/proj/x.log 2>&1; '
    'echo "exit $?"',
    "ssh agent@box1 \"cd '/srv/seats/app1' && true\"",
    "ssh -p 22 agent@box1 cd /srv/seats/app1",
]


class TestARemoteDirectoryChangeStaysRemote:
    @pytest.mark.parametrize("command", _REMOTE_CD_SHAPES)
    def test_the_local_directories_are_only_where_the_command_starts(self, command: str) -> None:
        assert list(sfm.effective_cwds(command, _PROJECT)) == [_PROJECT]

    @pytest.mark.parametrize("command", _REMOTE_CD_SHAPES)
    def test_the_command_is_allowed(self, command: str, project: Path) -> None:
        assert _decision(command.replace("/tmp/proj", str(project)), str(project)) == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "cd /srv/seats/app1 && cat x",
            "ssh box1 true && cd /srv/seats/app1 && cat x",
            "ssh box1 true; cd /srv/seats/app1",
            "ssh box1 true\ncd /srv/seats/app1",
            'ssh box1 "a" && env -C /srv/seats/app1 cat x',
            'ssh box1 "$(cd /srv/seats/app1; pwd)"',
            'ssh box1 "`cd /srv/seats/app1`"',
        ],
    )
    def test_a_local_move_is_still_a_move(self, command: str) -> None:
        assert "/srv/seats/app1" in sfm.effective_cwds(command, _PROJECT)

    def test_remote_text_is_still_scanned_for_protected_names(self, project: Path) -> None:
        assert _decision(f"ssh box1 'cat {_P}'", str(project)) == Decision.DENY
        assert _decision(f"ssh box1 <<'EOF'\ncat {_P}\nEOF", str(project)) == Decision.DENY
        assert _decision(f"ssh box1 'cd /srv/x && cat {_P}'", str(project)) == Decision.DENY


class TestAFileFedToAnInterpreterIsJudged:
    @pytest.mark.parametrize(
        "head",
        ["ssh box1 bash -s", "ssh box1", "bash -s", "sh", "python3 -", "/bin/bash", "env X=1 zsh"],
    )
    def test_a_protected_name_in_the_file_is_denied(self, head: str, project: Path) -> None:
        script = project / "run.txt"
        script.write_text(f"cat {_P}\n")
        assert _decision(f"{head} < {script}") == Decision.DENY

    def test_a_relative_file_is_read_from_the_cwd(self, project: Path) -> None:
        (project / "run.txt").write_text(f"cat {_P}\n")
        assert _decision("ssh box1 bash -s < run.txt", str(project)) == Decision.DENY

    def test_a_python_shell_exec_in_the_file_is_denied(self, project: Path) -> None:
        script = project / "run.py"
        script.write_text(f"import os\nos.system('cat ' + 'id_' + 'rsa')\nopen('{_P}')\n")
        assert _decision(f"python3 - < {script}") == Decision.DENY

    @pytest.mark.parametrize("head", ["ssh box1 bash -s", "bash -s", "sh", "python3 -"])
    def test_a_clean_file_is_allowed(self, head: str, project: Path) -> None:
        script = project / "run.txt"
        script.write_text("echo hello\n")
        assert _decision(f"{head} < {script}") == Decision.ALLOW

    def test_a_protected_file_as_the_source_is_denied_unread(self, project: Path) -> None:
        assert _decision(f"bash -s < {project / _P}") == Decision.DENY

    def test_a_missing_file_warns(self, project: Path) -> None:
        assert _FED in _warning(f"ssh box1 bash -s < {project / 'nope.sh'}")

    def test_a_directory_warns(self, project: Path) -> None:
        assert _FED in _warning(f"bash < {project}")

    def test_a_computed_path_warns(self, project: Path) -> None:
        assert "only the running shell knows which file" in _warning("bash < $SCRIPT")

    def test_a_file_over_the_size_cap_warns(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(guard_module, "_STDIN_FILE_MAX_BYTES", 8)
        script = project / "big.sh"
        script.write_text("echo hello world\n")
        assert _FED in _warning(f"bash < {script}")

    def test_files_naming_each_other_in_a_loop_warn(self, project: Path) -> None:
        script = project / "loop.sh"
        script.write_text(f"bash < {script}\n")
        assert "too many files" in _warning(f"bash < {script}")

    def test_the_warning_names_the_file_that_cannot_be_judged(self, project: Path) -> None:
        assert "nope.sh" in _warning(f"bash < {project / 'nope.sh'}")

    @pytest.mark.parametrize(
        "command",
        [
            "sort < {f}",
            "grep hello < {f}",
            "wc -l < {f}",
            "ssh box1 bash -s < /dev/null",
            "ssh box1 true < /dev/null > /dev/null 2>&1; echo $?",
        ],
    )
    def test_ordinary_stdin_stays_allowed(self, command: str, project: Path) -> None:
        script = project / "data.txt"
        script.write_text(f"cat {_P}\n")
        assert _decision(command.format(f=script)) == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "python3 script.py < {f}",
            "python3 -c 'import sys; sys.stdin.read()' < {f}",
            "python3 -m json.tool < {f}",
            "node app.js < {f}",
            "node -e 'process.stdin.pipe(process.stdout)' < {f}",
            "ruby run.rb < {f}",
            "perl -e 'print <STDIN>' < {f}",
            "ssh box1 'cat > /tmp/r.json' < {f}",
            "ssh box1 tar xf - < {f}",
            "ssh -p 22 box1 some-cmd < {f}",
            "bash script.sh < {f}",
            "bash -c 'cat' < {f}",
        ],
    )
    @pytest.mark.parametrize("shape", ["data", "over_cap", "missing", "device"])
    def test_data_on_stdin_is_never_judged_as_a_program(
        self, command: str, shape: str, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = project / "data.json"
        if shape == "device":
            target = Path("/dev/zero")
        elif shape == "data":
            target.write_text(f"cat {_P}\n")
        elif shape == "over_cap":
            monkeypatch.setattr(guard_module, "_STDIN_FILE_MAX_BYTES", 8)
            target.write_text("a long line of ordinary data\n")
        assert _decision(command.format(f=target)) == Decision.ALLOW

    @pytest.mark.parametrize(
        "head",
        ["ssh box1 'bash -s'", "ssh box1 sh", "ssh box1 python3 -", "node", "node -", "ruby -"],
    )
    def test_a_program_read_from_stdin_is_judged(self, head: str, project: Path) -> None:
        script = project / "run.txt"
        script.write_text(f"cat {_P}\n")
        assert _decision(f"{head} < {script}") == Decision.DENY
        assert _FED in _warning(f"{head} < {project / 'nope.txt'}")

    @pytest.mark.parametrize(
        "head",
        [
            "ssh box1 'cd /srv/app && bash -s'",
            "ssh box1 'cd /srv/app; bash'",
            "ssh box1 'set -e; bash -s'",
            "ssh box1 'cat | bash'",
            "ssh box1 'exec bash'",
            "ssh box1 'nohup python3 -'",
            "ssh box1 'sudo -u app bash -s'",
            "ssh box1 'true $(echo x)'",
            "ssh box1 'true `echo x`'",
            "ssh box1 '{ cat; }'",
            "ssh box1 bash -",
            "ssh box1 'sh -'",
            "bash -c 'bash -s'",
            "sh -c 'cd /x && bash'",
            "bash -c 'cat | sort'",
            "bash -c 'exec bash'",
            "bash -",
            "sh -",
            "python3 -",
            "perl -",
        ],
    )
    def test_a_compound_or_nested_program_reader_is_judged(self, head: str, project: Path) -> None:
        script = project / "run.txt"
        script.write_text(f"cat {_P}\n")
        assert _decision(f"{head} < {script}") == Decision.DENY
        assert _decision(f"{head} < {project / _P}") == Decision.DENY
        assert _FED in _warning(f"{head} < {project / 'nope.txt'}")

    @pytest.mark.parametrize(
        "head",
        [
            "ssh h -t",
            "ssh h -p 22",
            "ssh h -l user",
            'ssh h ""',
            "ssh h 'sudo -i'",
            "ssh h 'sudo su -'",
            "ssh h 'su - app'",
            "ssh h 'sudo -s'",
            "ssh h 'doas -s'",
            "bash -c 'sudo -i'",
            "bash -c 'sudo su -'",
            "sh -c 'su - app'",
            "sh -c 'sudo -s'",
            "sh -c 'doas -s'",
            "env bash",
            "nice sh",
            "xargs sh",
            "env bash script.sh",
            "python3 -W ignore -c 'x'",
        ],
    )
    def test_an_unmatched_receiver_shape_is_judged(self, head: str, project: Path) -> None:
        script = project / "run.txt"
        script.write_text(f"cat {_P}\n")
        assert _decision(f"{head} < {script}") == Decision.DENY
        assert _decision(f"{head} < {project / _P}") == Decision.DENY
        assert _FED in _warning(f"{head} < {project / 'nope.txt'}")

    @pytest.mark.parametrize(
        "command",
        [
            "bash script.sh < {f}",
            "bash -c 'cat > out' < {f}",
            "python3 -c 'x' < {f}",
            "python3 script.py < {f}",
            "ssh h 'cat > x' < {f}",
        ],
    )
    @pytest.mark.parametrize("shape", ["over_cap", "missing"])
    def test_each_plain_data_shape_is_allowed(
        self, command: str, shape: str, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = project / "data.json"
        if shape == "over_cap":
            monkeypatch.setattr(guard_module, "_STDIN_FILE_MAX_BYTES", 8)
            target.write_text("a long line of ordinary data\n")
        assert _decision(command.format(f=target)) == Decision.ALLOW

    def test_a_heredoc_to_an_interpreter_is_still_denied(self, project: Path) -> None:
        assert _decision(f"bash <<'EOF'\ncat {_P}\nEOF") == Decision.DENY
        assert _decision(f"ssh box1 bash -s <<'EOF'\ncat {_P}\nEOF") == Decision.DENY


class TestEscapesDoNotHideAName:
    @pytest.mark.parametrize(
        "command",
        [
            "printf 'cat {p}\\n' | ssh box1",
            "printf 'cat id_\\162sa\\n' | ssh box1",
            "printf 'cat id_\\x72sa\\n' | ssh box1 bash -s",
            "printf '%s\\n' 'cat {p}\\t' | bash",
            "echo -e 'cat {p}\\n' | ssh box1",
            "echo -e 'cat id_\\0162sa' | sh",
            "echo 'cat {p}' | ssh box1 bash -s",
            "cat {p}",
        ],
    )
    def test_a_hidden_or_plain_name_is_denied(self, command: str) -> None:
        assert _decision(command.format(p=_P)) == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "printf 'hello\\n' | ssh box1",
            "echo -e 'hello\\tthere' | ssh box1 bash -s",
            "printf 'a\\n' | sort",
        ],
    )
    def test_ordinary_text_is_allowed(self, command: str) -> None:
        assert _decision(command) == Decision.ALLOW
