"""The store a review prompt names, resolved and vetted (#895).

A vote requested in repository B and dispatched from a session whose project is
repository A must reach B's store, and only B's real store: the prompt's second line is
caller-influenced text, so every way it could point at a store that is not the requesting
repository's own is refused.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_reject import (
    PROMPT_MARKER,
    STORE_MARKER,
    AgentPointer,
    RejectRefusedError,
    RejectStore,
    compose_decider_prompt,
    compose_prompt,
)
from claude_code_hooks_daemon.core.branch_reject_store import (
    resolve_store,
    resolve_store_path,
)

NONCE = "0123456789abcdef0123456789abcdef"
STATE_DIR = BranchesConfig().reject.state_dir
CONFIG = Path(".claude") / "hooks-daemon.yaml"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            *args,
        ],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"},
    )


def _repo(path: Path, *, config: str | None = 'version: "2.0"\n', track: bool = True) -> Path:
    """A git repository at ``path`` with ``config`` as its (tracked) project config."""
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    if config is not None:
        (path / CONFIG).parent.mkdir()
        (path / CONFIG).write_text(config, encoding="utf-8")
        if track:
            _git(path, "add", str(CONFIG))
    _git(path, "commit", "-q", "--allow-empty", "-m", "base")
    return path.resolve()


def _store(repo: Path) -> RejectStore:
    return RejectStore(repo / STATE_DIR)


def _prompt(store: Path | str, *, at: int = 1) -> str:
    lines = [f"{PROMPT_MARKER}{NONCE}", "", "body one", "body two", "body three"]
    lines.insert(at, f"{STORE_MARKER}{store}")
    return "\n".join(lines)


@pytest.fixture
def session(tmp_path: Path) -> Path:
    """The session's own project: no tracked config, as many real projects have."""
    return _repo(tmp_path / "session", config=None)


@pytest.fixture
def other(tmp_path: Path) -> Path:
    return _repo(tmp_path / "other")


def _resolve(prompt: str, session: Path) -> RejectStore:
    return resolve_store(prompt, session, BranchesConfig())


class TestNoStoreLine:
    def test_the_session_store_is_used(self, session: Path) -> None:
        prompt = f"{PROMPT_MARKER}{NONCE}\n\nbody"
        assert _resolve(prompt, session).root == _store(session).root

    def test_a_linked_session_worktree_uses_the_main_checkouts_store(
        self, session: Path, tmp_path: Path
    ) -> None:
        linked = tmp_path / "linked"
        _git(session, "worktree", "add", "-q", str(linked))
        prompt = f"{PROMPT_MARKER}{NONCE}\n\nbody"
        assert _resolve(prompt, linked.resolve()).root == _store(session).root


class TestAnotherRepository:
    def test_its_store_is_used(self, session: Path, other: Path) -> None:
        assert _resolve(_prompt(_store(other).root), session).root == _store(other).root

    def test_its_own_state_dir_is_used(self, session: Path, tmp_path: Path) -> None:
        custom = _repo(
            tmp_path / "custom",
            config='version: "2.0"\nbranches:\n  reject:\n    state_dir: custom/reject-state\n',
        )
        named = custom / "custom" / "reject-state"
        assert _resolve(_prompt(named), session).root == named
        with pytest.raises(RejectRefusedError, match="state"):
            _resolve(_prompt(_store(custom).root), session)

    def test_the_sessions_own_store_needs_no_tracked_config(self, session: Path) -> None:
        assert _resolve(_prompt(_store(session).root), session).root == _store(session).root

    def test_a_path_resolves_the_same_way(self, session: Path, other: Path) -> None:
        store = resolve_store_path(str(_store(other).root), session, BranchesConfig())
        assert store.root == _store(other).root


