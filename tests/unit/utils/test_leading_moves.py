"""Which folder a command is in for certain once its first ``cd`` has run (GitHub #1170)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.leading_moves import after_leading_moves


@pytest.fixture
def start(tmp_path: Path) -> Path:
    root = tmp_path.resolve()
    (root / "sub" / "deep").mkdir(parents=True)
    (root / "a b").mkdir()
    (root / "file").write_text("text\n")
    return root


@pytest.mark.parametrize(
    ("command", "folder", "rest"),
    [
        ("cd sub && wc -l *", "sub", " wc -l *"),
        ("cd sub; wc -l *", "sub", " wc -l *"),
        ("cd sub\nwc -l *", "sub", "wc -l *"),
        ("  cd ./sub/ && wc -l *", "sub", " wc -l *"),
        ("cd sub/deep && cd .. && wc -l *", "sub", " wc -l *"),
        ("cd 'a b' && wc -l *", "a b", " wc -l *"),
        ('cd "a b" && wc -l *', "a b", " wc -l *"),
        ("(cd sub && wc -l *)", "sub", " wc -l *"),
        ("cd sub && cd deep || wc -l *", "sub", " cd deep || wc -l *"),
        ("cd sub && cd nowhere; wc -l *", "sub", " cd nowhere; wc -l *"),
        ("mkdir new && cd new && wc -l *", "new", " wc -l *"),
        ("mkdir -p new/deep && cd new/deep && wc -l *", "new/deep", " wc -l *"),
        ("mkdir -p new/deep && cd new && cd deep && wc -l *", "new/deep", " wc -l *"),
        ("mkdir -p 'n w' other; cd 'n w' && wc -l *", "n w", " wc -l *"),
        ("cd sub && mkdir new && cd new && wc -l *", "sub/new", " wc -l *"),
        ("mkdir -p sub && cd sub && wc -l * 2>&1 | cat", "sub", " wc -l * 2>&1 | cat"),
        ("mkdir -p sub; cd sub; wc -l *; ls", "sub", " wc -l *; ls"),
        ("cd sub && mkdir new && cd new; ls *", "sub", " mkdir new && cd new; ls *"),
        ("cd sub && mkdir new && wc -l *", "sub", " mkdir new && wc -l *"),
    ],
)
def test_the_folder_and_what_runs_in_it(start: Path, command: str, folder: str, rest: str) -> None:
    assert after_leading_moves(command, str(start)) == (str(start / folder), rest)


def test_an_absolute_folder_needs_no_start(start: Path) -> None:
    assert after_leading_moves(f"cd {start}/sub && ls *", None) == (str(start / "sub"), " ls *")


@pytest.mark.parametrize(
    "command",
    [
        "",
        "wc -l *",
        "cd sub",
        "cd nowhere && wc -l *",
        "cd file && wc -l *",
        "cd && wc -l *",
        "cd - && wc -l *",
        "cd -P sub && wc -l *",
        "cd ~ && wc -l *",
        "cd $d && wc -l *",
        'cd "$d" && wc -l *',
        "cd su* && wc -l *",
        "cd su\\b && wc -l *",
        "cd sub || wc -l *",
        "cd sub | wc -l *",
        "cd sub & wc -l *",
        "cd sub > out && wc -l *",
        "cd sub deep && wc -l *",
        "cd 'sub'x && wc -l *",
        "wc -l * && cd sub",
        "mkdir new && wc -l *",
        "mkdir new && cd new; wc -l *",
        "mkdir new && cd other && wc -l *",
        "mkdir new/deep && cd new && wc -l *",
        "mkdir $x && cd new && wc -l *",
        "mkdir -m 0 new && cd new && wc -l *",
        "mkdir new || cd new && wc -l *",
        "mkdir new & cd new && wc -l *",
        "mkdir file && cd file && wc -l *",
        # A mkdir that fails skips the cd, and what is no part of its chain runs all the same.
        "mkdir -p sub && cd sub; wc -l *",
        "mkdir sub && cd sub && wc -l x; cat *",
        "mkdir sub && cd sub && wc -l x\ncat *",
        "mkdir no/deep && cd no/deep && wc -l x; cat *",
        "mkdir no/deep && cd no/deep && wc -l x || cat *",
        "mkdir new && cd new && wc -l x & cat *",
        "mkdir new; cd new && wc -l x; cat *",
        "mkdir new && cd sub; cat *",
        "mkdir new && cd sub && ls; cat *",
        "mkdir -p new && cd new && ls || cat *",
        "(mkdir sub && cd sub && ls; cat *)",
        # What follows may be back in the folder the command started in.
        "(cd sub && ls); wc -l *",
        "(cd sub && ls) && (wc -l *)",
        "cd sub && cd - && wc -l *",
        "cd sub && cd '-' && wc -l *",
        "cd sub && cd -- - && wc -l *",
        'cd sub && cd "$back" && wc -l *',
        "cd sub && cd $OLDPWD && wc -l *",
        "cd sub && wc -l ~-/*",
        'cd sub && wc -l "$OLDPWD"/*',
        "cd sub && pushd deep && popd && wc -l *",
        "cd sub && env -C $x wc -l *",
        "cd sub && git -C `x` grep y -- *",
        # A folder of CDPATH comes before the one the command is in.
        "cd sub && CDPATH=/x cd deep && wc -l *",
    ],
)
def test_no_certain_folder(start: Path, command: str) -> None:
    assert after_leading_moves(command, str(start)) is None


def test_a_relative_folder_without_a_start_is_not_certain() -> None:
    assert after_leading_moves("cd sub && wc -l *", None) is None


def test_a_folder_that_may_not_be_entered_is_not_certain(
    start: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("os.access", lambda _path, _mode: False)
    assert after_leading_moves("cd sub && wc -l *", str(start)) is None
