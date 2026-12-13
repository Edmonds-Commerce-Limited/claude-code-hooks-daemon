"""The GitHub routes that delete a remote branch, read out of a command line.

``git push --delete`` is not the only way to remove a branch from the remote:
``gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<name>`` does the same, and
``gh pr close|merge <n> --delete-branch`` deletes the pull request's head. This
module only READS those commands (and resolves the remote and the pull request
head they act on); the merged proof they are held to is the one
``git push --delete`` meets, applied by the destructive-git handler.

Anything that cannot be read is reported as :class:`GhDeleteUnreadable`, which a
caller treats as a refusal (fail closed).
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import unquote

from claude_code_hooks_daemon.utils.git_commit_parsing import (
    SimpleCommand,
    is_assignment_word,
    simple_commands,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, GhRunner

API: Final[str] = "api"
PR_CLOSE: Final[str] = "pr-close"
PR_MERGE: Final[str] = "pr-merge"

_GH: Final[str] = "gh"
_PR: Final[str] = "pr"
_PR_VERBS: Final[dict[str, str]] = {"close": PR_CLOSE, "merge": PR_MERGE}
#: Words that run the command after them, so a `gh` behind them is still run.
_WRAPPERS: Final[frozenset[str]] = frozenset(
    {
        "sudo",
        "doas",
        "env",
        "command",
        "exec",
        "builtin",
        "nohup",
        "time",
        "timeout",
        "nice",
        "ionice",
        "stdbuf",
        "setsid",
        "unbuffer",
        "xargs",
    }
)
#: Variables that move the repository `gh` acts on.
_REPOSITORY_VARIABLES: Final[frozenset[str]] = frozenset({"GH_REPO", "GH_HOST"})

#: `gh api` options that take a value, as a letter (`-X`) or a name (`--method`).
_API_VALUE_LETTERS: Final[str] = "XHfFqtp"
_API_VALUE_NAMES: Final[frozenset[str]] = frozenset(
    {
        "--method",
        "--header",
        "--raw-field",
        "--field",
        "--input",
        "--jq",
        "--template",
        "--preview",
        "--cache",
        "--hostname",
    }
)
_METHOD_LETTER: Final[str] = "X"
_METHOD_NAME: Final[str] = "--method"
_DELETE_METHOD: Final[str] = "DELETE"
_REFS_PATH: Final[str] = "git/refs"

#: `gh pr close|merge` options that take a value.
_PR_VALUE_LETTERS: Final[str] = "cRtbFA"
_PR_VALUE_NAMES: Final[frozenset[str]] = frozenset(
    {
        "--repo",
        "--comment",
        "--subject",
        "--body",
        "--body-file",
        "--author-email",
        "--match-head-commit",
    }
)
_REPO_LETTER: Final[str] = "R"
_REPO_NAME: Final[str] = "--repo"
_DELETE_BRANCH_NAME: Final[str] = "--delete-branch"
_DELETE_BRANCH_LETTER: Final[str] = "d"
_FALSE_VALUES: Final[frozenset[str]] = frozenset({"false", "0", "f", "no"})

_OWNER_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_.-]+")
_OWNER_PLACEHOLDERS: Final[frozenset[str]] = frozenset({"{owner}", ":owner"})
_REPO_PLACEHOLDERS: Final[frozenset[str]] = frozenset({"{repo}", ":repo"})
_ENDPOINT: Final[re.Pattern[str]] = re.compile(
    r"(?:https?://[^/]+(?:/api/v3)?)?/?repos/([^/]+)/([^/]+)/git/refs/(.*)"
)
_REPOSITORY_FLAG: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
#: A remote URL that names a hosted repository: `https://host/owner/name` or `git@host:owner/name`.
_REMOTE_URL: Final[re.Pattern[str]] = re.compile(
    r"(?:[a-z+]+://(?:[^@/]+@)?[^/]+/|[^@/\s]+@[^:/\s]+:)([^/\s]+)/([^/\s]+?)(?:\.git)?/?",
    re.IGNORECASE,
)
_HEADS: Final[str] = "heads/"
_TAGS: Final[str] = "tags/"
_PR_FIELDS: Final[str] = "headRefName,headRepositoryOwner,baseRefName,headRefOid"
_REMOTE_URL_KEY: Final[re.Pattern[str]] = re.compile(r"remote\.(.+)\.url")


class GhDeleteUnreadable(Exception):
    """A command that deletes a remote branch through ``gh`` cannot be read exactly."""


@dataclass(frozen=True)
class GhDeleteRoute:
    """One ``gh`` command that deletes a remote branch.

    Attributes:
        kind: ``api``, ``pr-close`` or ``pr-merge``.
        step: The simple command, with the directory it runs in.
        repository: ``owner/name`` the command names, or None for the current repository.
        ref: For ``api``, the ref as ``git push`` would name it: a branch name, or
            ``refs/tags/<name>`` for a tag.
        selector: For a pull request route, the number, URL or branch given (None: the
            pull request of the current branch).
    """

    kind: str
    step: SimpleCommand
    repository: str | None
    ref: str | None = None
    selector: str | None = None


@dataclass(frozen=True)
class PullRequestHead:
    """The head branch of a pull request, and where it lands."""

    branch: str
    owner: str
    base: str
    #: The commit the pull request's head is at, which a local copy is compared with.
    oid: str


@dataclass(frozen=True)
class RemoteTarget:
    """The configured remote a repository is, and the owner its URL names."""

    remote: str
    owner: str


def _prefix_and_arguments(words: Sequence[str]) -> tuple[list[str], list[str]] | None:
    """``(words before gh, words after gh)`` when the command runs ``gh``, else None."""
    index = 0
    while index < len(words) and is_assignment_word(words[index]):
        index += 1
    if index >= len(words):
        return None
    if posixpath.basename(words[index]) != _GH and words[index] not in _WRAPPERS:
        return None
    for position in range(index, len(words)):
        if posixpath.basename(words[position]) == _GH:
            return list(words[:position]), list(words[position + 1 :])
    return None


def _walk_options(
    arguments: Sequence[str],
    value_letters: str,
    value_names: frozenset[str],
    on_value: Callable[[str, str], None],
    on_flag: Callable[[str, str], None],
) -> tuple[list[str], bool]:
    """Split ``arguments`` into positionals, calling back for every option.

    ``on_value(option, value)`` is called for an option that takes a value (``option``
    is the letter or the long name) and ``on_flag(option, value)`` for any other
    (``value`` is ``""`` unless ``--name=value`` gave one). Returns the positionals and
    whether an option was left without its value.
    """
    positional: list[str] = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        index += 1
        if argument == "--":
            positional.extend(arguments[index:])
            break
        if argument.startswith("--"):
            name, equals, value = argument.partition("=")
            if name not in value_names:
                on_flag(name, value if equals else "")
                continue
            if not equals:
                if index >= len(arguments):
                    return positional, True
                value = arguments[index]
                index += 1
            on_value(name, value)
        elif argument.startswith("-") and len(argument) > 1:
            for offset, letter in enumerate(argument[1:], start=1):
                if letter not in value_letters:
                    on_flag(letter, "")
                    continue
                value = argument[offset + 1 :]
                if not value:
                    if index >= len(arguments):
                        return positional, True
                    value = arguments[index]
                    index += 1
                on_value(letter, value)
                break
        else:
            positional.append(argument)
    return positional, False


def _api_routes(step: SimpleCommand, arguments: list[str]) -> list[GhDeleteRoute]:
    """The routes of ``gh api <arguments>``: one per ref endpoint a DELETE names."""
    method: list[str] = []

    def on_value(option: str, value: str) -> None:
        if option in (_METHOD_LETTER, _METHOD_NAME):
            method.append(value.removeprefix("="))

    def on_flag(_option: str, _value: str) -> None:
        return None

    positional, broken = _walk_options(
        arguments, _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    names_refs = any(_REFS_PATH in argument for argument in arguments)
    if broken and names_refs:
        raise GhDeleteUnreadable("a `gh api` option is missing its value")
    if not method or method[-1].upper() != _DELETE_METHOD:
        return []
    endpoints = [endpoint for endpoint in positional if _REFS_PATH in endpoint]
    if not endpoints:
        if names_refs:
            raise GhDeleteUnreadable("a `gh api` DELETE names a git ref in no endpoint it reads")
        return []
    return [_api_route(step, endpoint) for endpoint in endpoints]


def _api_route(step: SimpleCommand, endpoint: str) -> GhDeleteRoute:
    """The route a ``gh api -X DELETE <endpoint>`` ref endpoint is."""
    found = _ENDPOINT.fullmatch(endpoint)
    if found is None:
        raise GhDeleteUnreadable(
            f"the endpoint `{endpoint}` is not a `repos/<owner>/<repo>/git/refs/` path"
        )
    owner, name, rest = found.groups()
    repository = _repository(owner, name, endpoint)
    ref_path = unquote(rest.split("?", 1)[0])
    if ref_path.startswith(_HEADS):
        ref = ref_path.removeprefix(_HEADS)
    elif ref_path.startswith(_TAGS):
        ref = f"refs/{ref_path}"
    else:
        raise GhDeleteUnreadable(f"the endpoint `{endpoint}` names no branch or tag")
    return GhDeleteRoute(API, step, repository, ref=ref)


def _repository(owner: str, name: str, where: str) -> str | None:
    """``owner/name``, or None when both are gh's placeholders for the current repository."""
    if owner in _OWNER_PLACEHOLDERS and name in _REPO_PLACEHOLDERS:
        return None
    if not (_OWNER_NAME.fullmatch(owner) and _OWNER_NAME.fullmatch(name)):
        raise GhDeleteUnreadable(f"the repository in `{where}` is not a literal owner and name")
    return f"{owner}/{name}"


