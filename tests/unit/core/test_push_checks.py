"""``branches.push_checks``: a project's own cheap checks at push time (GitHub #1015)."""

import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchPushCheckConfig
from claude_code_hooks_daemon.core.push_checks import run_push_checks
from claude_code_hooks_daemon.pre_push_guard import PRE_PUSH_REFUSED_EXIT, run_pre_push_guard

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
_ZERO = "0" * 40


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit(repo: Path, name: str, text: str = "x\n") -> str:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", f"write {name}")
    return _git(repo, "rev-parse", "HEAD")


def _check(command: str, *paths: str, timeout: int = 60) -> BranchPushCheckConfig:
    return BranchPushCheckConfig(
        name="notes", paths=list(paths or ("notes/**",)), command=command, timeout_seconds=timeout
    )


def _line(local: str, remote: str = _ZERO, ref: str = "refs/heads/line/one") -> str:
    return f"{ref} {local} {ref} {remote}"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone on `main`, pushed, with a check script that fails while `bad` is there."""
    origin = tmp_path / "origin.git"
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    _git(root, "remote", "add", "origin", str(origin))
    _commit(root, "check.sh", 'echo "ran in $PWD"\necho "$GIT_DIR" > ../git-dir\ntest ! -e bad\n')
    _git(root, "push", "-q", "-u", "origin", "main")
    return root


def test_a_push_that_touches_no_path_runs_nothing(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "src/a.py")
    result = run_push_checks(repo, [_line(tip, base)], [_check("false")])
    assert result.refusal is None
    assert result.notes == ()


def test_a_green_check_lets_the_push_through(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    result = run_push_checks(repo, [_line(tip, base)], [_check("sh check.sh")])
    assert result.refusal is None
    assert (repo.parent / "git-dir").exists()


def test_a_red_check_refuses_and_shows_its_output(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "bad")
    tip = _commit(repo, "notes/a.md")
    result = run_push_checks(repo, [_line(tip, base)], [_check("sh check.sh")])
    assert result.refusal is not None
    assert "`notes`" in result.refusal
    assert "sh check.sh" in result.refusal
    assert f"ran in {repo}" in result.refusal


def test_every_pushed_commit_counts_not_only_the_last(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "notes/a.md")
    tip = _commit(repo, "src/a.py")
    assert run_push_checks(repo, [_line(tip, base)], [_check("false")]).refusal is not None


def test_a_new_branch_is_measured_from_what_the_remotes_have(repo: Path) -> None:
    _commit(repo, "notes/old.md")
    _git(repo, "push", "-q", "origin", "main")
    tip = _commit(repo, "src/a.py")
    assert run_push_checks(repo, [_line(tip)], [_check("false")]).refusal is None
    tip = _commit(repo, "notes/new.md")
    assert run_push_checks(repo, [_line(tip)], [_check("false")]).refusal is not None


def test_work_a_merge_brings_counts(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "switch", "-q", "-c", "topic")
    _commit(repo, "notes/a.md")
    _git(repo, "push", "-q", "origin", "topic")
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "topic")
    tip = _git(repo, "rev-parse", "HEAD")
    assert run_push_checks(repo, [_line(tip, base)], [_check("false")]).refusal is not None


@pytest.mark.parametrize("ref", ["refs/tags/v1", "refs/notes/x"])
def test_only_a_branch_push_is_checked(repo: Path, ref: str) -> None:
    tip = _commit(repo, "notes/a.md")
    assert run_push_checks(repo, [_line(tip, ref=ref)], [_check("false")]).refusal is None


def test_a_deleted_branch_runs_nothing(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    line = f"(delete) {_ZERO} refs/heads/line/one {base}"
    assert run_push_checks(repo, [line, "", "odd"], [_check("false")]).refusal is None


def test_a_commit_that_is_not_checked_out_is_said_not_judged(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    _commit(repo, "src/a.py")
    result = run_push_checks(repo, [_line(tip, base)], [_check("false")])
    assert result.refusal is None
    assert "not checked out here" in " ".join(result.notes)


def test_uncommitted_changes_are_named(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    (repo / "notes/a.md").write_text("changed\n")
    result = run_push_checks(repo, [_line(tip, base)], [_check("true")])
    assert result.refusal is None
    assert "uncommitted changes" in " ".join(result.notes)


@pytest.mark.parametrize(
    ("command", "timeout", "said"),
    [
        ("sleep 20", 1, "did not finish"),
        ("./no-such-program", 60, "could not be started"),
        ("env no-such-program", 60, "could not be started"),
        ("sh -c no-such-program", 60, "could not be started"),
        ("env ./check.sh", 60, "could not be started"),
        ("sh -c 'kill -9 $$'", 60, "stopped by a signal"),
        ("sh -c 'sh -c \"kill -9 \\$\\$\"; exit $?'", 60, "stopped by a signal"),
    ],
)
def test_a_check_that_gives_no_verdict_never_blocks(
    repo: Path, command: str, timeout: int, said: str
) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    result = run_push_checks(repo, [_line(tip, base)], [_check(command, timeout=timeout)])
    assert result.refusal is None
    assert said in " ".join(result.notes)


_ONE_SECOND = 1
_LEAVES_A_CHILD = "sh -c '(sleep 3; echo late > ../late) & echo $$ > ../pid; wait'"


def _gone_with_its_children(repo: Path) -> None:
    group = int((repo.parent / "pid").read_text())
    with pytest.raises(ProcessLookupError):
        for _ in range(100):
            os.killpg(group, 0)
            time.sleep(0.02)
    assert not (repo.parent / "late").exists()


def test_out_of_time_stops_what_the_check_started_too(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    result = run_push_checks(
        repo, [_line(tip, base)], [_check(_LEAVES_A_CHILD, timeout=_ONE_SECOND)]
    )
    assert "did not finish" in " ".join(result.notes)
    _gone_with_its_children(repo)


@pytest.mark.parametrize(
    ("number", "raised"),
    [
        (signal.SIGINT, KeyboardInterrupt),
        (signal.SIGTERM, SystemExit),
        (signal.SIGHUP, SystemExit),
    ],
)
def test_ending_the_push_ends_the_check(
    repo: Path, number: signal.Signals, raised: type[BaseException]
) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    before = signal.getsignal(number)
    timer = threading.Timer(0.7, signal.raise_signal, [number])
    timer.start()
    with pytest.raises(raised):
        run_push_checks(repo, [_line(tip, base)], [_check(_LEAVES_A_CHILD)])
    timer.join()
    assert signal.getsignal(number) is before
    _gone_with_its_children(repo)


def test_only_the_end_of_a_long_output_is_shown(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    loud = _check("sh -c 'echo first; seq 1 9000; echo last; exit 3'")
    refusal = run_push_checks(repo, [_line(tip, base)], [loud]).refusal or ""
    assert "failed with exit 3" in refusal
    assert refusal.endswith("last")
    assert "\nfirst\n" not in refusal


def test_a_check_runs_once_for_several_refs(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    count = _check(f"sh -c 'echo x >> {repo.parent}/count'")
    lines = [_line(tip, base), _line(tip, base, "refs/heads/line/two")]
    run_push_checks(repo, lines, [count])
    assert (repo.parent / "count").read_text() == "x\n"


def test_the_check_sees_no_git_place_of_the_hook(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    tip = _commit(repo, "notes/a.md")
    monkeypatch.setitem(os.environ, "GIT_DIR", str(repo / ".git"))
    run_push_checks(repo, [_line(tip, base)], [_check("sh check.sh")])
    assert (repo.parent / "git-dir").read_text() == "\n"


@pytest.mark.parametrize(
    "wrong",
    [
        {"command": ""},
        {"command": "  "},
        {"command": "echo 'open"},
        {"paths": []},
        {"paths": [" "]},
        {"name": ""},
        {"timeout_seconds": 0},
        {"unknown": 1},
    ],
)
def test_a_wrong_entry_is_refused_by_the_config(wrong: dict[str, object]) -> None:
    entry: dict[str, object] = {"name": "n", "paths": ["a/**"], "command": "true"}
    with pytest.raises(ValidationError):
        BranchPushCheckConfig.model_validate({**entry, **wrong})


def test_there_are_no_checks_by_default() -> None:
    assert BranchesConfig().push_checks == []


def test_the_hook_verb_refuses_on_a_red_check(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    (repo / ".claude").mkdir()
    (repo / ".claude" / "hooks-daemon.yaml").write_text(
        "version: '1.0'\n"
        "branches:\n"
        "  push_checks:\n"
        "    - name: notes\n"
        "      paths: ['notes/**']\n"
        "      command: 'false'\n"
    )
    tip = _commit(repo, "notes/a.md")
    assert run_pre_push_guard(repo, [_line(tip, base)]) == PRE_PUSH_REFUSED_EXIT
    assert "push refused. The check `notes`" in capsys.readouterr().err
    tip = _commit(repo, "src/a.py")
    base = _git(repo, "rev-parse", "HEAD~1")
    assert run_pre_push_guard(repo, [_line(tip, base)]) == 0
