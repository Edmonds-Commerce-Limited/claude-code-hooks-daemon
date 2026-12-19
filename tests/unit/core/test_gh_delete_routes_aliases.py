"""gh repo sync --force, gh aliases and the guarded route a refusal names."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteUnreadable,
    gh_delete_routes,
    names_a_gh_delete,
)

_CANONICAL_PR = "pr close --delete-branch -R github.com/a/b"


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty gh config directory, so the reader's own configuration is never consulted."""
    directory = tmp_path / "ghconfig"
    directory.mkdir()
    monkeypatch.setenv("GH_CONFIG_DIR", str(directory))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return directory


def _aliases(directory: Path, text: str) -> None:
    (directory / "config.yml").write_text(text)


@pytest.mark.parametrize(
    "command",
    [
        "gh repo sync --force",
        "gh repo sync a/b --force",
        "gh repo sync --force=true a/b",
        "gh repo sync -b main --force",
        "gh repo sync -f",
        "gh repo sync -bf main",
        "gh repo sync a/b --force=$F",
        "gh -R a/b repo sync --force",
    ],
)
def test_a_forced_repo_sync_is_refused_naming_the_guarded_routes(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable, match="git push") as refusal:
        gh_delete_routes(command)
    assert "git merge" in str(refusal.value)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh repo view a/b",
        "gh repo clone a/b -- --force",
    ],
)
def test_a_repo_command_without_a_sync_is_no_route(command: str) -> None:
    assert gh_delete_routes(command) == []


@pytest.mark.parametrize(
    "command",
    ["gh repo sync", "gh repo sync a/b -b main", "echo gh repo sync --force"],
)
def test_any_repo_sync_is_refused_as_a_whole_command(command: str) -> None:
    """Accepted over-refusal: only a forced sync moves a branch, but the token is `repo sync`."""
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)


@pytest.mark.parametrize(
    "command",
    [
        "gh alias set rmb 'pr close --delete-branch' && gh rmb 3",
        "gh alias set x 'pr list'; gh x",
        "gh alias import f.yml && gh pr list",
        "gh alias delete x; gh pr list",
        "gh alias set x 'pr list' && true && gh issue list",
    ],
)
def test_a_command_that_defines_an_alias_and_runs_gh_after_it_is_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable, match="not exactly one simple"):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh alias set x 'pr list'",
        "gh alias import aliases.yml",
        "gh issue list && gh alias set x 'pr list'",
    ],
)
def test_any_command_writing_an_alias_is_refused(command: str) -> None:
    # `gh alias list` writes nothing and is allowed (#757): see
    # test_gh_delete_routes_alias_list_and_text_receivers.py.
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)


def test_an_alias_that_expands_to_the_canonical_delete_is_a_route(config_dir: Path) -> None:
    _aliases(config_dir, f"aliases:\n  rmb: {_CANONICAL_PR}\n")
    (route,) = gh_delete_routes("gh rmb 3")
    assert route.kind == "pr-close"
    assert route.repository == "a/b"
    assert route.selector == "3"


def test_an_alias_with_a_positional_placeholder_is_expanded(config_dir: Path) -> None:
    _aliases(
        config_dir,
        "aliases:\n  del: api --hostname github.com -X DELETE repos/a/b/git/refs/heads/$1\n",
    )
    (route,) = gh_delete_routes("gh del topic")
    assert route.kind == "api"
    assert route.ref == "topic"


@pytest.mark.parametrize(
    "alias",
    [
        "pr merge -d",
        "pr close --delete-branch",
        "api -X DELETE repos/a/b/git/refs/heads/x --silent",
        "api -X PATCH repos/a/b/git/refs/heads/x -F force=true",
        "repo sync --force",
    ],
)
def test_an_alias_whose_expansion_could_trigger_is_judged_as_typed(
    config_dir: Path, alias: str
) -> None:
    _aliases(config_dir, f"aliases:\n  bad: {alias}\n")
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("gh bad 3")


@pytest.mark.parametrize("alias", ["pr checkout", "issue list --limit 5", "pr list"])
def test_an_alias_whose_expansion_cannot_trigger_is_no_route(config_dir: Path, alias: str) -> None:
    _aliases(config_dir, f"aliases:\n  co: {alias}\n")
    assert gh_delete_routes("gh co 3") == []


@pytest.mark.parametrize(
    "alias",
    [
        "'!gh api -X DELETE repos/a/b/git/refs/heads/$1'",
        "'!gh pr merge $1 --delete-branch -R a/b'",
        "'!gh $1 close'",
        "'!gh repo sync --force'",
        "'!eval $1'",
        "'!(gh pr close 1 -d)'",
    ],
)
def test_a_shell_alias_that_could_trigger_or_cannot_be_judged_is_refused(
    config_dir: Path, alias: str
) -> None:
    _aliases(config_dir, f"aliases:\n  sh: {alias}\n")
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("gh sh topic")