def _pr_route(
    step: SimpleCommand, kind: str, arguments: list[str], before: list[str]
) -> GhDeleteRoute | None:
    """The route of ``gh pr close|merge <arguments>``, or None without ``--delete-branch``."""
    state: dict[str, str | bool] = {"delete": False, "repository": ""}

    def on_value(option: str, value: str) -> None:
        if option in (_REPO_LETTER, _REPO_NAME):
            state["repository"] = value

    def on_flag(option: str, value: str) -> None:
        if option == _DELETE_BRANCH_NAME:
            state["delete"] = value.lower() not in _FALSE_VALUES
        elif option == _DELETE_BRANCH_LETTER:
            state["delete"] = True

    positional, broken = _walk_options(
        arguments, _PR_VALUE_LETTERS, _PR_VALUE_NAMES, on_value, on_flag
    )
    if not state["delete"]:
        return None
    if broken:
        raise GhDeleteUnreadable("a `gh pr` option is missing its value")
    if any(
        word.split("=", 1)[0] in _REPOSITORY_VARIABLES
        for word in before
        if is_assignment_word(word)
    ):
        raise GhDeleteUnreadable("`GH_REPO`/`GH_HOST` moves the repository `gh` acts on")
    repository = str(state["repository"]) or None
    if repository is not None and not _REPOSITORY_FLAG.fullmatch(repository):
        raise GhDeleteUnreadable(f"`{repository}` is not a literal `owner/name`")
    return GhDeleteRoute(kind, step, repository, selector=positional[0] if positional else None)


