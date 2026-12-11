"""Tests for squash_routes: the command shapes that squash history (issue #629).

A squash merge is one route to collapsing a topic's commits into new shas. The
others are local: an autosquash or scripted interactive rebase, a fixup/squash
commit made for one, and a reset followed by a commit. Each is read from the
git invocations a command really runs, so a mention in an ``echo`` or a commit
message is data, not a route.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.squash_routes import (
    SquashRoute,
    ambiguous_reset_invocations,
    squash_route,
)


class TestRebaseRoutes:
    @pytest.mark.parametrize(
        "command",
        [
            "git rebase --autosquash main",
            "git rebase -i --autosquash main",
            "git -C sub rebase --autosquash main",
            "git -c rebase.autosquash=true rebase -i main",
            "git -c rebase.autoSquash=true rebase main",
            "GIT_SEQUENCE_EDITOR='sed -i s/pick/squash/' git rebase -i HEAD~3",
            "env GIT_SEQUENCE_EDITOR=true git rebase -i main",
            "export GIT_SEQUENCE_EDITOR=true; git rebase -i main",
            "git -c sequence.editor=true rebase -i main",
            "bash -c 'git rebase --autosquash main'",
        ],
    )
    def test_rebase_route_is_found(self, command: str) -> None:
        assert squash_route(command) is SquashRoute.REBASE

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase main",
            "git rebase origin/main",
            "git rebase --no-autosquash main",
            "git rebase --continue",
            "git rebase --abort",
            "git rebase --exec 'make test' main",
            "git rebase --exec='make test' main",
            "git rebase -x 'make test' main",
            "echo git rebase --autosquash main",
            "git commit -m 'never use git rebase --autosquash'",
        ],
    )
    def test_plain_rebase_and_mentions_are_not_routes(self, command: str) -> None:
        assert squash_route(command) is None


class TestCommitRoutes:
    @pytest.mark.parametrize(
        "command",
        [
            "git commit --fixup=abc123",
            "git commit --fixup abc123",
            "git commit --fixup=amend:abc123",
            "git commit --squash=abc123",
            "git commit --squash abc123",
            "git commit --fix=abc123",
            "git add -A && git commit --fixup HEAD~2",
        ],
    )
    def test_fixup_and_squash_commits_are_routes(self, command: str) -> None:
        assert squash_route(command) is SquashRoute.COMMIT

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m 'fix the thing'",
            "git commit -m 'mention --fixup=abc'",
            "echo git commit --fixup=abc",
            "git commit --amend --no-edit",
        ],
    )
    def test_ordinary_commits_are_not_routes(self, command: str) -> None:
        assert squash_route(command) is None


class TestResetRoutes:
    @pytest.mark.parametrize(
        "command",
        [
            "git reset --soft HEAD~3 && git commit -m 'all in one'",
            "git reset --soft main; git commit -m squashed",
            "git reset --mixed HEAD~2 && git add -A && git commit -m one",
            "git reset HEAD~4 && git add -A && git commit -m one",
            "git reset --soft $(git merge-base HEAD main) && git commit -m one",
            "cd sub && git reset --soft abc1234 && git commit -m one",
            "git reset --soft HEAD~3",
            "git reset --soft origin/main",
            "git reset --mixed origin/main",
            "git reset HEAD~1",
            "git reset abc1234",
            "git commit -m one && git reset --soft HEAD~1",
        ],
    )
    def test_reset_moving_the_tip_is_a_route_on_any_branch(self, command: str) -> None:
        assert squash_route(command) is SquashRoute.RESET

    @pytest.mark.parametrize(
        "command",
        [
            "git reset && git add a.py && git commit -m one",
            "git reset HEAD a.py && git commit -m one",
            "git reset a.py && git commit -m one",
            "git reset --soft HEAD && git commit -m one",
            "git reset",
            "git reset HEAD",
            "git reset -- a.py",
            "git reset HEAD -- a.py",
            "git reset --soft",
            "git reset --hard HEAD~1",
            "echo git reset --soft HEAD~3 && git commit -m one",
        ],
    )
    def test_reset_shapes_that_are_not_routes(self, command: str) -> None:
        assert squash_route(command) is None


class TestAmbiguousResetInvocations:
    def test_mode_less_reset_to_a_word_is_returned_with_the_word(self) -> None:
        found = ambiguous_reset_invocations("git -C sub reset origin/main")
        assert [(run.arguments, word) for run, word in found] == [(("origin/main",), "origin/main")]

    @pytest.mark.parametrize(
        "command",
        [
            "git reset",
            "git reset HEAD",
            "git reset -- a.py",
            "git reset --soft origin/main",
            "git reset HEAD~1",
            "echo git reset origin/main",
        ],
    )
    def test_unambiguous_resets_are_not_returned(self, command: str) -> None:
        assert ambiguous_reset_invocations(command) == []