@pytest.mark.parametrize("command", ["gh hi there", "gh hi", "gh -R a/b hi x"])
def test_a_shell_alias_is_always_refused_naming_it_and_the_direct_command(
    config_dir: Path, command: str
) -> None:
    _aliases(config_dir, "aliases:\n  hi: '!echo hello $1'\n")
    with pytest.raises(GhDeleteUnreadable, match="`gh hi` is a shell alias") as refusal:
        gh_delete_routes(command)
    assert "directly" in str(refusal.value)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh cs delete -c x",
        "gh codespace delete -c x",
        "gh ext remove x",
        "gh extension list",
        "gh rs list",
        "gh ruleset list",
        "gh at verify x",
        "gh attestation verify x",
        "gh environment",
        "gh formatting",
        "gh mintty",
        "gh exit-codes",
        "gh reference",
        "gh actions",
        "gh cache delete x",
    ],
)
def test_every_built_in_and_its_alias_is_no_route_with_unreadable_config(command: str) -> None:
    assert gh_delete_routes(command) == []


def test_a_trigger_token_in_a_later_statement_is_refused_as_a_whole_command() -> None:
    """Accepted over-refusal: the `-d` of `ls` is a trigger token next to a `gh` token."""
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("gh dash && ls -d x")


def test_an_unreadable_config_still_judges_the_gh_steps_own_arguments() -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("gh dash pr && ls")


@pytest.mark.parametrize("subcommand", ["pr", "api", "issue", "repo"])
def test_a_built_in_is_never_read_as_an_alias(config_dir: Path, subcommand: str) -> None:
    _aliases(config_dir, f"aliases:\n  {subcommand}: pr close --delete-branch -R a/b\n")
    assert gh_delete_routes(f"gh {subcommand} list") == []


def test_a_name_that_is_no_alias_is_an_extension_and_no_route(config_dir: Path) -> None:
    _aliases(config_dir, "aliases:\n  co: pr checkout\n")
    assert gh_delete_routes("gh myext do-it --force") == []


@pytest.mark.parametrize(
    "content", [None, "aliases: [unclosed", "- just\n- a list\n", "aliases: 3"]
)
@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("gh myext do-it", False),
        ("gh myext --verbose x", False),
        ("gh myext pr x", True),
        ("gh myext api x", True),
        ("gh myext repo x", True),
        ("gh myext -d", True),
        ("gh myext delete x", True),
        ("gh myext --delete-branch", True),
        ("gh myext refs/heads/x", True),
        ("gh myext x && git push origin --delete t", True),
        ("gh myext do-it && ls -d x", True),
    ],
)
def test_a_name_with_no_readable_config_is_allowed_only_without_a_trigger_token(
    config_dir: Path, content: str | None, command: str, refused: bool
) -> None:
    if content is not None:
        _aliases(config_dir, content)
    if refused:
        with pytest.raises(GhDeleteUnreadable):
            gh_delete_routes(command)
    else:
        assert gh_delete_routes(command) == []


def test_the_config_is_read_from_the_home_directory_without_a_config_dir(
    config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GH_CONFIG_DIR")
    home_config = tmp_path / "home" / ".config" / "gh"
    home_config.mkdir(parents=True)
    _aliases(home_config, "aliases:\n  bad: pr merge -d\n")
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("gh bad 3")


def test_a_config_dir_set_inside_the_command_is_not_trusted(config_dir: Path) -> None:
    _aliases(config_dir, "aliases:\n  co: pr checkout\n")
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes("GH_CONFIG_DIR=/x gh co pr")


@pytest.mark.parametrize(
    "command",
    [
        "( gh pr merge 1 -d ) ; echo $'it\\'s'",
        "gh pr merge 1 -d; echo $'it\\'s'",
    ],
)
def test_an_unsplittable_command_naming_gh_is_refused_as_not_judgeable(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable, match="could not be split"):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


def test_an_unsplittable_command_with_no_delete_marker_is_no_delete() -> None:
    command = "echo $'it\\'s'; gh issue list"
    with pytest.raises(GhDeleteUnreadable, match="could not be split"):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", ["echo $'it\\'s'", "echo it's", "ghost $'it\\'s'"])
def test_an_unsplittable_command_without_gh_is_unaffected(command: str) -> None:
    assert gh_delete_routes(command) == []


_MOVE = 'mutation { updateRefs(input: {repositoryId: "r", refUpdates: []}) { clientMutationId } }'
_DELETE = 'mutation { deleteRef(input: {refId: "a"}) { clientMutationId } }'


def test_a_graphql_move_names_git_push_not_the_delete_route() -> None:
    with pytest.raises(GhDeleteUnreadable) as refusal:
        gh_delete_routes(f"gh api graphql -f query='{_MOVE}'")
    assert "moves" in str(refusal.value)
    assert "`git push`" in str(refusal.value)
    assert "delete-branch" not in str(refusal.value)


def test_a_graphql_delete_names_the_delete_route() -> None:
    with pytest.raises(GhDeleteUnreadable) as refusal:
        gh_delete_routes(f"gh api graphql -f query='{_DELETE}'")
    assert "deletes" in str(refusal.value)
    assert "delete-branch --remote-only" in str(refusal.value)
