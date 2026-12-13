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
import os
import posixpath
import re
import stat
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
from claude_code_hooks_daemon.utils.request_memo import request_memoised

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
_GRAPHQL_ENDPOINT: Final[re.Pattern[str]] = re.compile(r"(?:https?://[^/]+)?/?graphql")
_FIELD_OPTIONS: Final[frozenset[str]] = frozenset({"f", "F", "--field", "--raw-field"})
_INPUT_NAME: Final[str] = "--input"
#: The most of a query file (or request body) that is read.
_MAX_QUERY_BYTES: Final[int] = 1024 * 1024
#: A shell expansion in a GraphQL document, which a `$` in GraphQL's own places is not: a
#: value that is a variable, `$(`, `${`, a backtick, `$` glued to a name, or `$` right after a brace.
_SHELL_EXPANSION: Final[re.Pattern[str]] = re.compile(r"\A\s*\$|\$[({]|`|\w\$|[{}]\s*\$")
_GQL_ROUTE: Final[str] = (
    "A remote branch is deleted by name: `delete-branch --remote-only <name>`, or "
    "`git push --delete <remote> <name>` once it is merged"
)
#: Comments and string literals of a GraphQL document (block strings first).
_GQL_NOISE: Final[re.Pattern[str]] = re.compile(
    r'"""(?:\\"""|.)*?"""|"(?:\\.|[^"\\\n])*"|#[^\n]*', re.DOTALL
)
_GQL_DELETE_REF: Final[re.Pattern[str]] = re.compile(r"\bdeleteRef\b")
_GQL_UPDATE_REFS: Final[re.Pattern[str]] = re.compile(r"\bupdateRefs\b")
#: An `updateRefs` whose ref updates, or one of their new values, come from a variable.
_GQL_UPDATE_BY_VARIABLE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:afterOid|refUpdates)\s*:\s*\[?\s*\$|\bupdateRefs\s*\(\s*input\s*:\s*\$"
)
_ZERO_OID: Final[re.Pattern[str]] = re.compile(r"\b0{40}(?:0{24})?\b")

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
_PR_FIELDS: Final[str] = "headRefName,headRepositoryOwner,baseRefName,headRefOid,state"
#: The state of a pull request that is still waiting for its merge.
PR_STATE_OPEN: Final[str] = "OPEN"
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
    #: The pull request's state as ``gh`` reports it; empty when it could not be read.
    state: str = ""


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


def _unreadable_query(why: str) -> GhDeleteUnreadable:
    """The refusal for a GraphQL request that cannot be read, naming the supported route."""
    return GhDeleteUnreadable(f"{why}. {_GQL_ROUTE}")


def _working_directory(step: SimpleCommand, cwd: Path | None) -> Path:
    """The directory ``step`` runs in, from the payload's ``cwd`` and the ``cd`` words before it.

    Raises:
        GhDeleteUnreadable: When a ``cd`` before it may not have taken effect.
    """
    if not step.moves_certain or None in step.directory:
        raise _unreadable_query("a `cd` before a relative query file may not have taken effect")
    if cwd is None:
        raise _unreadable_query(
            "the working directory is unknown, so a relative query file is not read"
        )
    base = cwd
    for target in step.directory:
        if target is not None:
            base = base / Path(target).expanduser()
    return base


def _read_regular_file(path: Path, reading: str) -> str:
    """The text of a regular file of at most ``_MAX_QUERY_BYTES``, never waiting on a pipe.

    Raises:
        GhDeleteUnreadable: When it is not a regular file, is too large or cannot be read.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        raise _unreadable_query(
            f"the GraphQL {reading} file `{path}` could not be read ({exc})"
        ) from exc
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise _unreadable_query(f"the GraphQL {reading} `{path}` is not a regular file")
        data = handle.read(_MAX_QUERY_BYTES + 1)
    if len(data) > _MAX_QUERY_BYTES:
        raise _unreadable_query(
            f"the GraphQL {reading} file `{path}` is larger than {_MAX_QUERY_BYTES} bytes"
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _unreadable_query(f"the GraphQL {reading} file `{path}` is not text ({exc})") from exc


def _graphql_text(raw: str, reading: str, step: SimpleCommand, cwd: Path | None) -> str:
    """The text of a GraphQL document given as ``raw``, read from a file after ``@``.

    Raises:
        GhDeleteUnreadable: When the document is a shell variable, standard input or a file
            that cannot be read.
    """
    if not raw.startswith("@"):
        if _SHELL_EXPANSION.search(_GQL_NOISE.sub(" ", raw)):
            raise _unreadable_query(f"the GraphQL {reading} carries a shell expansion")
        return raw
    name = raw[1:]
    if name in ("", "-"):
        raise _unreadable_query(f"the GraphQL {reading} is read from standard input")
    path = Path(name).expanduser()
    if not path.is_absolute():
        path = _working_directory(step, cwd) / path
    return _read_regular_file(path, reading)


def _graphql_body(path: str, step: SimpleCommand, cwd: Path | None) -> tuple[str, str]:
    """The ``query`` and the ``variables`` (as JSON text) of a request body from ``--input``.

    Raises:
        GhDeleteUnreadable: When the body is unreadable, not JSON or has no query text.
    """
    text = _graphql_text(f"@{path}", "request body", step, cwd)
    try:
        body = json.loads(text)
    except ValueError as exc:
        raise _unreadable_query("the GraphQL request body is not JSON") from exc
    query = body.get("query") if isinstance(body, dict) else None
    if not isinstance(query, str):
        raise _unreadable_query("the GraphQL request body has no query text")
    return query, json.dumps(body.get("variables", {}))


def _without_comments(query: str) -> str:
    """``query`` with its comments blanked and its string literals kept."""

    def keep_strings(found: re.Match[str]) -> str:
        text = found.group(0)
        return " " if text.startswith("#") else text

    return _GQL_NOISE.sub(keep_strings, query)


def _graphql_deletes_a_ref(query: str, supplied: Callable[[], list[str]]) -> bool:
    """Whether a GraphQL document carries a mutation that deletes a git ref.

    Comments and string literals are blanked first, so a read query that only quotes
    the mutation's name is not taken for it. ``supplied`` yields the variable values the
    request carries, read only when the document takes its ref updates from a variable.
    """
    code = _GQL_NOISE.sub(" ", query)
    if _GQL_DELETE_REF.search(code):
        return True
    if not _GQL_UPDATE_REFS.search(code):
        return False
    if _ZERO_OID.search(_without_comments(query)):
        return True
    if not _GQL_UPDATE_BY_VARIABLE.search(code):
        return False
    values = supplied()
    return not values or any(_ZERO_OID.search(value) for value in values)


def _check_graphql(
    step: SimpleCommand, cwd: Path | None, fields: Sequence[str], inputs: Sequence[str]
) -> None:
    """Refuse a ``gh api graphql`` request that deletes a git ref, or cannot be read.

    Raises:
        GhDeleteUnreadable: When the request deletes a ref, or its query cannot be read.
    """
    documents: list[str] = []
    variables: list[str] = []
    other_fields: list[str] = []
    for field in fields:
        key, _, value = field.partition("=")
        if key == "query":
            documents.append(_graphql_text(value, "query", step, cwd))
        else:
            other_fields.append(value)
    for path in inputs:
        query, body_variables = _graphql_body(path, step, cwd)
        documents.append(query)
        variables.append(body_variables)

    def supplied() -> list[str]:
        return [
            *(_graphql_text(value, "variable", step, cwd) for value in other_fields),
            *variables,
        ]

    for query in documents:
        if _graphql_deletes_a_ref(query, supplied):
            raise _unreadable_query("a GraphQL mutation deletes a ref by an id, not by its name")


def _api_routes(
    step: SimpleCommand, arguments: list[str], cwd: Path | None, before: list[str]
) -> list[GhDeleteRoute]:
    """The routes of ``gh api <arguments>``: one per ref endpoint a DELETE names."""
    method: list[str] = []
    fields: list[str] = []
    inputs: list[str] = []

    def on_value(option: str, value: str) -> None:
        if option in (_METHOD_LETTER, _METHOD_NAME):
            method.append(value.removeprefix("="))
        elif option in _FIELD_OPTIONS:
            fields.append(value)
        elif option == _INPUT_NAME:
            inputs.append(value)

    def on_flag(_option: str, _value: str) -> None:
        return None

    positional, broken = _walk_options(
        arguments, _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    if any(_GRAPHQL_ENDPOINT.fullmatch(endpoint) for endpoint in positional):
        _check_graphql(step, cwd, fields, inputs)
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
    _refuse_repository_variables(before)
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


def _refuse_repository_variables(before: Sequence[str]) -> None:
    """Refuse a leading assignment that moves the repository ``gh`` acts on.

    Raises:
        GhDeleteUnreadable: When ``GH_REPO`` or ``GH_HOST`` is set in front of ``gh``.
    """
    if any(
        word.split("=", 1)[0] in _REPOSITORY_VARIABLES
        for word in before
        if is_assignment_word(word)
    ):
        raise GhDeleteUnreadable("`GH_REPO`/`GH_HOST` moves the repository `gh` acts on")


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
    _refuse_repository_variables(before)
    repository = str(state["repository"]) or None
    if repository is not None and not _REPOSITORY_FLAG.fullmatch(repository):
        raise GhDeleteUnreadable(f"`{repository}` is not a literal `owner/name`")
    return GhDeleteRoute(kind, step, repository, selector=positional[0] if positional else None)


@request_memoised()
def _read_routes(command: str, cwd: Path | None) -> tuple[tuple[GhDeleteRoute, ...], str | None]:
    """The routes of ``command`` and, when it cannot be read exactly, why not.

    Memoised for one request, so a query file is read once however often the command
    is asked about.
    """
    try:
        return tuple(_find_routes(command, cwd)), None
    except GhDeleteUnreadable as exc:
        return (), str(exc)


def gh_delete_routes(command: str, cwd: Path | None = None) -> list[GhDeleteRoute]:
    """Every ``gh`` command in ``command`` that deletes a remote branch.

    Args:
        command: The shell command line.
        cwd: The directory the command starts in; a relative query file is read from it.

    Raises:
        GhDeleteUnreadable: When such a command is named but cannot be read exactly.
    """
    routes, problem = _read_routes(command, cwd)
    if problem is not None:
        raise GhDeleteUnreadable(problem)
    return list(routes)


def _find_routes(command: str, cwd: Path | None) -> list[GhDeleteRoute]:
    """The routes of ``command``, read without memoisation."""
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
            found = _api_routes(step, rest, cwd, before)
        elif subcommand == _PR and rest and rest[0] in _PR_VERBS:
            route = _pr_route(step, _PR_VERBS[rest[0]], rest[1:], before)
            found = [] if route is None else [route]
        else:
            continue
        if found and (not step.moves_certain or None in step.directory):
            raise GhDeleteUnreadable("a `cd` before it may not have taken effect")
        routes.extend(found)
    return routes


def names_a_gh_delete(command: str, cwd: Path | None = None) -> bool:
    """Whether ``command`` deletes a remote branch through ``gh``; a doubt counts as yes."""
    try:
        return bool(gh_delete_routes(command, cwd))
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
    state = record.get("state")
    return PullRequestHead(
        branch=branch,
        owner=login,
        base=base,
        oid=oid,
        state=state if isinstance(state, str) else "",
    )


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
