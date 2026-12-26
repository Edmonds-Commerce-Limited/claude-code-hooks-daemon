"""``retire-tag``: a local tag goes only when it holds nothing the default branch lacks (#957)."""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.tag_retire import judge_tag, retire_tag

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit(repo: Path, name: str, text: str) -> str:
    (repo / name).write_text(text)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", f"write {name}")
    return _git(repo, "rev-parse", "HEAD")


def _tags(repo: Path) -> list[str]:
    return _git(repo, "tag", "--list").split()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone on `main`, pushed, with one commit."""
    origin = tmp_path / "origin.git"
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    _git(root, "remote", "add", "origin", str(origin))
    _commit(root, "a.txt", "a\n")
    _git(root, "push", "-q", "-u", "origin", "main")
    return root


@pytest.fixture
def side(repo: Path) -> str:
    """A commit no branch holds, tagged `hold/x`; HEAD is back on main."""
    _git(repo, "switch", "-q", "--detach")
    tip = _commit(repo, "side.txt", "side\n")
    _git(repo, "tag", "-a", "hold/x", "-m", "hold it")
    _git(repo, "switch", "-q", "main")
    return tip


def test_a_tag_on_the_default_branch_goes(repo: Path) -> None:
    _git(repo, "tag", "-a", "hold/empty", "-m", "hold it")
    held = _git(repo, "rev-parse", "refs/tags/hold/empty")
    decision = judge_tag(repo, "hold/empty", BranchesConfig())
    assert decision.allowed, decision.refusal
    assert decision.holder == "main"
    assert decision.object_id == held
    assert _tags(repo) == ["hold/empty"]
    assert retire_tag(repo, decision) is None
    assert _tags(repo) == []
    _git(repo, "tag", "hold/empty", held)
    assert _git(repo, "cat-file", "-t", "hold/empty") == "tag"


def test_a_lightweight_tag_goes_too(repo: Path) -> None:
    _git(repo, "tag", "hold/light")
    decision = judge_tag(repo, "hold/light", BranchesConfig())
    assert decision.allowed, decision.refusal
    assert retire_tag(repo, decision) is None
    assert _tags(repo) == []


def test_a_tag_whose_merge_would_change_nothing_goes(repo: Path, side: str) -> None:
    _commit(repo, "earlier.txt", "earlier\n")
    _commit(repo, "side.txt", "side\n")
    _git(repo, "push", "-q", "origin", "main")
    decision = judge_tag(repo, "hold/x", BranchesConfig())
    assert decision.allowed, decision.refusal
    assert decision.commit == side
    assert "merging it into main changes nothing" in decision.proof


def test_a_merge_and_a_fix_the_default_already_carries_go(repo: Path) -> None:
    _commit(repo, "fix.txt", "one\ntwo\nthree\n")
    _git(repo, "switch", "-q", "--detach", "HEAD~1")
    _commit(repo, "a.txt", "a fixed\n")
    _git(repo, "merge", "-q", "--no-ff", "-m", "take main in", "main")
    _commit(repo, "fix.txt", "one\n2\nthree\n")
    _git(repo, "tag", "hold/fix")
    _git(repo, "switch", "-q", "main")
    (repo / "a.txt").write_text("a fixed\n")
    (repo / "fix.txt").write_text("one\n2\nthree\n")
    _git(repo, "commit", "-q", "-a", "-m", "both fixes")
    _commit(repo, "later.txt", "later\n")
    _git(repo, "push", "-q", "origin", "main")
    decision = judge_tag(repo, "hold/fix", BranchesConfig())
    assert decision.allowed, decision.refusal
    assert "changes nothing" in decision.proof


def test_work_that_was_taken_back_on_the_tag_stays(repo: Path) -> None:
    _git(repo, "switch", "-q", "--detach")
    held = _commit(repo, "idea.txt", "idea\n")
    _git(repo, "revert", "--no-edit", "HEAD")
    _git(repo, "tag", "hold/idea")
    _git(repo, "switch", "-q", "main")
    decision = judge_tag(repo, "hold/idea", BranchesConfig())
    assert not decision.allowed
    assert held in decision.remaining


@pytest.mark.parametrize(
    ("attribute", "settings"),
    [
        ("a.txt merge=keep", {"merge.keep.driver": "true"}),
        ("a.txt merge=Keep.Ours", {"merge.Keep.Ours.driver": "true"}),
        ("", {"merge.keep.driver": "true", "merge.default": "keep"}),
    ],
)
def test_a_merge_driver_is_no_witness(repo: Path, attribute: str, settings: dict[str, str]) -> None:
    _commit(repo, ".gitattributes", f"{attribute}\n")
    _git(repo, "switch", "-q", "--detach")
    _commit(repo, "a.txt", "from the tag\n")
    _git(repo, "tag", "hold/a")
    _git(repo, "switch", "-q", "main")
    _commit(repo, "a.txt", "from main\n")
    _git(repo, "push", "-q", "origin", "main")
    for key, value in settings.items():
        _git(repo, "config", key, value)
    assert not judge_tag(repo, "hold/a", BranchesConfig()).allowed


def test_the_union_driver_is_no_witness(repo: Path) -> None:
    _commit(repo, ".gitattributes", "a.txt merge=union\n")
    _commit(repo, "a.txt", "one\ntwo\n")
    _git(repo, "switch", "-q", "--detach")
    _commit(repo, "a.txt", "one\n")
    _git(repo, "tag", "hold/a")
    _git(repo, "switch", "-q", "main")
    _commit(repo, "a.txt", "one\nTWO\n")
    _git(repo, "push", "-q", "origin", "main")
    assert not judge_tag(repo, "hold/a", BranchesConfig()).allowed


def test_a_tag_with_work_of_its_own_stays(repo: Path, side: str) -> None:
    decision = judge_tag(repo, "hold/x", BranchesConfig())
    assert not decision.allowed
    assert decision.remaining == (side,)
    assert "holds 1 commit main lacks" in (decision.refusal or "")


def test_a_tag_that_conflicts_with_the_default_stays(repo: Path, side: str) -> None:
    _commit(repo, "side.txt", "other\n")
    _git(repo, "push", "-q", "origin", "main")
    assert not judge_tag(repo, "hold/x", BranchesConfig()).allowed


def test_work_that_is_on_main_only_here_proves_nothing(repo: Path, side: str) -> None:
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "hold/x")
    decision = judge_tag(repo, "hold/x", BranchesConfig())
    assert not decision.allowed
    assert decision.remaining == (side,)


def test_an_integration_line_holds_it(repo: Path, side: str) -> None:
    _git(repo, "push", "-q", "origin", f"{side}:refs/heads/line/one")
    _git(repo, "fetch", "-q", "origin")
    assert not judge_tag(repo, "hold/x", BranchesConfig()).allowed
    config = BranchesConfig(integration_lines=["line/*"])
    decision = judge_tag(repo, "hold/x", config)
    assert decision.allowed, decision.refusal
    assert decision.holder == "line/one"


def test_a_line_the_remote_has_moved_proves_nothing(repo: Path, side: str) -> None:
    _git(repo, "push", "-q", "origin", f"{side}:refs/heads/line/one")
    _git(repo, "fetch", "-q", "origin")
    origin = _git(repo, "remote", "get-url", "origin")
    _git(Path(origin), "update-ref", "refs/heads/line/one", "refs/heads/main")
    config = BranchesConfig(integration_lines=["line/*"])
    assert not judge_tag(repo, "hold/x", config).allowed


def test_a_published_tag_stays(repo: Path) -> None:
    _git(repo, "tag", "v1.0.0")
    _git(repo, "push", "-q", "origin", "v1.0.0")
    decision = judge_tag(repo, "v1.0.0", BranchesConfig())
    assert not decision.allowed
    assert "published on origin" in (decision.refusal or "")


def test_an_unreadable_remote_stays(repo: Path) -> None:
    _git(repo, "tag", "hold/empty")
    _git(repo, "remote", "set-url", "origin", str(repo / "gone.git"))
    decision = judge_tag(repo, "hold/empty", BranchesConfig())
    assert not decision.allowed
    assert "could not be read" in (decision.refusal or "")


def test_a_default_that_was_not_fetched_stays(repo: Path) -> None:
    _git(repo, "tag", "hold/empty")
    _commit(repo, "b.txt", "b\n")
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    decision = judge_tag(repo, "hold/empty", BranchesConfig())
    assert not decision.allowed
    assert "git fetch origin" in (decision.refusal or "")


def test_a_repository_with_no_remote_uses_its_own_default(repo: Path, side: str) -> None:
    _git(repo, "tag", "hold/empty")
    _git(repo, "remote", "remove", "origin")
    assert judge_tag(repo, "hold/empty", BranchesConfig()).allowed
    assert not judge_tag(repo, "hold/x", BranchesConfig()).allowed


@pytest.mark.parametrize("name", ["absent", "main", "", "-d"])
def test_a_name_that_is_no_tag_is_refused(repo: Path, name: str) -> None:
    decision = judge_tag(repo, name, BranchesConfig())
    assert not decision.allowed
    assert "no local tag" in (decision.refusal or "")


def test_a_tag_of_a_file_is_refused(repo: Path) -> None:
    _git(repo, "tag", "hold/blob", "HEAD:a.txt")
    decision = judge_tag(repo, "hold/blob", BranchesConfig())
    assert not decision.allowed
    assert "does not point to a commit" in (decision.refusal or "")


def test_a_tag_that_moved_since_the_proof_stays(repo: Path, side: str) -> None:
    _git(repo, "tag", "hold/empty")
    decision = judge_tag(repo, "hold/empty", BranchesConfig())
    _git(repo, "tag", "-f", "hold/empty", side)
    assert retire_tag(repo, decision) is not None
    assert "hold/empty" in _tags(repo)


def test_a_refused_tag_is_never_removed(repo: Path, side: str) -> None:
    decision = judge_tag(repo, "hold/x", BranchesConfig())
    with pytest.raises(ValueError, match="not proven"):
        retire_tag(repo, decision)
    assert _tags(repo) == ["hold/x"]