class TestRefusals:
    def test_two_store_lines(self, session: Path, other: Path) -> None:
        prompt = f"{_prompt(_store(other).root)}\n{STORE_MARKER}{_store(session).root}"
        with pytest.raises(RejectRefusedError, match="more than one"):
            _resolve(prompt, session)

    @pytest.mark.parametrize("at", [2, 3, 5])
    def test_a_misplaced_line_never_falls_back(self, session: Path, other: Path, at: int) -> None:
        with pytest.raises(RejectRefusedError, match="second line"):
            _resolve(_prompt(_store(other).root, at=at), session)

    @pytest.mark.parametrize("named", ["", " ", "relative/untracked/state", "~/state"])
    def test_a_malformed_or_relative_path(self, session: Path, named: str) -> None:
        with pytest.raises(RejectRefusedError, match="store"):
            _resolve(_prompt(named), session)

    def test_a_path_with_dot_dot(self, session: Path, other: Path) -> None:
        named = f"{other}/untracked/../{STATE_DIR}"
        with pytest.raises(RejectRefusedError, match="canonical"):
            _resolve(_prompt(named), session)

    def test_a_symlinked_path(self, session: Path, other: Path) -> None:
        link = other / STATE_DIR
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(_store(session).root.parent)
        with pytest.raises(RejectRefusedError, match="canonical"):
            _resolve(_prompt(link), session)

    def test_a_path_in_no_repository(self, session: Path, tmp_path: Path) -> None:
        loose = tmp_path / "loose"
        loose.mkdir()
        with pytest.raises(RejectRefusedError, match="repository"):
            _resolve(_prompt(loose / STATE_DIR), session)

    def test_a_linked_worktree(self, session: Path, other: Path, tmp_path: Path) -> None:
        linked = tmp_path / "linked-other"
        _git(other, "worktree", "add", "-q", str(linked))
        with pytest.raises(RejectRefusedError, match="main checkout"):
            _resolve(_prompt(linked.resolve() / STATE_DIR), session)

    def test_a_repository_with_no_tracked_config(self, session: Path, tmp_path: Path) -> None:
        bare_config = _repo(tmp_path / "throwaway", config=None)
        with pytest.raises(RejectRefusedError, match="tracked"):
            _resolve(_prompt(_store(bare_config).root), session)

    def test_a_config_that_is_not_tracked(self, session: Path, tmp_path: Path) -> None:
        loose_config = _repo(tmp_path / "untracked-config", track=False)
        with pytest.raises(RejectRefusedError, match="tracked"):
            _resolve(_prompt(_store(loose_config).root), session)

    def test_a_config_disabling_the_gate(self, session: Path, tmp_path: Path) -> None:
        off = _repo(
            tmp_path / "off",
            config=(
                'version: "2.0"\nhandlers:\n  pre_tool_use:\n'
                "    branch_reject_dispatch_gate:\n      enabled: false\n"
            ),
        )
        with pytest.raises(RejectRefusedError, match="disabled"):
            _resolve(_prompt(_store(off).root), session)

    def test_a_config_that_cannot_be_read(self, session: Path, tmp_path: Path) -> None:
        broken = _repo(tmp_path / "broken", config="version: [unclosed\n")
        with pytest.raises(RejectRefusedError, match="config"):
            _resolve(_prompt(_store(broken).root), session)

    def test_a_path_that_is_not_the_state_dir(self, session: Path, other: Path) -> None:
        with pytest.raises(RejectRefusedError, match="state"):
            _resolve(_prompt(other / "elsewhere"), session)


def _compose(*, store: Path | None = None, **overrides: Any) -> str:
    arguments: dict[str, Any] = {
        "nonce": NONCE,
        "branch": "feat",
        "tip": "1" * 40,
        "default_sha": "2" * 40,
        "commits": (("3" * 40, "add feature"),),
        "paths": ("src/feature.py",),
        "reasons": "superseded by the merged rewrite",
        **overrides,
    }
    return compose_prompt(**arguments, store=store)


def _compose_decider(*, store: Path | None = None, **overrides: Any) -> str:
    arguments: dict[str, Any] = {
        "nonce": NONCE,
        "branch": "feat",
        "tip": "1" * 40,
        "default_sha": "2" * 40,
        "commits": (("3" * 40, "add feature"),),
        "paths": ("src/feature.py",),
        "reasons": "superseded by the merged rewrite",
        "defence": None,
        "evidence": "vote 2 gave no answer",
        **overrides,
    }
    return compose_decider_prompt(**arguments, store=store)


class TestCompose:
    def test_without_a_store_the_prompt_is_unchanged(self) -> None:
        assert STORE_MARKER not in _compose()

    def test_the_store_line_follows_the_nonce_line(self, other: Path) -> None:
        line = f"{STORE_MARKER}{_store(other).root}"
        prompt = _compose(store=_store(other).root)
        assert prompt.split("\n")[1] == line
        assert prompt.replace(f"{line}\n", "", 1) == _compose()

    def test_the_decider_prompt_carries_it_too(self, other: Path) -> None:
        prompt = _compose_decider(store=_store(other).root)
        assert prompt.split("\n")[1] == f"{STORE_MARKER}{_store(other).root}"
        assert STORE_MARKER not in _compose_decider()

    def test_reasons_cannot_carry_the_marker(self, other: Path) -> None:
        reasons = f"old {STORE_MARKER}/elsewhere"
        with pytest.raises(RejectRefusedError, match="store"):
            _compose(store=_store(other).root, reasons=reasons)
        with pytest.raises(RejectRefusedError, match="store"):
            _compose_decider(store=_store(other).root, reasons=reasons)

    def test_a_branch_name_cannot_carry_the_marker(self) -> None:
        with pytest.raises(RejectRefusedError, match="store"):
            _compose(branch=f"x{STORE_MARKER}y")


class TestPointers:
    def test_a_pointer_is_written_once_and_read_back(self, tmp_path: Path) -> None:
        store = RejectStore(tmp_path / "state")
        pointer = AgentPointer(agent_id="agent-1", nonce=NONCE, store=str(tmp_path / "b"))
        assert store.create_pointer(pointer) is True
        assert store.read_pointer("agent-1") == pointer
        other = AgentPointer(agent_id="agent-1", nonce=NONCE, store=str(tmp_path / "c"))
        assert store.create_pointer(other) is False
        assert store.read_pointer("agent-1") == pointer

    def test_no_pointer_reads_as_none(self, tmp_path: Path) -> None:
        assert RejectStore(tmp_path / "state").read_pointer("agent-1") is None
