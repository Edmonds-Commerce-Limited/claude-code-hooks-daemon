"""A client project whose daemon clone has no venv for this path (Plan 00456, #53).

Shared by the tests that drive the self-healing venv build through its real
entry points: init.sh's hook path, ``bin/hooks-daemon repair``, and the
hooks-daemon skill's ``install.sh``.

The project's ``.claude/init.sh`` is a copy of this repository's. Its clone
under ``.claude/hooks-daemon`` carries copies of exactly the scripts those
paths run: the bootstrap driver, ``scripts/install`` and ``scripts/lib``,
``paths.py`` and ``bin/hooks-daemon``. It also holds its own
``pyproject.toml``, ``uv.lock`` and ``version.py``. A stub ``uv`` builds the
venv. Its ``bin/python`` runs the test interpreter, so the package imports,
except for the daemon CLI's ``start``. That call is recorded, a live PID is
written and a socket is bound where init.sh looks, so init.sh's real readiness
check passes without a real daemon.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Final

import psutil

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
BASH: Final[str] = shutil.which("bash") or "/bin/bash"
TIMEOUT_SECONDS: Final[int] = 60
BUILD_WAIT_SECONDS: Final[float] = 30.0
CLONE_VERSION: Final[str] = "3.61.0"
OTHER_VIEW_VENV: Final[str] = "venv-home_dev_project_claude_hooks-daemon-py311-0badc0de"

#: Where the stub ``uv`` (with ``embed_build_paths``) writes the files that bind
#: a real venv to the absolute path it was built at, relative to the venv.
UV_SITE_PACKAGES: Final[str] = "lib/python3.11/site-packages"
UV_DIST_INFO: Final[str] = "claude_code_hooks_daemon-0.0.0.dist-info"
UV_EDITABLE_PTH: Final[str] = "__editable__.claude_code_hooks_daemon-0.0.0.pth"
UV_CONSOLE_SCRIPT: Final[str] = "bin/hooks-tool"
UV_EMBEDDED_PATH_FILES: Final[tuple[str, ...]] = (
    f"{UV_SITE_PACKAGES}/{UV_EDITABLE_PTH}",
    f"{UV_SITE_PACKAGES}/{UV_DIST_INFO}/direct_url.json",
    UV_CONSOLE_SCRIPT,
    "bin/activate",
)

#: init.sh's own per-source runtime file (the hourly exec-bit throttle). It
#: predates Plan 00456 and is written on every source, so "changes nothing" is
#: judged without it.
INIT_SH_THROTTLE: Final[str] = "untracked/.exec-bit-checked"

#: What a clone contributes to the paths under test, copied verbatim.
CLONE_FILES: Final[tuple[str, ...]] = (
    "scripts/venv_bootstrap.sh",
    "scripts/install/venv.sh",
    "scripts/install/output.sh",
    "scripts/install/python_fingerprint.sh",
    "scripts/lib/resolve_venv.sh",
    "scripts/lib/python_discovery.sh",
    # venv_bootstrap.sh sources this unconditionally (Plan 00466 N30).
    "scripts/lib/portable_time.sh",
    "src/claude_code_hooks_daemon/daemon/paths.py",
    # The one declaration of the minimum Python, loaded by file path by paths.py,
    # signal_standalone.py and bin/hooks-daemon (Plan 00546 Task 2.1).
    "src/claude_code_hooks_daemon/python_floor.py",
    # The venv-free `signal` verb (Plan 00457, #55) and its own dependencies,
    # loaded by file path rather than package import -- see
    # daemon/signal_standalone.py's module docstring.
    "src/claude_code_hooks_daemon/daemon/signal_standalone.py",
    "src/claude_code_hooks_daemon/daemon/install_layout.py",
    "src/claude_code_hooks_daemon/utils/operator_signal.py",
    "src/claude_code_hooks_daemon/utils/temp_names.py",
    "bin/hooks-daemon",
)

_TOOLS: Final[tuple[str, ...]] = (
    "bash",
    "sh",
    "env",
    "python3",
    "jq",
    "cat",
    "dirname",
    "basename",
    "mkdir",
    "rmdir",
    "rm",
    "mv",
    "cp",
    "touch",
    "chmod",
    "date",
    "sleep",
    "stat",
    "uname",
    "grep",
    "awk",
    "sed",
    "tr",
    "hostname",
    "flock",
    "setsid",
    "nohup",
    "sync",
    "mktemp",
    "head",
    "cut",
    "wc",
    "ls",
    "readlink",
    "kill",
    "find",
    # The wrapper bounds its package-import probe with it.
    "timeout",
)

#: The forwarders' own shape, with CI detection pinned off (CI runners export
#: CI=true, which routes ensure_daemon to passthrough before any diagnosis).
_HOOK: Final[str] = textwrap.dedent("""\
    _is_ci_environment() { return 1; }
    _is_ci_enforced() { return 1; }
    if ensure_daemon; then
        echo "ENSURE_DAEMON_OK"
    else
        emit_hook_error "__EVENT__" "daemon_startup_failed" "Failed to start hooks daemon"
    fi
    """)


class Sandbox:
    """A client project whose clone has no venv for this path."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path
        self.project = tmp_path / "project"
        self.clone = self.project / ".claude" / "hooks-daemon"
        self.uv_log = tmp_path / "uv-calls.log"
        self.start_log = tmp_path / "daemon-starts.log"
        self.relay_log = tmp_path / "relay-calls.log"
        # AF_UNIX paths are capped near 108 bytes and pytest's tmp paths are
        # long, so the socket and PID live in a short directory of their own.
        self.runtime = Path(tempfile.mkdtemp(prefix="hd456-", dir="/tmp"))
        self.socket = self.runtime / "d.sock"
        self.pid = self.runtime / "d.pid"
        self._build()

    def _build(self) -> None:
        claude = self.project / ".claude"
        claude.mkdir(parents=True)
        shutil.copy2(REPO_ROOT / "init.sh", claude / "init.sh")
        for rel in CLONE_FILES:
            dest = self.clone / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / rel, dest)
        (self.clone / "src" / "claude_code_hooks_daemon" / "version.py").write_text(
            f'__version__ = "{CLONE_VERSION}"\n'
        )
        (self.clone / "pyproject.toml").write_text(
            f'[project]\nname = "fake"\nversion = "{CLONE_VERSION}"\n'
            'requires-python = ">=3.11"\n'
        )
        (self.clone / "uv.lock").write_text("# lock v1\n")
        (self.clone / "untracked").mkdir()

        tools = self.root / "tools"
        tools.mkdir()
        for tool in _TOOLS:
            real = shutil.which(tool)
            if real is not None:
                (tools / tool).symlink_to(real)
        (self.root / "home").mkdir()

    def stub_uv(
        self,
        *,
        sleep: float = 0.0,
        fail: bool = False,
        in_uv_home: bool = False,
        embed_build_paths: bool = False,
        binary_pth: bool = False,
    ) -> None:
        """Put a `uv` on PATH that builds (or fails to build) a usable venv.

        With ``in_uv_home`` it goes in ``$HOME/.local/bin`` instead, where uv's
        own installer puts it and which the caller's PATH does not name.

        With ``embed_build_paths`` the venv also carries the absolute paths a
        real ``uv sync`` writes into one (UV_EMBEDDED_PATH_FILES): the editable
        install's ``.pth`` naming ``<project>/src``, its ``direct_url.json``, a
        console script whose shebang names the venv's interpreter, and an
        activate script. A venv is bound to the path it was built at by exactly
        these files. With ``binary_pth`` the ``.pth`` also carries a NUL byte,
        so a text-file rewrite skips it.

        The stub's ``bin/python`` runs ``$SANDBOX_CLI_HOOK`` (bash, given the
        CLI verb as ``$1``) before any daemon CLI call when it is set; a hook
        that fails fails the call.
        """
        stub_dir = self.root / "home" / ".local" / "bin" if in_uv_home else self.root / "uv-stub"
        stub_dir.mkdir(parents=True, exist_ok=True)
        venv_python = textwrap.dedent(f"""\
            #!/bin/bash
            if [ "${{1:-}}" = "-m" ] && [ "${{2:-}}" = "claude_code_hooks_daemon.daemon.cli" ] \\
                    && [ -n "${{SANDBOX_CLI_HOOK:-}}" ]; then
                bash -c "$SANDBOX_CLI_HOOK" sandbox-cli-hook "${{!#}}" || exit 1
            fi
            if [ "${{1:-}}" = "-m" ] && [ "${{2:-}}" = "claude_code_hooks_daemon.daemon.cli" ] \\
                    && {{ [ "${{!#}}" = "start" ] || [ "${{!#}}" = "restart" ]; }}; then
                echo "$0" >> "{self.start_log}"
                # A restart replaces the stand-in: the old one's socket is stale.
                if [ "${{!#}}" = "restart" ]; then rm -f "$CLAUDE_HOOKS_SOCKET_PATH"; fi
                # The stand-in carries the daemon's own arguments: init.sh
                # counts a live pid as the daemon only when its command line
                # proves it (Plan 00466 round 5, Sh-D).
                "{sys.executable}" -c 'import time; time.sleep(60)' "$@" \\
                    < /dev/null > /dev/null 2>&1 &
                echo $! > "$CLAUDE_HOOKS_PID_PATH"
                exec "{sys.executable}" -c \\
                    'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' \\
                    "$CLAUDE_HOOKS_SOCKET_PATH"
            fi
            # A stop ends the stand-in, proven to be THIS sandbox's by the PID
            # file path in its environment (the check cleanup() makes), and
            # removes what a real daemon removes on its way out.
            if [ "${{1:-}}" = "-m" ] && [ "${{2:-}}" = "claude_code_hooks_daemon.daemon.cli" ] \\
                    && [ "${{!#}}" = "stop" ]; then
                pid="$(cat "$CLAUDE_HOOKS_PID_PATH")" || pid=""
                if [ -n "$pid" ] && [ -r "/proc/$pid/environ" ] \\
                        && tr '\\0' '\\n' < "/proc/$pid/environ" \\
                        | grep -qxF "CLAUDE_HOOKS_PID_PATH=$CLAUDE_HOOKS_PID_PATH"; then
                    kill "$pid"
                fi
                rm -f "$CLAUDE_HOOKS_PID_PATH" "$CLAUDE_HOOKS_SOCKET_PATH"
                exit 0
            fi
            # The relay steps provision.sh runs (Plan 00608) must not build or
            # download anything here: both modules are answered by a stand-in
            # that logs the call, and whose outcome the test sets.
            if [ "${{1:-}}" = "-m" ] \\
                    && [ "${{2:-}}" = "claude_code_hooks_daemon.install.relay_deploy" ]; then
                echo "relay_deploy uvcalls=$(wc -l < "{self.uv_log}") $*" >> "{self.relay_log}"
                if [[ " $* " == *" --check "* ]]; then
                    if [ -n "${{SANDBOX_RELAY_CHECK_STDERR:-}}" ]; then
                        echo "$SANDBOX_RELAY_CHECK_STDERR" >&2
                    fi
                    echo "${{SANDBOX_RELAY_CHECK_OUTPUT:-relay check ok}}"
                    if [[ " $* " != *" --version-tag "* ]] \\
                            && [ -n "${{SANDBOX_RELAY_CHECK_UNTAGGED_EXIT:-}}" ]; then
                        exit "$SANDBOX_RELAY_CHECK_UNTAGGED_EXIT"
                    fi
                    exit "${{SANDBOX_RELAY_CHECK_EXIT:-0}}"
                fi
                if [ -n "${{SANDBOX_RELAY_STDERR:-}}" ]; then
                    echo "$SANDBOX_RELAY_STDERR" >&2
                fi
                echo "${{SANDBOX_RELAY_OUTPUT-relay provisioned}}"
                exit "${{SANDBOX_RELAY_EXIT:-0}}"
            fi
            if [ "${{1:-}}" = "-m" ] \\
                    && [ "${{2:-}}" = "claude_code_hooks_daemon.install.forwarder_generator" ]; then
                echo "forwarder_generator $*" >> "{self.relay_log}"
                if [ -n "${{SANDBOX_REGEN_APPEND:-}}" ]; then
                    echo "# relay guard" >> "$SANDBOX_REGEN_APPEND"
                fi
                exit "${{SANDBOX_REGEN_EXIT:-0}}"
            fi
            # An editable install's .pth, as Python reads it: a directory it
            # names that does not exist leaves the package unimportable (and
            # nothing else), and the package's __file__ is under the directory
            # it names.
            if [ "${{1:-}}" = "-c" ] && [[ "${{2:-}}" == *claude_code_hooks_daemon* ]]; then
                for pth in "$(dirname "$0")/../{UV_SITE_PACKAGES}"/*.pth; do
                    [ -f "$pth" ] || continue
                    dir="$(head -n 1 "$pth" | tr -d '\\0')"
                    if [ ! -d "$dir" ]; then
                        echo "ModuleNotFoundError: No module named 'claude_code_hooks_daemon' ($pth names $dir)" >&2
                        exit 1
                    fi
                    case "${{2:-}}" in
                        *claude_code_hooks_daemon.__file__*)
                            echo "$dir/claude_code_hooks_daemon/__init__.py"
                            exit 0
                            ;;
                    esac
                done
            fi
            exec "{sys.executable}" "$@"
            """)
        template = self.root / "venv-python.template"
        template.write_text(venv_python)
        # A NUL byte makes the .pth binary to grep -I: a path written where a
        # text rewrite cannot see it, as a future uv might.
        pth_tail = "\\0" if binary_pth else ""
        embed = textwrap.dedent(f"""\
            project=""
            while [ "$#" -gt 0 ]; do
                if [ "$1" = "--project" ]; then project="$2"; fi
                shift
            done
            venv="$UV_PROJECT_ENVIRONMENT"
            site="$venv/{UV_SITE_PACKAGES}"
            mkdir -p "$site/{UV_DIST_INFO}"
            printf '%s/src\\n{pth_tail}' "$project" > "$site/{UV_EDITABLE_PTH}"
            printf '{{"url":"file://%s","dir_info":{{"editable":true}}}}' "$project" \\
                > "$site/{UV_DIST_INFO}/direct_url.json"
            printf '#!%s/bin/python\\nimport sys\\n' "$venv" > "$venv/{UV_CONSOLE_SCRIPT}"
            chmod +x "$venv/{UV_CONSOLE_SCRIPT}"
            printf 'VIRTUAL_ENV=%s\\nexport VIRTUAL_ENV\\n' "$venv" > "$venv/bin/activate"
            """)
        (stub_dir / "uv").write_text(textwrap.dedent(f"""\
            #!/bin/bash
            echo "uv $* target=${{UV_PROJECT_ENVIRONMENT:-UNSET}}" >> "{self.uv_log}"
            sleep {sleep}
            if [ "{int(fail)}" = "1" ]; then
                echo "error: simulated failure (network unreachable)" >&2
                exit 2
            fi
            mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
            cp "{template}" "$UV_PROJECT_ENVIRONMENT/bin/python"
            chmod +x "$UV_PROJECT_ENVIRONMENT/bin/python"
            """) + (embed if embed_build_paths else ""))
        (stub_dir / "uv").chmod(0o755)

    def other_view_venv(self) -> Path:
        """Another environment's venv: a different slug, a dangling interpreter."""
        venv = self.clone / "untracked" / OTHER_VIEW_VENV
        (venv / "bin").mkdir(parents=True)
        (venv / "bin" / "python").symlink_to("/nonexistent/host-only/python3.11")
        (venv / "pyvenv.cfg").write_text("home = /nonexistent/host-only\n")
        (venv / ".daemon-metadata.json").write_text('{"python_path": "x", "lock_hash": "y"}\n')
        return venv

    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        path = [str(self.root / "tools")]
        if (self.root / "uv-stub").is_dir():
            path.insert(0, str(self.root / "uv-stub"))
        env = {
            "PATH": ":".join(path),
            # venv.sh prepends $HOME/.local/bin, uv's default home: a tmp HOME
            # keeps this machine's real uv out of the picture.
            "HOME": str(self.root / "home"),
            # Deterministic interpreter: the gate, the build and the resolver.
            "HOOKS_DAEMON_PYTHON": sys.executable,
            "CLAUDE_HOOKS_SOCKET_PATH": str(self.socket),
            "CLAUDE_HOOKS_PID_PATH": str(self.pid),
            "NO_COLOR": "1",
        }
        if extra:
            env.update(extra)
        return env

    def hook_argv(self, event: str = "PreToolUse") -> list[str]:
        init_sh = self.project / ".claude" / "init.sh"
        return [BASH, "-c", f'source "{init_sh}"\n' + _HOOK.replace("__EVENT__", event)]

    def hook(
        self, event: str = "PreToolUse", extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run one hook the way a forwarder does."""
        return self.run(self.hook_argv(event), extra_env=extra_env)

    def wrapper(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run the clone's own ``bin/hooks-daemon``."""
        return self.run([BASH, str(self.clone / "bin" / "hooks-daemon"), *args])

    def run(
        self,
        argv: list[str],
        *,
        extra_env: dict[str, str] | None = None,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            env=self.env(extra_env),
            cwd=cwd or self.project,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def relay_calls(self) -> list[str]:
        """Every relay_deploy / forwarder_generator call the stub venv python answered."""
        return self.relay_log.read_text().splitlines() if self.relay_log.exists() else []

    def uv_calls(self) -> list[str]:
        return self.uv_log.read_text().splitlines() if self.uv_log.exists() else []

    def failed_markers(self) -> list[Path]:
        return sorted((self.clone / "untracked").glob(".venv-bootstrap-*.failed"))

    def resolves(self) -> bool:
        """Does a venv now resolve for this clone, by the canonical resolver?"""
        result = self.run(
            [
                BASH,
                str(self.clone / "scripts" / "lib" / "resolve_venv.sh"),
                "python",
                str(self.clone),
            ]
        )
        return result.returncode == 0 and result.stdout.strip() != ""

    def wait_for_build(self) -> None:
        """The background build holds the venv lock for exactly as long as it runs."""
        lock = self.clone / "untracked" / ".venv-bootstrap.lock"
        deadline = time.monotonic() + BUILD_WAIT_SECONDS
        while time.monotonic() < deadline:
            probe = subprocess.run(
                ["flock", "-n", str(lock), "true"], capture_output=True, check=False
            )
            if probe.returncode == 0:
                return
            time.sleep(0.2)
        raise AssertionError("the background build never released the venv lock")

    def cleanup(self) -> None:
        """Stop the stand-in daemon process, if a test started one.

        Its 60 s sleep may have run out long before teardown, freeing the pid
        in the PID file for any process to reuse (Plan 00466 N59). So the pid
        is signalled only while its environment still names THIS sandbox's
        PID file, which the stand-in inherited and nothing else carries, and
        through a psutil handle that re-checks the start time before signalling.
        """
        if self.pid.exists():
            pid = int(self.pid.read_text().strip())
            try:
                stand_in = psutil.Process(pid)
                if stand_in.environ().get("CLAUDE_HOOKS_PID_PATH") == str(self.pid):
                    stand_in.terminate()
                else:
                    print(f"pid {pid} is no longer the stand-in daemon", file=sys.stderr)
            except psutil.NoSuchProcess:
                print(f"stand-in daemon pid {pid} had already exited", file=sys.stderr)
        shutil.rmtree(self.runtime)


def snapshot(root: Path) -> dict[str, str]:
    """Every path under root, with its bytes or link target (init.sh's throttle excluded)."""
    state: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in sorted(dirnames + filenames):
            path = Path(dirpath) / name
            rel = str(path.relative_to(root))
            if rel == INIT_SH_THROTTLE:
                continue
            if path.is_symlink():
                state[rel] = f"link:{path.readlink()}"
            elif path.is_dir():
                state[rel] = "dir"
            else:
                state[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return state


def fake_clock_ahead(tools: Path, seconds: int) -> None:
    """Make ``date +%s`` in ``tools`` read ``seconds`` ahead of this host's clock.

    It stands in for a reader whose clock has drifted ahead of the writer's,
    such as a host and a Docker Desktop VM after the host sleeps. ``touch``
    and ``stat`` are left alone, so file timestamps still come from the real
    clock.
    """
    real = shutil.which("date")
    assert real is not None, "the tests need a date command"
    fake = tools / "date"
    fake.unlink(missing_ok=True)
    fake.write_text(
        "#!/bin/bash\n"
        'if [ "$#" -eq 1 ] && [ "$1" = "+%s" ]; then\n'
        f'    echo $(( $("{real}" +%s) + {seconds} ))\n'
        "else\n"
        f'    exec "{real}" "$@"\n'
        "fi\n"
    )
    fake.chmod(0o755)


def assert_never_suggests_install_or_force(text: str) -> None:
    """#53's invariant: this state's advice never names install or --force."""
    lowered = text.lower()
    assert "args=install" not in lowered
    assert "--force" not in lowered
    assert "force=true" not in lowered