def gh_delete_routes(command: str) -> list[GhDeleteRoute]:
    """Every ``gh`` command in ``command`` that deletes a remote branch.

    Raises:
        GhDeleteUnreadable: When such a command is named but cannot be read exactly.
    """
    if _GH not in command:
        return []
    routes: list[GhDeleteRoute] = []
    for step in simple_commands(command):
        parts = _prefix_and_arguments(step.words)
        if parts is None or not parts[1]:
            continue
        before, arguments = parts
        subcommand, rest = arguments[0], arguments[1:]
        found: list[GhDeleteRoute]
        if subcommand == API:
            found = _api_routes(step, rest)
        elif subcommand == _PR and rest and rest[0] in _PR_VERBS:
            route = _pr_route(step, _PR_VERBS[rest[0]], rest[1:], before)
            found = [] if route is None else [route]
        else:
            continue
        if found and (not step.moves_certain or None in step.directory):
            raise GhDeleteUnreadable("a `cd` before it may not have taken effect")
        routes.extend(found)
    return routes


def names_a_gh_delete(command: str) -> bool:
    """Whether ``command`` deletes a remote branch through ``gh``; a doubt counts as yes."""
    try:
        return bool(gh_delete_routes(command))
    except GhDeleteUnreadable:
        return True


def pull_request_head(
    runner: GhRunner, selector: str | None, repository: str | None
) -> PullRequestHead:
    """The head branch, its owner and the base of a pull request, read through ``runner``.

    Raises:
        GhDeleteUnreadable: When ``gh`` fails or its answer lacks any of the three.
    """
    arguments = ["pr", "view", *([selector] if selector else []), "--json", _PR_FIELDS]
    if repository is not None:
        arguments += ["-R", repository]
    try:
        answer = json.loads(runner(arguments))
    except GhError as exc:
        raise GhDeleteUnreadable(f"the pull request's branch could not be read: {exc}") from exc
    except ValueError as exc:
        raise GhDeleteUnreadable("the pull request's branch could not be read: not JSON") from exc
    record = answer if isinstance(answer, dict) else {}
    owner = record.get("headRepositoryOwner")
    branch = record.get("headRefName")
    login = owner.get("login") if isinstance(owner, dict) else None
    base = record.get("baseRefName")
    oid = record.get("headRefOid")
    if not (
        isinstance(branch, str)
        and branch
        and isinstance(login, str)
        and login
        and isinstance(base, str)
        and base
        and isinstance(oid, str)
        and oid
    ):
        raise GhDeleteUnreadable(
            "the pull request's head branch, its owner, its base or its head commit "
            "could not be read"
        )
    return PullRequestHead(branch=branch, owner=login, base=base, oid=oid)


def _configured_remotes(directory: Path) -> dict[str, tuple[str, str]]:
    """Remote name to the ``(owner, name)`` its configured URL names, for the hosted ones."""
    listing = run_git(directory, "config", "--get-regexp", r"^remote\..*\.url$")
    remotes: dict[str, tuple[str, str]] = {}
    for line in listing.stdout.splitlines():
        key, _, url = line.partition(" ")
        key_found = _REMOTE_URL_KEY.fullmatch(key)
        url_found = _REMOTE_URL.fullmatch(url.strip())
        if key_found is not None and url_found is not None:
            remotes[key_found.group(1)] = (url_found.group(1), url_found.group(2))
    return remotes


def remote_for_repository(
    directory: Path, repository: str | None, default_remote: str
) -> RemoteTarget:
    """The configured remote that is ``repository`` (None: ``default_remote``).

    Raises:
        GhDeleteUnreadable: When no remote's URL names it, or ``default_remote`` is not a
            hosted remote whose owner can be read.
    """
    remotes = _configured_remotes(directory)
    if repository is None:
        named = remotes.get(default_remote)
        if named is None:
            raise GhDeleteUnreadable(
                f"remote `{default_remote}` is not configured with a hosted repository URL"
            )
        return RemoteTarget(default_remote, named[0])
    wanted = repository.lower()
    ordered = sorted(remotes, key=lambda name: name != default_remote)
    for name in ordered:
        owner, repo = remotes[name]
        if f"{owner}/{repo}".lower() == wanted:
            return RemoteTarget(name, owner)
    raise GhDeleteUnreadable(f"no configured remote is the repository `{repository}`")
