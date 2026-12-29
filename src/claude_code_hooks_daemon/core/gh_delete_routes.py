"""The GitHub routes that delete a remote branch, read out of a command line.

``git push --delete`` is not the only way to remove a branch from the remote:
``gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<name>`` does the same, and
``gh pr close|merge <n> --delete-branch`` deletes the pull request's head. This
module only READS those commands (and resolves the remote and the pull request
head they act on). Like ``git push --delete``, each of these routes is refused as typed
by the destructive-git handler, whatever its target, and the refusal points at
``hooks-daemon delete-branch --remote-only <name>``, which proves the branch against the
live remote and deletes only the proven tip.

A command is judged as a WHOLE, never by where a ``gh`` word stands in it. When the
raw text holds a ``gh`` token and any trigger token (see :data:`_TRIGGER_PATTERNS`),
the command is refused unless it is exactly one simple ``gh`` command in a canonical
form: one exact shape this module fully understands, naming the host and the
repository explicitly, with no pipe, subshell, substitution, redirection,
environment assignment or wrapper anywhere in the command. A refusal names what made
the command non-canonical and prints the canonical commands.

The one widening is a plain list or loop: with no substitution, subshell or redirection,
it is read statement by statement. A ``gh`` statement is judged on its own words (a
``for`` variable over literal words, read only inside double quotes, is read as each
of its values), a statement of a
data-only program (:data:`_DATA_ONLY_PROGRAMS`) is data, and anything else that names
``gh``, or receives a pipe, is refused as before.

Anything that cannot be read is reported as :class:`GhDeleteUnreadable`, which a
caller treats as a refusal (fail closed).
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import posixpath
import re
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final, NamedTuple

import yaml

from claude_code_hooks_daemon.core.gh_read_lines import only_reads_through_gh
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    SimpleCommand,
    is_assignment_word,
    simple_commands,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, GhRunner
from claude_code_hooks_daemon.utils.github_ssh_alias import (
    ProvenHost,
    RefusedHost,
    resolve_ssh_host_for_proof,
)
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.message_sink import MESSAGE_SINK_HEAD, is_message_sink_stage
from claude_code_hooks_daemon.utils.request_memo import request_memoised
from claude_code_hooks_daemon.utils.shell_segmentation import (
    MESSAGE_BODY_WORD,
    UnplaceableSubstitutionError,
    mask_quoted,
    shell_word_spans,
    strip_message_bodies,
    strip_unrun_heredoc_bodies,
    substitution_inner_spans,
    teamchat_is_unshadowed,
    unquoted_characters,
)

logger = logging.getLogger(__name__)

API: Final[str] = "api"
PR_CLOSE: Final[str] = "pr-close"
PR_MERGE: Final[str] = "pr-merge"

_GH: Final[str] = "gh"
#: ``gh`` as a token of the raw command text, wherever it stands: a path ending ``/gh``,
#: a quoted word and the word after ``=`` or ``$`` all count.
_GH_TOKEN: Final[re.Pattern[str]] = re.compile(r"(?:^|[\s;&|()`{}<>'\"$=/])gh(?=$|[\s;&|)'\"`}])")
#: ``gh`` as a word, or part of a word joined to a brace, comma, quote, ``$`` or backtick.
_GH_WORD: Final[re.Pattern[str]] = re.compile(r"(?:^|[^\w.-])gh(?=$|[^\w.-])")
_UNSPLITTABLE_WORD: Final[str] = "\x00unsplittable"
_PR_WORD: Final[re.Pattern[str]] = re.compile(r"(?<![\w-])pr(?![\w-])")
_D_FLAG: Final[re.Pattern[str]] = re.compile(r"(?<![\w-])-[A-Za-z]*d[A-Za-z]*(?![\w-])")
_UNSPLITTABLE_REASON: Final[str] = (
    "the command line could not be split into words and names `gh`, so what it runs cannot "
    "be judged"
)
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
_DELETE_METHOD: Final[str] = "DELETE"
_REFS_PATH: Final[str] = "git/refs"
_GRAPHQL_ENDPOINT: Final[re.Pattern[str]] = re.compile(r"(?:https?://[^/]+)?/?graphql")
#: Receivers, besides the shared list, that read a heredoc body or a pipe as text and run nothing.
_TEXT_RECEIVERS: Final[frozenset[str]] = frozenset({"teamchat"})
_ALIAS: Final[str] = "alias"
_FOR: Final[str] = "for"
#: `timeout <duration>` may stand before a text receiver (`| timeout 28 teamchat say`).
_TIMEOUT: Final[str] = "timeout"
_DURATION: Final[re.Pattern[str]] = re.compile(r"[0-9]+(?:\.[0-9]+)?[smhd]?")
_NICE: Final[str] = "nice"
_NICE_OPTION: Final[str] = "-n"
_NICENESS: Final[re.Pattern[str]] = re.compile(r"-?[0-9]+")
#: Words that, without an option, only start the program behind them.
_PLAIN_STARTERS: Final[frozenset[str]] = frozenset({"command", "builtin", "env", _NICE})
#: A REST endpoint written out literally: no encoding, template, query or scheme.
_LITERAL_ENDPOINT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")
#: A bare repository endpoint (`repos/<owner>/<name>`), whose DELETE removes the repository.
_REPOSITORY_ENDPOINT: Final[re.Pattern[str]] = re.compile(r"repos/[^/]+/[^/]+/?", re.IGNORECASE)
#: Parts of an endpoint that make it one that could reach a ref, a branch or GraphQL.
_REF_ENDPOINT_PARTS: Final[tuple[str, ...]] = ("ref", "branch", "graphql")
#: The settings endpoints a write to which moves and deletes no ref (#1024): a branch's
#: protection and its documented sub-paths, and a repository's or organisation's rulesets.
#: The sub-paths are listed, never matched loosely, because a branch name may hold a ``/``
#: and only the last segment tells ``.../protection`` from ``.../rename``.
_SETTINGS_ENDPOINT: Final[re.Pattern[str]] = re.compile(
    r"/?repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/branches/[A-Za-z0-9_./-]+/protection"
    r"(?:/(?:required_status_checks(?:/contexts)?|required_pull_request_reviews"
    r"|required_signatures|enforce_admins|restrictions(?:/(?:apps|teams|users))?))?"
    r"|/?(?:repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+|orgs/[A-Za-z0-9_.-]+)/rulesets(?:/[0-9]+)?",
    re.IGNORECASE,
)
#: DELETE is left out on purpose: removing a branch's protection or a ruleset moves no ref,
#: but it takes away the cover against force pushes and branch deletes, so it stays judged.
_SETTINGS_METHODS: Final[frozenset[str]] = frozenset({"GET", "POST", "PUT", "PATCH"})
#: The path segments a DELETE is never passed with (:func:`_names_a_settings_part`).
_SETTINGS_PARTS: Final[frozenset[str]] = frozenset({"rulesets", "protection"})
#: The methods whose fields only change what a literal endpoint names.
_FIELD_METHODS: Final[tuple[str, ...]] = ("POST", "PATCH")
_FIELD_OPTIONS: Final[frozenset[str]] = frozenset({"f", "F", "--field", "--raw-field"})
_INPUT_NAME: Final[str] = "--input"
#: The most of a query file (or request body) that is read.
_MAX_QUERY_BYTES: Final[int] = 1024 * 1024
#: A shell expansion in a GraphQL document, which a `$` in GraphQL's own places is not: a
#: value that is a variable, `$(`, `${`, a backtick, `$` glued to a name, or `$` right after a brace.
_SHELL_EXPANSION: Final[re.Pattern[str]] = re.compile(r"\A\s*\$|\$[({]|`|\w\$|[{}]\s*\$")
_GQL_ROUTE: Final[str] = (
    "A remote branch is deleted by name: `hooks-daemon delete-branch --remote-only <name>`"
)
#: Comments and string literals of a GraphQL document (block strings first).
_GQL_NOISE: Final[re.Pattern[str]] = re.compile(
    r'"""(?:\\"""|.)*?"""|"(?:\\.|[^"\\\n])*"|#[^\n]*', re.DOTALL
)
_GQL_MUTATION: Final[re.Pattern[str]] = re.compile(r"\bmutation\b")
#: A call of a mutation whose name holds `Ref` (`deleteRef`, `updateRef`, `updateRefs`),
#: other than `createRef`, which only creates a ref and carries no `force`.
_GQL_REF_MUTATION_CALL: Final[re.Pattern[str]] = re.compile(
    r"\b(?!createRef\b)([a-z]\w*Ref\w*)\s*\("
)
_GQL_MOVE_ROUTE: Final[str] = "A branch is moved by `git push`"

_REPO_NAME: Final[str] = "--repo"
_DELETE_BRANCH_NAME: Final[str] = "--delete-branch"
_DELETE_BRANCH_LETTER: Final[str] = "d"
#: The option switched off, in the spellings of "false" that ``gh`` reads.
_KEEPS_THE_BRANCH: Final[re.Pattern[str]] = re.compile(
    r"(?:--delete-branch|-d)=(?:0|f|F|false|False|FALSE)"
)

#: ``<host>/<owner>/<name>``, the only way a canonical pull request command names its repository.
_HOSTED_REPOSITORY: Final[re.Pattern[str]] = re.compile(
    r"([A-Za-z0-9.-]+)/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)"
)
_HOSTNAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9.-]+")
#: A remote URL that names a hosted repository: `https://host/owner/name` or `git@host:owner/name`.
#: Groups: the URL form's user and host, the scp form's user and host, the owner and the name.
_REMOTE_URL: Final[re.Pattern[str]] = re.compile(
    r"(?:(?!file[+:])[a-z+]+://(?:([^@/]+)@)?([^/]+)/|([^@/\s]+)@([^:/\s]+):)"
    r"([^/\s]+)/([^/\s]+?)(?:\.git)?/?",
    re.IGNORECASE,
)
_GITHUB_API_HOST: Final[str] = "api.github.com"
_GITHUB_HOST: Final[str] = "github.com"
_PR_FIELDS: Final[str] = "headRefName,headRepositoryOwner,baseRefName,headRefOid,state"
#: The state of a pull request that is still waiting for its merge.
PR_STATE_OPEN: Final[str] = "OPEN"
_REMOTE_URL_KEY: Final[re.Pattern[str]] = re.compile(r"remote\.(.+)\.url")
_REMOTE_PUSH_URL_KEY: Final[re.Pattern[str]] = re.compile(r"remote\.(.+)\.pushurl")
_AMBIGUOUS_REMOTE: Final[str] = (
    "remote `{remote}` has more than one URL, a push URL that differs from its URL, or a URL "
    "rewrite that changes the repository, so it does not name one repository"
)


class GhDeleteUnreadable(Exception):
    """A command that deletes a remote branch through ``gh`` cannot be read exactly."""


REPOSITORY_PLACEHOLDER: Final[str] = "<owner>/<name>"
HOST_PLACEHOLDER: Final[str] = "<host>"
_PR_CANONICAL: Final[str] = "gh pr {verb} <number|branch> --delete-branch -R {host}/{repository}"
_API_CANONICAL: Final[str] = (
    "gh api --hostname {host} -X DELETE repos/{repository}/git/refs/heads/<branch>"
)
#: Both canonical commands, for a refusal that cannot tell which one was meant. The
#: refusal text wraps the whole value in backticks, so the join closes and reopens them.
_ANY_CANONICAL: Final[str] = (
    _PR_CANONICAL.replace("{verb}", "close|merge") + "` or `" + _API_CANONICAL
)


class GhDeleteNotCanonical(GhDeleteUnreadable):
    """A ``gh`` command that could delete a branch is not in its canonical form.

    Attributes:
        reason: What made the command non-canonical.
        template: The canonical command, with ``{host}`` and ``{repository}`` where the
            judged remote's host and ``owner/name`` go.
    """

    def __init__(self, reason: str, template: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.template = template

    def message(self, repository: str | None = None, host: str | None = None) -> str:
        """The refusal text, printing the canonical command for ``repository`` when known."""
        if not self.template:
            return f"{self.reason}."
        canonical = self.template.format(
            repository=repository or REPOSITORY_PLACEHOLDER, host=host or HOST_PLACEHOLDER
        )
        return (
            f"{self.reason}. A `gh` command that could delete a branch is exempt only in its "
            f"canonical form: `{canonical}`"
        )

    def __str__(self) -> str:
        return self.message()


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
        host: The host the command names, lowercased (None: it names none).
    """

    kind: str
    step: SimpleCommand
    repository: str | None
    ref: str | None = None
    selector: str | None = None
    host: str | None = None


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
    #: The repository name its URL names.
    name: str = ""
    #: The host its URL names, lowercased and as written (an ssh alias is not resolved).
    host: str = ""
    #: Whether the URL is ssh-style, so its host may be an alias from the ssh config.
    ssh_style: bool = False
    #: The repository the remote is configured in, where ``core.sshCommand`` is read.
    directory: Path | None = None
    #: The user its URL names (None: none), which ssh's config may match on.
    ssh_user: str | None = None


class _Hosted(NamedTuple):
    """What a configured remote's URL names."""

    owner: str
    name: str
    host: str
    ssh_style: bool
    user: str | None = None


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


def _graphql_body(path: str, step: SimpleCommand, cwd: Path | None) -> str:
    """The ``query`` of a request body from ``--input``.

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
    return query


def _graphql_ref_mutation(query: str) -> str | None:
    """The name of the mutation in a GraphQL document that deletes or moves a git ref, or None.

    Comments and string literals are blanked first, so a read query that only quotes
    the mutation's name is not taken for it.
    """
    code = _GQL_NOISE.sub(" ", query)
    found = _GQL_REF_MUTATION_CALL.search(code)
    return found.group(1) if found and _GQL_MUTATION.search(code) else None


def _check_graphql(
    step: SimpleCommand, cwd: Path | None, fields: Sequence[str], inputs: Sequence[str]
) -> None:
    """Refuse a ``gh api graphql`` request that deletes a git ref, or cannot be read.

    Raises:
        GhDeleteUnreadable: When the request deletes a ref, or its query cannot be read.
    """
    documents: list[str] = []
    for field in fields:
        key, _, value = field.partition("=")
        if key == "query":
            documents.append(_graphql_text(value, "query", step, cwd))
    documents.extend(_graphql_body(path, step, cwd) for path in inputs)
    for query in documents:
        mutation = _graphql_ref_mutation(query)
        if mutation is None:
            continue
        if mutation.lower().startswith("delete"):
            raise _unreadable_query("a GraphQL mutation deletes a ref by an id, not by its name")
        raise GhDeleteUnreadable(
            f"a GraphQL mutation (`{mutation}`) moves a ref by an id. {_GQL_MOVE_ROUTE}"
        )


def _check_graphql_request(step: SimpleCommand, arguments: list[str], cwd: Path | None) -> None:
    """Refuse a ``gh api graphql`` request in ``arguments`` that deletes a ref, or cannot be read.

    Raises:
        GhDeleteUnreadable: When a GraphQL document deletes a ref or cannot be read.
    """
    fields: list[str] = []
    inputs: list[str] = []

    def on_value(option: str, value: str) -> None:
        if option in _FIELD_OPTIONS:
            fields.append(value)
        elif option == _INPUT_NAME:
            inputs.append(value)

    def on_flag(_option: str, _value: str) -> None:
        return None

    positional, _broken = _walk_options(
        arguments, _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    if any(_GRAPHQL_ENDPOINT.fullmatch(endpoint) for endpoint in positional):
        _check_graphql(step, cwd, fields, inputs)


def _claimed_host(netloc: str) -> str:
    """The host a remote URL names: no user, lowercased, GitHub's API host as its web host."""
    host = netloc.rpartition("@")[2].lower()
    return _GITHUB_HOST if host == _GITHUB_API_HOST else host


#: The ``gh pr close|merge`` options the canonical form takes, by what they take.
_PR_VALUE_OPTIONS: Final[frozenset[str]] = frozenset({"-R", "--repo"})
_MERGE_ONLY_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"--match-head-commit", "--body", "-b", "--subject", "-t"}
)
_MERGE_STRATEGIES: Final[frozenset[str]] = frozenset({"--merge", "--squash", "--rebase"})
_COMMIT_PREFIX: Final[re.Pattern[str]] = re.compile(r"[0-9a-fA-F]{7,64}")
#: A pull request given by number or by head branch name.
_SELECTOR: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]*")
#: The ref a canonical API delete names (a literal branch, not encoded or templated).
_CANONICAL_BRANCH: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]*")
_CANONICAL_ENDPOINT: Final[re.Pattern[str]] = re.compile(
    r"repos/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/git/refs/heads/(.+)"
)
_KNOWN_METHODS: Final[frozenset[str]] = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"})
#: A word that names a GraphQL mutation on a git ref (``deleteRef``, ``updateRefs``, ``createRef``).
_GQL_REF_MUTATION: Final[re.Pattern[str]] = re.compile(r"(?:update|delete)\w*ref", re.IGNORECASE)
_MOVE_REASON: Final[str] = (
    "a `gh api` PATCH of a git ref, or a POST carrying `force`, moves a branch, and the "
    "guarded route for that is `git push`"
)
#: Words after which a command starts, and the operators that end one.
_COMMAND_STARTS: Final[frozenset[str]] = frozenset(
    {";", "&&", "||", "|", "|&", "&", "(", "{", "$", "!", "then", "do", "else", "elif"}
)
_LIST_OPERATORS: Final[frozenset[str]] = frozenset({";", "&&", "||", "|", "|&", "&"})
_PR_KIND: Final[str] = "pr"
_API_KIND: Final[str] = "api"
#: Kinds with no canonical form: they are refused, naming the route that is guarded.
_SYNC_KIND: Final[str] = "sync"
_MOVE_KIND: Final[str] = "move"
#: ``gh release delete --cleanup-tag``, which deletes a tag in the remote; no canonical form exists.
_TAG_KIND: Final[str] = "tag"
_RELEASE: Final[str] = "release"
_DELETE_WORD: Final[str] = "delete"
_CLEANUP_TAG: Final[str] = "--cleanup-tag"
_TAG_REASON: Final[str] = (
    "`gh release delete --cleanup-tag` deletes a tag in the remote, which an agent does not do, "
    "and no form of it is exempt; `gh release delete` without `--cleanup-tag` removes only the "
    "release"
)
#: A refusal that cannot tell which canonical command was meant prints both.
_ANY_KIND: Final[str] = "any"
_REPO: Final[str] = "repo"
_SYNC: Final[str] = "sync"
_ALIAS_PLACEHOLDER: Final[re.Pattern[str]] = re.compile(r"\$(\d+)")
_CONFIG_DIR_NAME: Final[str] = "GH_CONFIG_DIR"
#: The subcommands ``gh`` itself carries; any other first subcommand is an alias or an extension.
_BUILTINS: Final[frozenset[str]] = frozenset(
    {
        "accessibility",
        "actions",
        "agent-task",
        "alias",
        "api",
        "at",
        "attestation",
        "auth",
        "browse",
        "cache",
        "codespace",
        "completion",
        "config",
        "copilot",
        "cs",
        "discussion",
        "environment",
        "event",
        "exit-codes",
        "ext",
        "extension",
        "formatting",
        "gist",
        "gpg-key",
        "help",
        "issue",
        "label",
        "licenses",
        "mintty",
        "org",
        "pr",
        "preview",
        "project",
        "reference",
        "release",
        "repo",
        "rs",
        "ruleset",
        "run",
        "search",
        "secret",
        "skill",
        "ssh-key",
        "status",
        "telemetry",
        "variable",
        "version",
        "workflow",
    }
)
#: Words, or parts of words, that make a command around an unknown subcommand suspect.
_TRIGGER_WORDS: Final[frozenset[str]] = frozenset({"pr", "api", "repo", "-d"})
_TRIGGER_PARTS: Final[tuple[str, ...]] = ("delete", "refs")
_ALIAS_UNREAD_REASON: Final[str] = (
    "the subcommand is not a `gh` built-in and `gh`'s alias config cannot be read, so it may "
    "be an alias for a command that deletes or moves a ref"
)
_SHELL_ALIAS_REASON: Final[str] = (
    "`gh {name}` is a shell alias, whose body is an arbitrary shell command that cannot be "
    "judged; run the underlying `gh` command directly"
)
_SYNC_REASON: Final[str] = (
    "`gh repo sync --force` can force-move a branch, and the guarded routes are `git push` "
    "and `git merge`"
)


def _is_delete_branch_word(word: str) -> bool:
    """Whether ``word`` is, or may be a cluster of short flags holding, ``--delete-branch``.

    ``--delete-branch=false`` asks to keep the branch (GitHub #738).
    """
    if _KEEPS_THE_BRANCH.fullmatch(word) is not None:
        return False
    if word.startswith(_DELETE_BRANCH_NAME):
        return True
    return word.startswith("-") and not word.startswith("--") and _DELETE_BRANCH_LETTER in word[1:]


def _could_delete_a_ref(arguments: Sequence[str]) -> str | None:
    """``pr`` or ``api`` when the words after ``gh`` could delete a branch or ref, else None.

    Read over every word wherever it stands, so an option before the verb, a combined
    short flag or an unusual spelling of the method still counts.
    """
    if (
        _PR in arguments
        and any(verb in arguments for verb in _PR_VERBS)
        and any(_is_delete_branch_word(word) for word in arguments)
    ):
        return _PR_KIND
    if _forces_a_repo_sync(arguments):
        return _SYNC_KIND
    if _deletes_a_release_tag(arguments):
        return _TAG_KIND
    if API in arguments:
        if _api_ref_action(arguments) is not None:
            return _API_KIND
        # A GraphQL document right after `api` is read by its own check; any other
        # place for it is judged by the words alone.
        if arguments[0] != API and any(_GQL_REF_MUTATION.search(word) for word in arguments):
            return _API_KIND
    return None


def _forces_a_repo_sync(arguments: Sequence[str]) -> bool:
    """Whether the words are ``repo sync`` with a ``force`` flag, in any spelling, or an unknown word.

    ``--force``, ``--force=true``, a short-flag cluster holding ``f`` and a shell expansion
    (which could be any of them) all count.
    """
    if _REPO not in arguments or _SYNC not in arguments:
        return False
    return any(
        word.startswith("--force")
        or _unknown(word)
        or (word.startswith("-") and not word.startswith("--") and "f" in word[1:])
        for word in arguments
    )


def _deletes_a_release_tag(arguments: Sequence[str]) -> bool:
    """Whether the words are ``release delete`` with ``--cleanup-tag`` or a word that may be it."""
    return (
        _RELEASE in arguments
        and _DELETE_WORD in arguments
        and any(word.startswith(_CLEANUP_TAG) or _unknown(word) for word in arguments)
    )


def _unknown(value: str) -> bool:
    """Whether a word is, or holds, a shell expansion, so its value cannot be known."""
    return any(mark in value for mark in ("$", "`"))


def _api_ref_action(arguments: Sequence[str]) -> str | None:
    """What a ``gh api`` call could do to a git ref, or None when it cannot touch one.

    Returns ``delete`` for a DELETE of an endpoint that is, or could be, under
    ``git/refs``; ``move`` for a PATCH, or a POST that carries a ``force`` field, of
    one; ``unknown`` when the method or the request body cannot be read for such an
    endpoint. A GET, and any call on an endpoint that is plainly not ``git/refs`` or
    GraphQL (a label, a comment, a release), is None.
    """
    methods: list[str] = []
    keys: list[str] = []
    inputs: list[str] = []

    def on_value(option: str, value: str) -> None:
        if option in ("X", "--method"):
            methods.append(value.lstrip("=").upper())
        elif option in _FIELD_OPTIONS:
            keys.append(value.partition("=")[0])
        elif option == _INPUT_NAME:
            inputs.append(value)

    def on_flag(_option: str, _value: str) -> None:
        return None

    after = list(arguments[arguments.index(API) + 1 :])
    positional, broken = _walk_options(
        after, _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    if any(_GRAPHQL_ENDPOINT.fullmatch(endpoint) for endpoint in positional):
        return None
    if any(_PATTERN_SIGN.search(method) for method in methods) and not all(
        _is_plainly_not_a_ref_endpoint(endpoint) for endpoint in positional
    ):
        return "unknown"
    if not any(_REFS_PATH in endpoint.lower() or _unknown(endpoint) for endpoint in positional):
        return None
    if broken or any(_unknown(value) for value in [*methods, *keys]):
        return "unknown"
    method = methods[-1] if methods else ("POST" if keys or inputs else "GET")
    if len(set(methods)) > 1 or method not in _KNOWN_METHODS:
        return "unknown"
    if method == _DELETE_METHOD:
        return "delete"
    if method == "PATCH" or (method == "POST" and ("force" in keys or inputs)):
        return "move"
    return None


def _command_words(command: str) -> list[str]:
    """The shell words of ``command`` with its operators apart.

    A command that cannot be split (bash quoting such as ``$'it\\'s'`` is valid bash but not
    valid for ``shlex``) has no words to read, which is harmless unless it names ``gh``.

    Raises:
        GhDeleteNotCanonical: When the command cannot be split and names ``gh`` as a word,
            as what it would run cannot be judged.
    """
    try:
        lexer = linear_shlex.LinearShlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError as exc:
        if _GH_TOKEN.search(command):
            raise _non_canonical(_UNSPLITTABLE_REASON, _SYNC_KIND, "") from exc
        return []


def _method_flag(method: str) -> str:
    """A pattern for ``-X``/``--method`` (also inside a short-flag cluster) given ``method``."""
    return rf"(?i:(?:(?<![\w-])-[A-Za-z]*X|--method)\s*=?\s*['\"]?{method}\b)"


#: The tokens that, with a ``gh`` token, make a command one that could delete or move a
#: branch. They are searched in the raw text and in the text rebuilt from its shell words
#: (which undoes quoting), so a split spelling is seen as well.
_TRIGGER_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (name, re.compile(pattern))
    for name, pattern in (
        (
            "--delete-branch",
            r"(?i:--delete)(?!-branch=(?:0|f|F|false|False|FALSE)(?:[\s;&|)'\"]|$))",
        ),
        ("DELETE", rf"(?<![\w-])DELETE(?![\w-])|{_method_flag('delete')}"),
        ("PATCH", rf"(?<![\w-])PATCH(?![\w-])|{_method_flag('patch')}"),
        ("graphql", r"(?i:graphql)"),
        ("git/refs", r"(?i:git/refs)"),
        ("/branches/", r"/branches/"),
        ("rename", r"(?i:/branches/[^\s'\"]*/rename)"),
        ("repo delete", r"\brepo\s+delete\b"),
        ("repo sync", r"\brepo\s+sync\b"),
        ("alias", r"(?<![\w-])alias(?![\w-])"),
        ("--input", r"--input\b"),
        ("xargs", r"\bxargs\b"),
        ("POST", _method_flag("post")),
    )
)
#: The trigger name of a ``gh`` subcommand that is not a built-in (an alias or extension).
_SUBCOMMAND_TRIGGER: Final[str] = "subcommand"
#: The trigger name of a ``gh api`` call whose method or endpoint holds a shell expansion.
_EXPANSION_TRIGGER: Final[str] = "api with a shell expansion"
_PUNCTUATION: Final[frozenset[str]] = frozenset(";&|()<>")
_SUBSTITUTION_TEXT: Final[re.Pattern[str]] = re.compile(r"\$\(|`|<\(|>\(")
_NOT_SIMPLE_REASON: Final[str] = (
    "the command is not exactly one simple `{program}` command ({what}), so what `{program}` "
    "acts on cannot be judged"
)


def _starts_a_command(words: Sequence[str], index: int) -> bool:
    """Whether the word at ``index`` is where a command starts, past any wrapper or assignment."""
    previous = words[index - 1] if index else ""
    return (
        not index
        or previous in _COMMAND_STARTS
        or previous in _WRAPPERS
        or is_assignment_word(previous)
    )


def _has_non_builtin_subcommand(words: Sequence[str]) -> bool:
    """Whether a ``gh`` that starts a command names a subcommand that is no built-in.

    Such a subcommand is an alias or an extension. It carries no trigger token of its
    own, and an alias can expand to a command that deletes a branch.
    """
    return bool(_non_builtin_gh_calls(words))


#: Programs that run the text of a ``-c`` word as a command line.
_SHELLS: Final[frozenset[str]] = frozenset({"sh", "bash", "zsh", "dash", "ksh"})


def _statements(words: Sequence[str]) -> list[list[str]]:
    """``words`` cut at each list operator, which belongs to no statement."""
    cuts = [index for index, word in enumerate(words) if word in _LIST_OPERATORS]
    starts = [0, *(cut + 1 for cut in cuts)]
    return [list(words[first:last]) for first, last in zip(starts, [*cuts, None], strict=True)]


def _run_gh_indexes(statement: Sequence[str]) -> list[int]:
    """Where a ``gh`` word of ``statement`` is run: as its command, or behind a wrapper.

    What stands before it, past assignments and command-start words, must be nothing or lead
    with a wrapper (``timeout``, ``env``, ``xargs``) or a shell (``bash -c '...'``).
    """
    lead: str | None = None
    found: list[int] = []
    for index, word in enumerate(statement):
        program = posixpath.basename(word)
        if program == _GH and (lead is None or lead in _WRAPPERS or lead in _SHELLS):
            found.append(index)
        if lead is None and word not in _COMMAND_STARTS and not is_assignment_word(word):
            lead = program
    return found


def _non_builtin_gh_calls(words: Sequence[str]) -> list[list[str]]:
    """The words after ``gh`` of each run ``gh`` whose subcommand is no built-in."""
    calls: list[list[str]] = []
    for statement in _statements(_nested_words(words)):
        for index in _run_gh_indexes(statement):
            arguments = statement[index + 1 :]
            found = _first_subcommand(arguments)
            if found is not None and found[1] not in _BUILTINS:
                calls.append(arguments)
    return calls


def _has_unharmless_alias_call(text: str, words: Sequence[str]) -> bool:
    """Whether a run ``gh`` names a non-built-in subcommand that is not a harmless alias.

    The alias is expanded as for a bare ``gh`` command; an extension and an alias that
    deletes or moves a ref both count. A config that cannot be read raises its own refusal.

    Raises:
        GhDeleteRecognised: When the alias config cannot be read.
    """
    for arguments in _non_builtin_gh_calls(words):
        expanded = _expand_alias(text, arguments)
        if expanded is None:
            return True
        if _could_delete_a_ref(expanded) is not None or not _is_ref_free_gh([_GH, *expanded]):
            return True
    return False


def _statement_refusal(reason: str, words: Sequence[str], text: str) -> GhDeleteNotCanonical:
    """The refusal for ``words``, a recognised one when they hold a delete, sync or alias."""
    kind, verb = _words_kind(words)
    refusal = _non_canonical(reason, kind, verb, recognised=kind == _SYNC_KIND)
    if _has_unharmless_alias_call(text, words):
        return GhDeleteAliasUnjudgeable(refusal.reason, refusal.template)
    return refusal


def _trigger_tokens(text: str, words: Sequence[str]) -> set[str]:
    """The names of the trigger tokens in ``text`` and in the text rebuilt from ``words``."""
    rebuilt = " ".join(words)
    found = {
        name
        for name, pattern in _TRIGGER_PATTERNS
        if pattern.search(text) or pattern.search(rebuilt)
    }
    if _flags_a_pull_request_delete(words):
        found.add("-d")
    if _names_a_release_tag_delete(words):
        found.add(_CLEANUP_TAG)
    if _has_non_builtin_subcommand(words):
        found.add(_SUBCOMMAND_TRIGGER)
    if _has_unreadable_api_call(words):
        found.add(_EXPANSION_TRIGGER)
    return found


def _nested_words(words: Sequence[str]) -> list[str]:
    """``words`` and the words of any of them that is itself a command line (holds blanks).

    A script handed to a shell as one word is split again, so what it runs is read too.
    """
    nested: list[str] = []
    for word in words:
        nested.append(word)
        if any(mark in word for mark in (" ", "\t", "\n")):
            try:
                inner = linear_shlex.LinearShlex(word, posix=True, punctuation_chars=True)
                inner.whitespace_split = True
                nested.extend(_nested_words(list(inner)))
            except ValueError:
                nested.append(_UNSPLITTABLE_WORD)
    return nested


def _has_gh_word(words: Sequence[str]) -> bool:
    """Whether any shell word (or a command line held in one) names ``gh``."""
    return any(_GH_WORD.search(word) for word in _nested_words(words))


def _flags_a_pull_request_delete(words: Sequence[str]) -> bool:
    """Whether a ``gh`` statement has ``pr``, ``close|merge`` (or a word that may be one) and a ``d`` flag.

    The ``d`` flag is ``-d`` alone, in a short cluster, or ``--delete-branch``. It counts
    only inside the words of one ``gh`` statement: a ``-d`` of another command, or of
    another ``gh`` verb, is no ``gh pr close|merge`` flag. The words after the first ``gh`` of
    a statement include those after any later one, so only the first of each kind is read.
    """
    for statement in _statements(_nested_words(words)):
        named = [index for index, word in enumerate(statement) if _GH_WORD.search(word)]
        if not named:
            continue
        if _UNSPLITTABLE_WORD in statement[named[0] + 1 :]:
            return True
        plain = next((i for i in named if posixpath.basename(statement[i]) == _GH), None)
        glued = next((i for i in named if posixpath.basename(statement[i]) != _GH), None)
        if glued is not None:
            # `gh` glued to other text (an expansion, a brace list): what follows it in the
            # word cannot be separated, so the whole statement is read as one text.
            text = " ".join(statement[glued:])
            if _PR_WORD.search(text) and _D_FLAG.search(text):
                return True
        following = statement[plain + 1 :] if plain is not None else []
        names_verb = any(verb in following for verb in _PR_VERBS) or any(
            _unknown(argument) for argument in following
        )
        if _PR in following and names_verb and any(_is_delete_branch_word(w) for w in following):
            return True
    return False


def _names_a_release_tag_delete(words: Sequence[str]) -> bool:
    """Whether a ``gh`` statement among ``words`` could be ``release delete --cleanup-tag``."""
    for index, word in enumerate(words):
        if posixpath.basename(word) != _GH:
            continue
        end = next((i for i in range(index + 1, len(words)) if words[i] in _LIST_OPERATORS), None)
        if _deletes_a_release_tag(words[index + 1 : end]):
            return True
    return False


#: The option of ``gh api`` that names the method, with a value in the same word if it has one.
_METHOD_OPTION: Final[re.Pattern[str]] = re.compile(r"(?:-i?X|--method(?:=|$))(.*)", re.DOTALL)
_PATTERN_SIGN: Final[re.Pattern[str]] = re.compile(r"[*?\[]")


def _method_is_a_pattern(arguments: Sequence[str]) -> bool:
    """Whether the method is a pattern the shell fills in from file names (GitHub #837).

    No method has such a sign in its name, so quoted or not it is one nobody can read here.
    """
    for argument, after in zip(arguments, [*arguments[1:], ""], strict=True):
        found = _METHOD_OPTION.fullmatch(argument)
        if found is not None and _PATTERN_SIGN.search(found.group(1) or after):
            return True
    return False


def _has_unreadable_api_call(words: Sequence[str]) -> bool:
    """Whether a ``gh api`` call holds a shell expansion, so its method or endpoint is unknown.

    The words after the first ``gh`` of a statement include those after any later one.
    """
    for statement in _statements(words):
        programs = [posixpath.basename(word) for word in statement]
        if _GH not in programs:
            continue
        following = statement[programs.index(_GH) + 1 :]
        if API in following and (
            any(_unknown(argument) for argument in following) or _method_is_a_pattern(following)
        ):
            return True
    return False


def _not_simple_reason(
    text: str,
    words: Sequence[str],
    steps: Sequence[SimpleCommand],
    program: str = _GH,
) -> str | None:
    """Why ``text`` is not exactly one simple ``program`` command, or None when it is."""

    def refusal(what: str) -> str:
        return _NOT_SIMPLE_REASON.format(program=program, what=what)

    if _SUBSTITUTION_TEXT.search(text):
        return refusal("it holds a substitution")
    operator = next((word for word in words if word and set(word) <= _PUNCTUATION), None)
    if operator is not None:
        return refusal(f"it holds the operator `{operator}`, a subshell or a redirection")
    if len(steps) != 1:
        return refusal("it holds more than one command")
    head = words[0] if words else ""
    if is_assignment_word(head):
        return refusal(f"it assigns an environment variable (`{head.split('=', 1)[0]}`)")
    if head != program or steps[0].words[0] != program:
        return refusal(f"the command it runs is `{head}`, not `{program}`")
    return None


def single_command_problem(command: str, program: str) -> str | None:
    """Why ``command`` is not exactly one simple ``program`` command, or None when it is.

    The text the shell cannot execute (message values, unrun heredoc bodies) is taken out
    first, as for the ``gh`` routes. A wrapper, an environment assignment, a chain, a pipe,
    a subshell, a redirect or a substitution each make it something else.
    """
    text = _without_inert_text(command).strip()
    return _not_simple_reason(text, _command_words(text), simple_commands(text), program)


class GhDeleteRecognised(GhDeleteNotCanonical):
    """A ``gh`` command whose words the reader recognised as a ref delete or move.

    It is refused for its form, so it is a delete whatever its raw text looks like.
    """


class GhDeleteAliasUnjudgeable(GhDeleteRecognised):
    """A ``gh`` alias whose expansion cannot be read, so its words say nothing about a delete."""


def _alias_refusal(reason: str) -> GhDeleteAliasUnjudgeable:
    """The refusal for a ``gh`` alias that cannot be expanded."""
    return GhDeleteAliasUnjudgeable(reason, "")


_RECOGNISED_KINDS: Final[frozenset[str]] = frozenset({_PR_KIND, _API_KIND, _TAG_KIND, _MOVE_KIND})


def _non_canonical(
    reason: str, kind: str, verb: str, *, recognised: bool = False
) -> GhDeleteNotCanonical:
    """The refusal for a ref-deleting ``gh`` command that is not in its canonical form.

    The refusal is a :class:`GhDeleteRecognised` when the reader found a delete or ref
    move in the words (a ``pr``, ``api``, tag or move kind, or ``recognised``), and a plain
    :class:`GhDeleteNotCanonical` when the text could not be read.
    """
    if kind == _PR_KIND:
        template = _PR_CANONICAL.replace("{verb}", verb)
    elif kind == _API_KIND:
        template = _API_CANONICAL
    else:
        template = _ANY_CANONICAL if kind == _ANY_KIND else ""
    if recognised or kind in _RECOGNISED_KINDS:
        return GhDeleteRecognised(reason, template)
    return GhDeleteNotCanonical(reason, template)


def _words_kind(words: Sequence[str]) -> tuple[str, str]:
    """``(kind, verb)`` the words after the first ``gh`` word suggest, for a refusal's template."""
    index = next((i for i, word in enumerate(words) if posixpath.basename(word) == _GH), None)
    arguments = list(words[index + 1 :]) if index is not None else []
    kind = _could_delete_a_ref(arguments) if arguments else None
    verb = next((word for word in arguments if word in _PR_VERBS), "merge")
    if kind is not None and kind in (_PR_KIND, _API_KIND, _TAG_KIND, _SYNC_KIND):
        return kind, verb
    return _ANY_KIND, verb


def _canonical_pr(step: SimpleCommand, arguments: Sequence[str]) -> GhDeleteRoute:
    """The route of ``gh pr close|merge <number|branch> --delete-branch -R <host>/<owner>/<name>``.

    The options ``--merge``, ``--squash``, ``--rebase``, ``--match-head-commit <sha>``,
    ``--body``/``-b`` and ``--subject``/``-t`` may accompany a merge.

    Raises:
        GhDeleteNotCanonical: When the words are anything else.
    """
    verb = next((word for word in arguments if word in _PR_VERBS), "merge")

    def refuse(reason: str) -> GhDeleteNotCanonical:
        return _non_canonical(reason, _PR_KIND, verb)

    if len(arguments) < 2 or arguments[0] != _PR or arguments[1] not in _PR_VERBS:
        raise refuse("`pr` and `close`/`merge` are not the first two words after `gh`")
    verb = arguments[1]
    is_merge = verb == "merge"
    selectors: list[str] = []
    repository: str | None = None
    deleting = False
    strategies = 0
    index = 2
    while index < len(arguments):
        word = arguments[index]
        index += 1
        name, equals, attached = word.partition("=")
        if word == _DELETE_BRANCH_NAME:
            deleting = True
        elif name in _PR_VALUE_OPTIONS or (is_merge and name in _MERGE_ONLY_VALUE_OPTIONS):
            # An `=` value is read only on `--repo`; every other option takes a separate word.
            if equals and name != _REPO_NAME:
                raise refuse(f"`{word}` is not spelled as a separate value")
            if not equals:
                if index >= len(arguments):
                    raise refuse(f"`{word}` has no value")
                attached = arguments[index]
                index += 1
            if name in _PR_VALUE_OPTIONS:
                repository = attached
            elif name == "--match-head-commit" and not _COMMIT_PREFIX.fullmatch(attached):
                raise refuse("`--match-head-commit` does not name a commit")
        elif is_merge and word in _MERGE_STRATEGIES:
            strategies += 1
        elif not word.startswith("-") and _SELECTOR.fullmatch(word):
            selectors.append(word)
        else:
            raise refuse(f"`{word}` is not part of the canonical form")
    if not deleting:
        raise refuse("`--delete-branch` is not given as that exact word")
    if len(selectors) != 1:
        raise refuse("exactly one pull request number or branch name is required")
    if strategies > 1:
        raise refuse("more than one merge strategy is given")
    hosted = _HOSTED_REPOSITORY.fullmatch(repository) if repository is not None else None
    if hosted is None:
        raise refuse("the repository is not named with `-R <host>/<owner>/<name>`")
    host, owner, name = hosted.groups()
    return GhDeleteRoute(
        _PR_VERBS[verb], step, f"{owner}/{name}", selector=selectors[0], host=host.lower()
    )


def _canonical_api(step: SimpleCommand, arguments: Sequence[str]) -> GhDeleteRoute:
    """The route of ``gh api --hostname <host> -X DELETE repos/<owner>/<name>/git/refs/heads/<b>``.

    Raises:
        GhDeleteNotCanonical: When the words are anything else.
    """

    def refuse(reason: str) -> GhDeleteNotCanonical:
        return _non_canonical(reason, _API_KIND, "")

    if (
        len(arguments) != 6
        or arguments[0] != API
        or arguments[1] != "--hostname"
        or not _HOSTNAME.fullmatch(arguments[2])
        or arguments[3:5] != ["-X", _DELETE_METHOD]
    ):
        raise refuse("the words are not exactly `api --hostname <host> -X DELETE <endpoint>`")
    found = _CANONICAL_ENDPOINT.fullmatch(arguments[5])
    if found is None or not _CANONICAL_BRANCH.fullmatch(found.group(3)):
        raise refuse(
            f"the endpoint `{arguments[5]}` is not a literal "
            "`repos/<owner>/<name>/git/refs/heads/<branch>` path"
        )
    return GhDeleteRoute(
        API,
        step,
        f"{found.group(1)}/{found.group(2)}",
        ref=found.group(3),
        host=arguments[2].lower(),
    )


@request_memoised()
def _read_routes(
    command: str, cwd: Path | None
) -> tuple[tuple[GhDeleteRoute, ...], GhDeleteUnreadable | None]:
    """The routes of ``command`` and, when it cannot be read exactly, why not.

    Memoised for one request, so a query file is read once however often the command
    is asked about.
    """
    try:
        return tuple(_find_routes(command, cwd)), None
    except GhDeleteUnreadable as exc:
        return (), exc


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
        raise problem
    return list(routes)


def _find_routes(command: str, cwd: Path | None) -> list[GhDeleteRoute]:
    """The routes of ``command``, read without memoisation.

    A command that holds a ``gh`` token and a trigger token is refused unless it is
    exactly one simple ``gh`` command, and that command is a canonical delete or one the
    triggers are explained by (a draft pull request, a GraphQL request that was read).
    """
    text = _without_inert_text(command).strip()
    words = _command_words(text)
    if not (_GH_TOKEN.search(text) or _has_gh_word(words)):
        return []
    tokens = _trigger_tokens(text, words)
    if not tokens:
        return []
    steps = simple_commands(text)
    reason = _not_simple_reason(text, words, steps)
    if reason is None:
        return _judge_gh_step(steps[0], text, tokens, cwd)
    if _is_timed_ref_free_gh(text, words, steps) or _only_reads_graphql(text, words, steps):
        return []
    # #757: the refusal names what it read, so a false positive can be diagnosed.
    named = ", ".join(f"`{name}`" for name in sorted(tokens))
    reason = f"{reason}; it carries {named}"
    if _SUBSTITUTION_TEXT.search(text) or any(
        word and set(word) <= _PUNCTUATION and word not in _LIST_OPERATORS for word in words
    ):
        raise _statement_refusal(reason, words, text)
    return _judge_statements(text, words, steps, reason)


#: Redirects that only write what a command prints; a heredoc or an input is none of them.
_OUTPUT_REDIRECTS: Final[frozenset[str]] = frozenset({">", ">>", ">|", "&>", "&>>", ">&"})


def _only_reads_graphql(text: str, words: Sequence[str], steps: Sequence[SimpleCommand]) -> bool:
    """Whether every ``gh`` of the command is a readable GraphQL call, whatever is redirected.

    :func:`_judge_statements` takes no redirect, which would refuse a plain
    ``gh api graphql ... > out.json`` (GitHub #851). The steps carry no redirect, so each
    is judged as it stands; the statements beside them may only handle data.
    """
    operators = {word for word in words if word and set(word) <= _PUNCTUATION | {"&", "|"}}
    if (
        _SUBSTITUTION_TEXT.search(text)
        or not operators <= _LIST_OPERATORS | _OUTPUT_REDIRECTS
        or _pipes_into_a_program(words)
    ):
        return False
    unquoted = _unquoted_expansions(text)
    loop_names = _loop_names(steps)
    for step in steps:
        statement = _without_leading_keywords(step.words)
        if all(is_assignment_word(word) for word in statement) or _is_harmless_graphql(
            statement, unquoted, loop_names
        ):
            continue
        if not _is_data_only(statement) or _has_gh_word(statement[1:]):
            return False
    return True


def _loop_names(steps: Sequence[SimpleCommand]) -> set[str]:
    """The names the ``for`` loops of a command set."""
    return {step.words[1] for step in steps if step.words[:1] == (_FOR,) and step.words[1:]}


def _is_timed_ref_free_gh(text: str, words: Sequence[str], steps: Sequence[SimpleCommand]) -> bool:
    """Whether ``text`` is one ``timeout <duration> gh ...`` command that cannot touch a ref.

    ``timeout`` with a plain duration and no option of its own only runs the words after it,
    so the ``gh`` call is judged as if it stood alone, and passes only when it is ref-free
    (:func:`_is_ref_free_gh`). A canonical delete under ``timeout`` stays refused: only the
    harmless kinds are read through the wrapper (#1024). An expansion anywhere, an operator
    or a second command leaves it refused.
    """
    if len(steps) != 1 or _SUBSTITUTION_TEXT.search(text):
        return False
    statement = list(steps[0].words)
    return (
        statement == list(words)
        and len(statement) > 3
        and statement[0] == _TIMEOUT
        and _DURATION.fullmatch(statement[1]) is not None
        and statement[2] == _GH
        and not any(_unknown(word) for word in statement)
        and _is_ref_free_gh(statement[2:])
    )


#: Programs that read their arguments as data and never run them, so ``gh`` text in a
#: quoted argument of one is no ``gh`` command.
_DATA_ONLY_PROGRAMS: Final[frozenset[str]] = frozenset(
    {
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "jq",
        "cat",
        "head",
        "tail",
        "wc",
        "sort",
        "uniq",
        "cut",
        "echo",
        "printf",
        "test",
        "true",
    }
)
#: Options of a data-only program that name a command to run, so the program is judged
#: as one that runs its arguments when given (an unambiguous prefix counts).
_EXECUTING_OPTIONS: Final[dict[str, tuple[str, ...]]] = {
    "rg": ("--pre", "--hostname-bin"),
    "sort": ("--compress-program",),
}
_PIPE_OPERATORS: Final[frozenset[str]] = frozenset({"|", "|&"})
#: Words that start a command line's next command: the command follows them.
_LEADING_KEYWORDS: Final[frozenset[str]] = frozenset(
    {"do", "then", "else", "elif", "if", "while", "until", "!"}
)
#: ``gh`` subcommands that cannot delete or move a ref, whatever their arguments say.
_REF_FREE_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {"issue", "search", "run", "label", "gist", "status", "workflow", "cache"}
)
#: ``gh`` subcommands that can (``pr close|merge``, ``release delete``) and the verbs of them that cannot.
_REF_FREE_VERBS: Final[dict[str, frozenset[str]]] = {
    "pr": frozenset(
        {"view", "list", "checks", "diff", "status", "checkout", "create", "comment", "review"}
    ),
    "release": frozenset({"view", "list", "download", "create", "upload", "edit"}),
    # #757: listing aliases writes nothing; `set`, `import` and `delete` stay judged.
    _ALIAS: frozenset({"list"}),
}
_MAX_LOOP_ITEMS: Final[int] = 20
_LOOP_ITEM: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]+")
_LOOP_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _runs_its_arguments(program: str, arguments: Sequence[str]) -> bool:
    """Whether a data-only program is given an option that makes it run a command."""
    for option in _EXECUTING_OPTIONS.get(program, ()):
        for word in arguments:
            name = word.partition("=")[0]
            if name.startswith("--") and len(name) > 2 and option.startswith(name):
                return True
    return False


#: One expansion after a ``$``: a name, a braced form or a special parameter.
_EXPANSION: Final[re.Pattern[str]] = re.compile(r"\$(\w+|\{[^}]*\}|[@*#?$!(-])")
_COMMENT_START: Final[str] = " \t\n;&|("


def _unquoted_expansions(text: str) -> set[str] | None:
    """The expansions of ``text`` read outside double quotes, or None when it is not followed.

    A double-quoted value never splits into more words, so what it holds cannot add an
    option to the command it is given to, except ``"$@"`` and an ``@`` form of ``${...}``
    (``"${a[@]}"``), which give one word per element and so count as read outside quotes.
    The quoting is read here, as the shell words no
    longer carry it. Each entry is what follows the ``$`` (``n``, ``{n}``). None means the
    quoting cannot be trusted: a ``#`` that starts a comment (a quote in it would shift every
    later read), a backtick, or a quoting form this scan does not follow (``$'...'``, ``$"..."``).
    """
    if "$'" in text or '$"' in text or "`" in text:
        return None
    found: set[str] = set()
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 2
            continue
        if quote:
            if char == quote:
                quote = ""
            elif quote == '"' and char == "$":
                read = _EXPANSION.match(text, index)
                if read is not None and _splits_in_double_quotes(read.group(1)):
                    found.update({read.group(1), "@"})
        elif char in "'\"":
            quote = char
        elif char == "#" and (index == 0 or text[index - 1] in _COMMENT_START):
            return None
        elif char == "$":
            read = _EXPANSION.match(text, index)
            if read is not None:
                found.add(read.group(1))
        index += 1
    return found


def _splits_in_double_quotes(expansion: str) -> bool:
    """Whether an expansion (what follows its ``$``) gives several words even in double quotes."""
    return expansion == "@" or (expansion.startswith("{") and "@" in expansion)


def _is_read_in(unquoted: set[str], name: str) -> bool:
    """Whether the variable ``name`` is among the expansions read outside double quotes."""
    braced = re.compile(rf"\{{[!#]?{re.escape(name)}\b")
    return any(read == name or braced.match(read) for read in unquoted)


def _loop_bindings(
    steps: Sequence[SimpleCommand], unquoted: set[str] | None
) -> dict[str, tuple[str, ...]]:
    """The loop variables whose every value is known: ``for NAME in <literal words>``.

    A variable is bound only when it is read solely inside double quotes (see
    :func:`_unquoted_expansions`), so a value it is given later cannot change which words
    the command is made of. A loop that lists anything but plain literal words (an
    expansion, a glob, many items) is left out, as its values cannot be known.
    """
    bindings: dict[str, tuple[str, ...]] = {}
    if unquoted is None:
        return bindings
    for step in steps:
        words = step.words
        if len(words) < 3 or words[0] != _FOR or words[2] != "in":
            continue
        name, items = words[1], words[3:]
        if (
            _LOOP_NAME.fullmatch(name)
            and 0 < len(items) <= _MAX_LOOP_ITEMS
            and all(_LOOP_ITEM.fullmatch(item) for item in items)
            and not _is_read_in(unquoted, name)
        ):
            bindings[name] = tuple(items)
    return bindings


def _bound_words(words: Sequence[str], bindings: dict[str, tuple[str, ...]]) -> list[list[str]]:
    """``words`` once for every combination of values of the loop variables they read."""
    patterns = {
        name: re.compile(rf"\$\{{{name}\}}|\${name}(?!\w)")
        for name in bindings
        if any(f"${name}" in word or f"${{{name}}}" in word for word in words)
    }
    names = list(patterns)
    return [
        [_substitute(word, dict(zip(names, combination, strict=True)), patterns) for word in words]
        for combination in itertools.product(*(bindings[name] for name in names))
    ]


def _substitute(word: str, values: dict[str, str], patterns: dict[str, re.Pattern[str]]) -> str:
    """``word`` with each known loop variable replaced by its value."""
    for name, value in values.items():
        word = patterns[name].sub(value, word)
    return word


def _without_leading_keywords(words: Sequence[str]) -> list[str]:
    """``words`` without the keywords (``do``, ``then``, ``while``...) the command follows."""
    statement = list(words)
    while statement and statement[0] in _LEADING_KEYWORDS:
        statement.pop(0)
    return statement


def _without_starters(statement: Sequence[str]) -> Sequence[str]:
    """``statement`` without the words in front that only start the program behind them.

    Any other option of theirs, or a value ``env`` sets, leaves them in place: the statement
    is then no data-only one.
    """
    at = 0
    while at < len(statement):
        word, *behind = statement[at : at + 3]
        if word == _NICE and behind[:1] == [_NICE_OPTION]:
            if not _NICENESS.fullmatch("".join(behind[1:])):
                break
            at += 3
        elif word in _PLAIN_STARTERS:
            at += 1
        elif word == _TIMEOUT and behind and _DURATION.fullmatch(behind[0]):
            at += 2
        else:
            break
    return statement[at:]


def _is_data_only(statement: Sequence[str]) -> bool:
    """Whether the statement runs a data-only program that is given no option that runs a command."""
    statement = _without_starters(statement)
    return (
        bool(statement)
        and statement[0] in _DATA_ONLY_PROGRAMS
        and not _runs_its_arguments(statement[0], statement[1:])
    )


def _loops_only_print(steps: Sequence[SimpleCommand]) -> bool:
    """Whether every ``for`` loop lists plain text and nothing in the command could run it.

    An item that is an expansion may run a command itself, and one that starts with a dash
    could be an option that makes a data-only program run something.
    """
    for step in steps:
        statement = _without_leading_keywords(step.words)
        if statement[:1] == [_FOR]:
            if any(item.startswith("-") or "$" in item or "`" in item for item in statement[3:]):
                return False
        elif statement and statement != ["done"] and not _is_data_only(statement):
            return False
    return True


def _pipes_into_a_program(words: Sequence[str]) -> bool:
    """Whether a pipe in ``words`` feeds a statement that is not a data-only program.

    The pipe is read from the shell words, not from the parsed commands: a wrapper such as
    ``xargs`` or ``sh -c`` is read as the command it runs, which drops the pipe.
    """
    for index, word in enumerate(words):
        if word not in _PIPE_OPERATORS:
            continue
        rest = words[index + 1 :]
        end = next((i for i, other in enumerate(rest) if other in _LIST_OPERATORS), len(rest))
        receiver = _without_leading_keywords(rest[:end])
        if not _is_data_only(receiver) and not _is_text_receiver(receiver):
            return True
    return False


def _is_text_receiver(statement: Sequence[str]) -> bool:
    """Whether the statement is a program that reads its stdin as message text (#757).

    That is one of :data:`_TEXT_RECEIVERS`, bare or behind ``timeout <duration>``. Any
    other wrapper, an option of ``timeout``, or a receiver that names ``gh`` is not one.
    """
    program = list(statement)
    if len(program) > 2 and program[0] == _TIMEOUT and _DURATION.fullmatch(program[1]):
        program = program[2:]
    return (
        bool(program)
        and program[0] in _TEXT_RECEIVERS
        and not any(posixpath.basename(word) == _GH for word in program[1:])
    )


def _plain_get_of_a_plain_endpoint(arguments: Sequence[str]) -> bool:
    """Whether the words after ``gh`` are ``api <literal non-ref endpoint>`` with no writing option."""
    if not arguments or arguments[0] != API:
        return False
    options: list[str] = []

    def on_value(option: str, _value: str) -> None:
        options.append(option)

    def on_flag(_option: str, _value: str) -> None:
        return None

    positional, broken = _walk_options(
        list(arguments[1:]), _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    writes = {"X", "--method", "--input", *_FIELD_OPTIONS}
    return (
        not broken
        and len(positional) == 1
        and not writes.intersection(options)
        and _is_plainly_not_a_ref_endpoint(positional[0])
    )


def _without_unknown_words(
    statement: Sequence[str],
    bound: Sequence[str],
    unquoted: set[str] | None,
    refusal: GhDeleteNotCanonical,
) -> list[str]:
    """``bound`` with each word that still holds an expansion replaced by a neutral word.

    ``bound`` is ``statement`` with loop values put in. A remaining expansion read outside
    double quotes (or any, when the quoting was not followed) is unknown and refused. A
    double-quoted one cannot add words, so it is allowed only if the statement is ref-free
    with it, and with every loop value, replaced by a neutral word: a value that stands in a
    subcommand, a verb, a method, a field or an input option would delete or write.

    Raises:
        GhDeleteNotCanonical: ``refusal``, when an expansion cannot be set aside.
    """
    unknown = {index for index, word in enumerate(bound) if "$" in word}
    for index in unknown:
        names = {name for read in _EXPANSION.finditer(bound[index]) for name in _names_in(read)}
        if unquoted is None or any(_is_read_in(unquoted, name) for name in names):
            raise refusal
    neutral = [
        "x" if index in unknown or word != original else word
        for index, (original, word) in enumerate(zip(statement, bound, strict=True))
    ]
    if neutral != list(bound) and not _is_ref_free_gh(neutral):
        raise refusal
    return neutral if unknown else list(bound)


def _names_in(read: re.Match[str]) -> list[str]:
    """The variable names an expansion match refers to (a special parameter names itself).

    An ``@`` in a braced form (``${@:2}``, ``${a[@]}``) is named too, as the elements it
    gives are words of their own.
    """
    body = read.group(1)
    return re.findall(r"\w+|@", body) or [body]


def _is_ref_free_gh(statement: Sequence[str]) -> bool:
    """Whether a ``gh`` statement is of a kind that cannot delete or move a ref.

    That is a subcommand of :data:`_REF_FREE_SUBCOMMANDS`, a verb of :data:`_REF_FREE_VERBS`,
    or a plain GET of a literal endpoint that names no ref, branch or GraphQL path.
    """
    arguments = list(statement[1:])
    found = _first_subcommand(arguments)
    if found is None:
        return False
    index, name = found
    if name in _REF_FREE_SUBCOMMANDS:
        return True
    if name in _REF_FREE_VERBS:
        verb = _first_subcommand(arguments[index + 1 :])
        return verb is not None and verb[1] in _REF_FREE_VERBS[name]
    return name == API and (
        _plain_get_of_a_plain_endpoint(arguments) or _is_settings_write(arguments)
    )


#: A variable of a GraphQL document, and one that the document itself declares.
_GQL_VARIABLE: Final[re.Pattern[str]] = re.compile(r"\$(\w*)")
_GQL_DECLARED: Final[re.Pattern[str]] = re.compile(r"\$(\w+)\s*:")
#: A field written ``name=value``, whose name the shell does not compute.
_NAMED_FIELD: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][\w\[\]]*=.*", re.DOTALL)
_QUERY_FIELD: Final[str] = "query="


def _is_harmless_graphql(
    statement: Sequence[str], unquoted: set[str] | None, loop_names: set[str]
) -> bool:
    """Whether a ``gh`` statement is a GraphQL call whose whole document is written out.

    One statement of a list (GitHub #851), so no file is read: an earlier statement may
    write it. The document must hold no ref mutation, and every ``$name`` in it must be a
    variable it declares and no loop sets; any other ``$`` may be the shell's, whose value
    is not known. In the other words an expansion must stand in double quotes, after the
    name of a field, so that it can add neither a word nor a document.
    """
    arguments = list(statement[1:])
    if arguments[:1] != [API] or unquoted is None:
        return False
    fields: list[str] = []
    other: list[str] = []

    def on_value(option: str, value: str) -> None:
        (fields if option in _FIELD_OPTIONS else other).append(value)
        if option == _INPUT_NAME:
            other.append("$")

    def on_flag(_option: str, _value: str) -> None:
        return None

    positional, broken = _walk_options(
        arguments[1:], _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    if broken or len(positional) != 1 or not _GRAPHQL_ENDPOINT.fullmatch(positional[0]):
        return False
    documents = [field for field in fields if field.startswith(_QUERY_FIELD)]
    values = [field for field in fields if not field.startswith(_QUERY_FIELD)]
    if not documents or any("$" in word for word in other):
        return False
    if not all(_NAMED_FIELD.fullmatch(value) for value in values):
        return False
    read_by_the_shell = {
        name for value in values for read in _EXPANSION.finditer(value) for name in _names_in(read)
    }
    return not any(_is_read_in(unquoted, name) for name in read_by_the_shell) and all(
        _is_harmless_document(field.removeprefix(_QUERY_FIELD), loop_names) for field in documents
    )


def _is_harmless_document(document: str, loop_names: set[str]) -> bool:
    """Whether a GraphQL ``document`` is written out in full and touches no git ref."""
    code = _GQL_NOISE.sub(" ", document)
    names = set(_GQL_VARIABLE.findall(code))
    return (
        not document.startswith("@")
        and "`" not in code
        and names <= set(_GQL_DECLARED.findall(code)) - loop_names
        and _graphql_ref_mutation(document) is None
    )


def _judge_statements(
    text: str,
    words: Sequence[str],
    steps: Sequence[SimpleCommand],
    reason: str,
) -> list[GhDeleteRoute]:
    """A command that holds a list, a pipe or a loop, read statement by statement.

    It never returns a route: it returns ``[]`` when every statement is harmless, and
    refuses otherwise. A statement of a data-only program (:data:`_DATA_ONLY_PROGRAMS`, with
    no word that is ``gh`` itself) is data. A ``gh`` statement is harmless when none of the
    trigger tokens is its own, it is ref-free (:func:`_is_ref_free_gh`), or it is a
    GraphQL call that can be read here (:func:`_is_harmless_graphql`). Any other
    statement naming ``gh`` (a shell, an interpreter, a wrapper, an assignment, a loop
    header), and any that is not data-only but receives a pipe, is refused with ``reason``.

    Raises:
        GhDeleteNotCanonical: When a statement could delete or move a ref, or is not judged.
    """
    refusal = _statement_refusal(reason, words, text)
    if _pipes_into_a_program(words):
        raise refusal
    unquoted = _unquoted_expansions(text)
    bindings = _loop_bindings(steps, unquoted)
    loop_names = _loop_names(steps)
    only_prints = _loops_only_print(steps)
    for step in steps:
        statement = _without_leading_keywords(step.words)
        if not statement or (only_prints and statement[0] == _FOR):
            continue
        head = statement[0]
        if _is_data_only(statement) and not any(
            posixpath.basename(word) == _GH for word in statement[1:]
        ):
            continue
        if head == _GH:
            if _is_harmless_graphql(statement, unquoted, loop_names):
                continue
            for bound in _bound_words(statement, bindings):
                swapped = _without_unknown_words(statement, bound, unquoted, refusal)
                _require_harmless(swapped, refusal)
        elif _GH_TOKEN.search(" ".join(statement)) or _has_gh_word(statement):
            raise refusal
    _require_no_shown_delete(words, reason)
    return []


def _shell_programs(words: Sequence[str]) -> list[tuple[int, str, list[str]]]:
    """Each ``sh -c`` program in ``words``: where its shell stands, its text and its arguments."""
    programs: list[tuple[int, str, list[str]]] = []
    for index, word in enumerate(words):
        if posixpath.basename(word) not in _SHELLS:
            continue
        end = next(
            (i for i in range(index + 1, len(words)) if words[i] in _LIST_OPERATORS), len(words)
        )
        option = next(
            (i for i in range(index + 1, end) if _PROGRAM_OPTION.fullmatch(words[i])), end
        )
        if option + 1 < end:
            programs.append((index, words[option + 1], list(words[option + 2 : end])))
    return programs


#: The longest text a known value is read to: one that is put into itself doubles each time.
_LONGEST_VALUE: Final[int] = 4096


def _with_values(word: str, values: dict[str, str]) -> str:
    """``word`` with the known values put in, and a neutral text for each unknown one."""
    if "$" not in word:
        return word
    parts: list[str] = []
    length = position = 0
    for read in _EXPANSION.finditer(word):
        if length > _LONGEST_VALUE:
            break
        parts += [word[position : read.start()], values.get(read[1].strip("{}"), _PRINTED_WORD)]
        length += sum(map(len, parts[-2:]))
        position = read.end()
    return "".join([*parts, word[position:]])[:_LONGEST_VALUE]


def _assign(values: dict[str, str], words: Sequence[str]) -> None:
    """Put the value of each ``NAME=value`` of ``words`` into ``values``."""
    for word in words:
        if is_assignment_word(word):
            name, _equals, value = word.partition("=")
            values[name] = _with_values(value, values)


#: All arguments, each a word of its own whatever blanks it holds.
_EACH_ARGUMENT: Final[re.Pattern[str]] = re.compile(r'"\$(?:@|\{@\})"')


def _filled(
    statement: Sequence[str],
    values: dict[str, str],
    arguments: Sequence[str],
    unquoted: set[str] | None,
) -> list[str]:
    """``statement`` with the known values put in, ``arguments`` for a ``$@``.

    A value that is a word by itself is split at its blanks, except in double quotes, where it
    stays one word (:func:`_unquoted_expansions`), so a field text adds no option.
    """
    filled: list[str] = []
    for word in statement:
        read = _EXPANSION.fullmatch(word)
        shown = _with_values(word, values)
        if read is None:
            filled.append(shown)
        elif read[1] in ("@", "{@}"):
            filled += arguments
        elif unquoted is None or _is_read_in(unquoted, read[1].strip("{}")):
            filled += shown.split()
        else:
            filled.append(shown)
    return filled


def _require_no_shown_delete(words: Sequence[str], reason: str) -> None:
    """Refuse a delete whose words the command itself gives to an ``sh -c`` program (#1207).

    A variable set in the program or in front of it, and an argument of the program, can hold
    an option and a path at once. Only values the command shows are read: one it does not show
    says nothing about a delete.

    Raises:
        GhDeleteRecognised: When a ``gh`` call of a program deletes or moves a ref.
    """
    outside: dict[str, str] = {}
    read_up_to = 0
    for shell, program, arguments in _shell_programs(words):
        _assign(outside, words[read_up_to:shell])
        read_up_to = shell
        if "$" not in program:
            continue
        given = [_with_values(word, outside) for word in arguments]
        values = outside | {str(place): word for place, word in enumerate(given)}
        values["@"] = values["*"] = " ".join(given[1:])
        each = given[1:] if _EACH_ARGUMENT.search(program) else values["@"].split()
        unquoted = _unquoted_expansions(program)
        for step in simple_commands(program):
            statement = _without_leading_keywords(step.words)
            if statement and all(is_assignment_word(word) for word in statement):
                _assign(values, statement)
                continue
            if statement[:1] != [_GH] or not any("$" in word for word in statement):
                continue
            filled = _filled(statement, values, each, unquoted)
            kind, verb = _words_kind(filled)
            if kind == _PR_KIND or _api_ref_action_shown(filled[1:]):
                raise _non_canonical(reason, kind, verb, recognised=True)


def _api_ref_action_shown(arguments: Sequence[str]) -> bool:
    """Whether the words after ``gh`` are an ``api`` call that deletes or moves a ref for certain."""
    return API in arguments and _api_ref_action(arguments) in ("delete", "move")


def _require_harmless(statement: Sequence[str], refusal: GhDeleteNotCanonical) -> None:
    """Raise ``refusal`` (or the tag refusal) unless the ``gh`` statement cannot touch a ref."""
    if not _trigger_tokens(" ".join(statement), list(statement)) or _is_ref_free_gh(statement):
        return
    if _deletes_a_release_tag(statement[1:]):
        raise _non_canonical(_TAG_REASON, _TAG_KIND, "")
    if _has_non_builtin_subcommand(statement):
        # An alias is not expanded inside a list, and it can expand to a delete.
        raise _alias_refusal(_ALIAS_UNREAD_REASON)
    raise refusal


def _judge_gh_step(
    step: SimpleCommand, text: str, tokens: set[str], cwd: Path | None
) -> list[GhDeleteRoute]:
    """The routes of one simple ``gh`` command ``step``, whose trigger tokens are ``tokens``.

    ``text`` is the whole command line, where ``gh``'s config directory may be named.
    """
    arguments = list(step.words[1:])
    if _is_plain_api_call(arguments) or _is_settings_write(arguments):
        return []
    expanded = _expand_alias(text, arguments)
    if expanded is not None:
        arguments = expanded
        step = replace(step, words=(_GH, *arguments))
        tokens |= _trigger_tokens(" ".join(arguments), [_GH, *arguments])
    if arguments and arguments[0] == API:
        # A GraphQL request that deletes a ref is refused with its own reason.
        _check_graphql_request(step, arguments[1:], cwd)
    kind = _could_delete_a_ref(arguments)
    verb = next((word for word in arguments if word in _PR_VERBS), "merge")
    if kind == _SYNC_KIND:
        raise _non_canonical(_SYNC_REASON, kind, "", recognised=True)
    if kind == _TAG_KIND:
        raise _non_canonical(_TAG_REASON, kind, "")
    if kind == _PR_KIND:
        return [_canonical_pr(step, arguments)]
    if kind == _API_KIND:
        if _api_ref_action(arguments) == "move":
            raise _non_canonical(_MOVE_REASON, _MOVE_KIND, "")
        return [_canonical_api(step, arguments)]
    if _is_ref_free_gh([_GH, *arguments]):
        return []  # what a read-only command searches for is text (GitHub #1185)
    unexplained = _unexplained_triggers(tokens, arguments)
    if unexplained:
        names = ", ".join(f"`{name}`" for name in sorted(unexplained))
        raise _non_canonical(
            f"the command carries {names}, which could delete or move a branch", _ANY_KIND, verb
        )
    return []


#: A ``body`` or ``title`` field whose whole value is what ``cat`` prints of one plain path,
#: in double quotes: one word of data, whatever the file holds.
_TEXT_FIELD_FROM_A_FILE: Final[re.Pattern[str]] = re.compile(
    r"(?<=[ ])(?P<option>-f|-F|--field|--raw-field)[ ]+"
    r"(?:(?P<name>body|title)=\"|\"(?P<quoted_name>body|title)=)"
    r"\$\(cat[ ]+[A-Za-z0-9_./][A-Za-z0-9_./-]*\)\"(?=[ ;\n]|\Z)"
)


def _without_text_fields_from_files(command: str) -> str:
    """``command`` with each :data:`_TEXT_FIELD_FROM_A_FILE` value replaced by a plain word.

    Only one that starts outside quotes: inside another string its quotes would end that
    string, and what the file holds would be split into words.
    """
    unquoted = mask_quoted(command, keep_double=False)

    def plain(found: re.Match[str]) -> str:
        option = found["option"]
        if not unquoted.startswith(option, found.start()):
            return found[0]
        return f"{option} {found['name'] or found['quoted_name']}={MESSAGE_BODY_WORD}"

    return _TEXT_FIELD_FROM_A_FILE.sub(plain, command)


#: What may follow the heredoc operator of a sent message: its receipt, cut to a width.
_RECEIPT: Final[re.Pattern[str]] = re.compile(r"(?: +2>&1)?(?: +\| +cut +-c *[0-9,-]+)? *\n")
#: More substitutions than this in one message leave its text as it is.
_MOST_SUBSTITUTIONS: Final[int] = 50
#: A substitution holding no other one.
_WHOLE_SUBSTITUTION: Final[re.Pattern[str]] = re.compile(
    r"\$\((?:[^()'\"`\\]|'[^'\n]*'|\"[^\"$`\\\n]*\")*\)"
)


def _without_sent_prose(command: str) -> str:
    """``command`` with each message sent from an unquoted heredoc cut to its substitutions.

    Bash runs what a substitution in such a text holds and nothing else of it. A text
    whose substitutions cannot all be read, a verb whose output goes anywhere but to a cut
    receipt, and a command that says what ``teamchat`` is keep the text as it is.
    """
    if MESSAGE_SINK_HEAD not in command:
        return command
    kept: list[str] = []
    copied_to = 0
    for heredoc in scan_heredocs(command).heredocs:
        operator = heredoc.operator
        line_start = command.rfind("\n", 0, operator.start) + 1
        if (
            operator.quoted
            or not heredoc.terminated
            or line_start < copied_to
            or not _RECEIPT.fullmatch(command, operator.end, heredoc.body_start)
            or not is_message_sink_stage(command[line_start : operator.start])
        ):
            continue
        body = command[heredoc.body_start : heredoc.closer_start]
        if body.count("$(") > _MOST_SUBSTITUTIONS:
            continue
        prose = _WHOLE_SUBSTITUTION.sub("", body)
        if "$(" in prose or "`" in prose:
            continue
        kept.append(command[copied_to : heredoc.body_start])
        kept.extend(f"{found}\n" for found in _WHOLE_SUBSTITUTION.findall(body))
        copied_to = heredoc.closer_start
    if not kept:
        return command
    shown = "".join([*kept, command[copied_to:]])
    return shown if teamchat_is_unshadowed(shown) else command


def _without_inert_text(command: str) -> str:
    """``command`` with the text the shell cannot execute taken out of it.

    That is the value of a ``git`` commit, tag or merge message that cannot substitute, the
    body, title and body-file path of a ``gh issue|pr`` comment, create or edit (same
    condition), the body of a quoted-delimiter heredoc whose receivers only read it as text (never one
    that is piped on to a shell, sits in a substitution or feeds an interpreter), and a text field
    of ``gh api`` filled from a file. A message sent from an unquoted heredoc is cut to
    what it substitutes.
    """
    command = _without_sent_prose(command)
    stripped = strip_message_bodies(strip_unrun_heredoc_bodies(command, _TEXT_RECEIVERS))
    return _without_text_fields_from_files(
        stripped.replace(f"<{MESSAGE_BODY_WORD}>", MESSAGE_BODY_WORD)
    )


def _is_plain_api_call(arguments: Sequence[str]) -> bool:
    """Whether the words after ``gh`` are a ``gh api`` call that deletes and moves no branch.

    Either a GET (no method, no field and no input option) of any endpoint, or a DELETE, or
    a POST or PATCH with any field, of a literal endpoint that is plainly not under
    ``git/refs`` or ``branches``, not a repository itself and not GraphQL. None takes an
    input option, names more than one endpoint or holds a shell expansion.
    """
    if not arguments or arguments[0] != API or any(_unknown(word) for word in arguments):
        return False
    methods: list[str] = []
    fields: list[str] = []
    inputs: list[str] = []

    def on_value(option: str, value: str) -> None:
        if option in ("X", "--method"):
            methods.append(value.lstrip("=").upper())
        elif option in _FIELD_OPTIONS:
            fields.append(option)
        elif option == _INPUT_NAME:
            inputs.append(option)

    def on_flag(_option: str, _value: str) -> None:
        return None

    positional, broken = _walk_options(
        list(arguments[1:]), _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    if broken or inputs or len(positional) != 1 or len(methods) > 1:
        return False
    if not methods and not fields:
        return True
    method = methods[0] if methods else "POST"
    if fields and method not in _FIELD_METHODS:
        return False
    if method == _DELETE_METHOD and _names_a_settings_part(positional[0]):
        # Removing a ruleset takes away the cover against force pushes and deletes (#1024).
        return False
    return method in (_DELETE_METHOD, *_FIELD_METHODS) and _is_plainly_not_a_ref_endpoint(
        positional[0]
    )


def _is_plainly_not_a_ref_endpoint(endpoint: str) -> bool:
    """Whether ``endpoint`` is a literal REST path that is clearly no ref, branch or GraphQL one."""
    lowered = endpoint.lower()
    return (
        _LITERAL_ENDPOINT.fullmatch(endpoint) is not None
        and _REPOSITORY_ENDPOINT.fullmatch(endpoint) is None
        and ".." not in endpoint
        and not any(part in lowered for part in _REF_ENDPOINT_PARTS)
    )


def _names_a_settings_part(endpoint: str) -> bool:
    """Whether any path segment of ``endpoint`` is ``rulesets`` or ``protection``.

    Loose on purpose: it decides what a DELETE may NOT pass as, so a trailing slash, a
    query string or a sub-path :data:`_SETTINGS_ENDPOINT` does not list still counts.
    """
    segments = endpoint.partition("?")[0].lower().split("/")
    return any(segment in _SETTINGS_PARTS for segment in segments)


def _is_settings_write(arguments: Sequence[str]) -> bool:
    """Whether the words after ``gh`` are an ``api`` call on a protection or ruleset endpoint.

    The endpoint is one literal :data:`_SETTINGS_ENDPOINT` path, so a GET, POST, PUT or
    PATCH, with any field or ``--input`` body, changes a setting and moves and deletes no
    ref (#1024; the GET of these paths was #851, an earlier POST false positive #729). A
    DELETE (removing the protection), a shell expansion, a second endpoint, a ``..`` or
    more than one method leaves the call judged as before.
    """
    if not arguments or arguments[0] != API or any(_unknown(word) for word in arguments):
        return False
    methods: list[str] = []

    def on_value(option: str, value: str) -> None:
        if option in ("X", "--method"):
            methods.append(value.lstrip("=").upper())

    def on_flag(_option: str, _value: str) -> None:
        return None

    positional, broken = _walk_options(
        list(arguments[1:]), _API_VALUE_LETTERS, _API_VALUE_NAMES, on_value, on_flag
    )
    return (
        not broken
        and len(positional) == 1
        and len(methods) <= 1
        and all(method in _SETTINGS_METHODS for method in methods)
        and ".." not in positional[0]
        and _SETTINGS_ENDPOINT.fullmatch(positional[0]) is not None
    )


def _unexplained_triggers(tokens: set[str], arguments: Sequence[str]) -> set[str]:
    """The trigger tokens of a ``gh`` command that is no delete and that nothing accounts for.

    ``-d`` of ``gh pr create`` is the draft flag, and a GraphQL request (whose document
    was read, and holds no ref mutation) carries ``graphql``, a ``POST`` method, an
    ``--input`` body or the ``$`` of a GraphQL variable. A subcommand that is no built-in was looked up as an alias.
    """
    remaining = tokens - {_SUBCOMMAND_TRIGGER}
    if arguments[:2] == [_PR, "create"]:
        remaining.discard("-d")
    if arguments[:1] == [API] and any(_GRAPHQL_ENDPOINT.fullmatch(word) for word in arguments):
        remaining -= {"graphql", "POST", "--input", _EXPANSION_TRIGGER}
    return remaining


def _first_subcommand(arguments: Sequence[str]) -> tuple[int, str] | None:
    """``(index, word)`` of the first subcommand after ``gh``, past its global options."""
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if word in _PR_VALUE_OPTIONS:
            index += 2
        elif word.startswith("-"):
            index += 1
        else:
            return index, word
    return None


class _AliasConfigUnreadable(Exception):
    """``gh``'s alias config is missing, malformed or not a mapping of aliases."""


def _alias_map() -> dict[str, str]:
    """The ``aliases`` of ``gh``'s config file.

    The file is ``$GH_CONFIG_DIR/config.yml``, else ``~/.config/gh/config.yml``.

    Raises:
        _AliasConfigUnreadable: When the file cannot be read or does not hold aliases.
    """
    directory = os.environ.get(_CONFIG_DIR_NAME)
    try:
        path = (Path(directory) if directory else Path.home() / ".config" / "gh") / "config.yml"
        data = yaml.safe_load(path.read_text())
    except (OSError, RuntimeError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise _AliasConfigUnreadable(str(exc)) from exc
    if not isinstance(data, dict):
        raise _AliasConfigUnreadable("the config is not a mapping")
    aliases = data.get("aliases", {})
    if not isinstance(aliases, dict):
        raise _AliasConfigUnreadable("`aliases` is not a mapping")
    return {str(name): value for name, value in aliases.items() if isinstance(value, str)}


def _expand_without_config(arguments: Sequence[str]) -> list[str] | None:
    """Allow a non-built-in subcommand whose alias config cannot be read only if harmless.

    Returns:
        None: the subcommand is taken as an extension, with no expansion.

    Raises:
        GhDeleteNotCanonical: When the ``gh`` step's own words could delete a ref.
    """
    if any(_is_trigger_token(word) for word in arguments):
        raise _alias_refusal(_ALIAS_UNREAD_REASON)
    return None


def _expand_alias(command: str, arguments: Sequence[str]) -> list[str] | None:
    """The words after ``gh`` once an alias subcommand is expanded, or None when it is not one.

    A built-in subcommand is never an alias. A name that is not a built-in is looked up in
    ``gh``'s alias config; one that is not there is an extension. A shell alias (``!...``)
    is always refused, its body being a shell command that cannot be judged.

    Raises:
        GhDeleteNotCanonical: When a shell alias is invoked, or the config cannot be read
            and the ``gh`` step's own words could delete a ref.
    """
    found = _first_subcommand(arguments)
    if found is None or found[1] in _BUILTINS:
        return None
    index, name = found
    if _CONFIG_DIR_NAME in command:
        return _expand_without_config(arguments)
    try:
        aliases = _alias_map()
    except _AliasConfigUnreadable:
        return _expand_without_config(arguments)
    value = aliases.get(name)
    if value is None:
        return None
    if value.startswith("!"):
        raise _alias_refusal(_SHELL_ALIAS_REASON.format(name=name))
    try:
        tokens = linear_shlex.split(value)
    except ValueError as exc:
        raise _alias_refusal(f"the alias `{name}` cannot be read ({exc})") from exc
    rest = list(arguments[index + 1 :])
    used: set[int] = set()

    def substitute(match: re.Match[str]) -> str:
        position = int(match.group(1)) - 1
        used.add(position)
        return rest[position] if position < len(rest) else ""

    expanded = [_ALIAS_PLACEHOLDER.sub(substitute, token) for token in tokens]
    extra = [word for position, word in enumerate(rest) if position not in used]
    return [*arguments[:index], *expanded, *extra]


def _is_trigger_token(word: str) -> bool:
    """Whether a word of a command could belong to one that deletes a branch or ref."""
    lowered = word.lower()
    return lowered in _TRIGGER_WORDS or any(part in lowered for part in _TRIGGER_PARTS)


#: An ``xargs`` that hands what it reads to a program that only reads files, where the
#: output goes to the terminal or through programs that only print it. Nothing else counts.
_XARGS: Final[re.Pattern[str]] = re.compile(r"\bxargs\b", re.IGNORECASE)
_PLAIN_ARGUMENTS: Final[str] = r"(?:[ \t]+(?:[\w./{}=,:+%@-]+|'[^'\n]*'|\"[^\"$`\\\n]*\"))*"
#: ``sort`` and ``uniq`` write a file with ``-o`` or a second name, so they take options only.
_SORTS: Final[str] = r"(?:sort|uniq)(?:[ \t]+-[A-Za-np-z0-9,.]+(?:[ \t]+[0-9][0-9,.]*)?)*"
_NO_FILE: Final[str] = r"(?:[ \t]+2>(?:&1|[ \t]*/dev/null))?"
_ONLY_READING_XARGS: Final[re.Pattern[str]] = re.compile(
    r"xargs(?:[ \t]+(?:-0|-r|-t|-[nLP][ \t]*[0-9]+|-I[ \t]*\{\}|--null|--no-run-if-empty))*"
    r"[ \t]+(?:/usr)?(?:/bin/)?(?:ls|cat|wc|stat|file|du|head|tail|grep|md5sum|sha256sum)"
    r"(?=[\s;|&]|\Z)"
    rf"{_PLAIN_ARGUMENTS}{_NO_FILE}"
    rf"(?:[ \t]*\|[ \t]*(?:(?:head|tail|wc|cat|cut|grep){_PLAIN_ARGUMENTS}|{_SORTS}){_NO_FILE})*"
    r"[ \t]*(?=[;\n]|&&|\|\||\Z)"
)
#: More calls than this are not read, since each may be read to the end of the command.
_MOST_XARGS: Final[int] = 20
#: A word that runs a text or a file as commands.
_RUNS_TEXT: Final[re.Pattern[str]] = re.compile(
    r"\b(?:ba|z|da|k)?sh\b|\beval\b|\bsource\b|(?:^|[\s;&|({])\.[ \t]"
)


def _xargs_may_run_gh(command: str) -> bool:
    """Whether an ``xargs`` of ``command`` could give ``gh`` words the guard cannot see."""
    calls = _XARGS.findall(command)
    return bool(calls) and (
        len(calls) > _MOST_XARGS
        or _RUNS_TEXT.search(command) is not None
        or len(_ONLY_READING_XARGS.findall(command)) != len(calls)
    )


_COULD_CARRY_REF_DELETE: Final[re.Pattern[str]] = re.compile(
    r"delete|git/refs|git/[^\s'\"]*\$|updateRef|graphql|--input|rename|force"
    r"|\balias\b|\brepo\W+sync\b"
    r"|\bpr\b.*(?:\b(?:merge|close)\b|\$).*[\s,][\"']?-\w*d"
    r"|(?:-\w*X|--method)[\s=]*[\"']?\$"
    r"|\bgh\s+[\"']?\$"
    r"|/branches/.*\b(?:post|patch)\b|\b(?:post|patch)\b.*/branches/",
    re.IGNORECASE | re.DOTALL,
)


#: A bare ``refs/heads`` word (a loop value, a query string; the ``git/refs`` endpoint is judged
#: on its own in :data:`_COULD_CARRY_REF_DELETE`). It counts only with a writing option
#: (:data:`_WRITING_OPTION`): a ``gh api`` call with no method, field or input is a GET,
#: and a GET deletes nothing (#851).
_REF_PATH: Final[re.Pattern[str]] = re.compile(r"refs/heads", re.IGNORECASE)
_WRITING_OPTION: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w-])-[A-Za-z]*[XfF]|--(?:method|field|raw-field|input)", re.IGNORECASE
)
#: The ``-F`` or ``-f`` of a filter that stands behind an operator, which ``gh`` never gets.
_FILTER_OPTION: Final[re.Pattern[str]] = re.compile(
    r"(?<=[|;&\n])[ \t]*(?:[gmn]?awk|cut|[ef]?grep|sort)(?:[ \t]+-[A-Za-z0-9/,:.]+)*[ \t]+-[A-Za-z]*[fF]"
)
#: The start of a ``gh api`` call, and of any ``gh`` call.
_API_WORD: Final[re.Pattern[str]] = re.compile(r"\bapi\b", re.IGNORECASE)
_GH_CALL: Final[re.Pattern[str]] = re.compile(r"\bgh\b", re.IGNORECASE)
#: A substitution, whose output becomes words of the command it sits in.
_SUBSTITUTION_OPENER: Final[re.Pattern[str]] = re.compile(r"\$\(|`")
#: A word of a call that starts with an expansion, so its value cannot be known
#: (``$@`` and ``$*`` are the positional parameters, as unknown as ``$name``).
_EXPANSION_WORD: Final[re.Pattern[str]] = re.compile(r"\s[\"']?\$[\w{(@*]")
#: What precedes the ``$`` of a redirect target: an operator (``>|`` included), then blanks.
_REDIRECT_BEFORE: Final[re.Pattern[str]] = re.compile(r"(?:>\||[<>])\s*\Z")


def _call_end(text: str, start: int) -> int:
    """Where the call whose words start at ``start`` ends: a pipe, a list operator or a newline.

    The ``&`` of a redirect operator (``2>&1``, ``>&2``, ``<&0``, ``&>``, ``&>>``) and the
    ``|`` of ``>|`` belong to that operator and end nothing: a word after them is still an
    argument of the call. The scan is linear, so no text makes it slow.
    """
    for index in range(start, len(text)):
        char = text[index]
        if char in "\n;":
            return index
        previous = text[index - 1] if index else ""
        if char == "|" and previous != ">":
            return index
        if char == "&" and previous not in ("<", ">") and text[index + 1 : index + 2] != ">":
            return index
    return len(text)


def _calls(pattern: re.Pattern[str], text: str) -> list[tuple[int, str]]:
    """Each call ``pattern`` starts in ``text``: where its words begin, and those words."""
    return [
        (found.end(), text[found.end() : _call_end(text, found.end())])
        for found in pattern.finditer(text)
    ]


def _gh_takes_a_substitution(text: str) -> bool:
    """Whether a ``gh`` call of ``text`` holds a substitution, whose words cannot be read."""
    return any(_SUBSTITUTION_OPENER.search(words) for _, words in _calls(_GH_CALL, text))


def _api_takes_an_expansion_word(text: str) -> bool:
    """Whether a ``gh api`` call of ``text`` holds a word that starts with ``$``.

    A ``$`` that directly follows a redirect operator (``> $D/o.txt``) begins a file name,
    which supplies no argument to ``gh``, so it does not count. The text is read as typed,
    so any ``gh`` call inside such a target is still seen by the other patterns.
    """
    for start, segment in _calls(_API_WORD, text):
        for word in _EXPANSION_WORD.finditer(segment):
            operator = _REDIRECT_BEFORE.search(segment, 0, word.start())
            if operator is None:
                return True
            before = text[: start + operator.start()]
            if segment[operator.start()] == ">" and before.endswith(">"):
                before = before[:-1]  # `>>`
            if not (_PLAIN_TEXT.fullmatch(text) and _is_real_redirect(before)):
                return True
    return False


#: Text that ends where a redirect operator is a word of its own: nothing, a blank, an ``&``,
#: or an fd number that is itself a whole word.
_OPERATOR_WORD_START: Final[re.Pattern[str]] = re.compile(r"(?:\A|[ \t&])[0-9]*\Z")
#: The only text in which a ``$`` word after ``>`` is read as a file name: plain ASCII with no
#: newline or other control character, ``<``, quote, backslash, parenthesis or brace. Bash
#: splits words on a space and a tab only, and a shell may reparse text it is fed (a heredoc).
_PLAIN_TEXT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9 \t_./=$&;|>:,@%+-]*")


def _is_real_redirect(before: str) -> bool:
    """Whether the operator that follows ``before`` is a word of its own (blanks: space, tab)."""
    return _OPERATOR_WORD_START.search(before) is not None


#: Programs that only print their arguments, so a quoted body handed to one is text (#851).
_PRINTERS: Final[frozenset[str]] = frozenset({"printf", "echo"})
#: Words that end a statement; a pipe sends the printed text on to a program that may run it.
_STATEMENT_ENDS: Final[frozenset[str]] = frozenset({";", "&&", "||", "&"})
#: A character the shell reads as an operator when it stands outside quotes in a word.
_OPERATOR_CHARS: Final[frozenset[str]] = frozenset(";&|<>()")
#: A redirect operator standing as a word of its own, its fd numbers stripped (``2>&1`` is ``>&``).
_REDIRECT_WORDS: Final[frozenset[str]] = frozenset({">", ">>", "<", ">|", "&>", "&>>", ">&", "<&"})
#: What a printed argument is replaced by: one neutral word.
_PRINTED_WORD: Final[str] = "x"


def _without_printed_arguments(command: str) -> str:
    """``command`` with each argument of a ``printf`` or ``echo`` statement made one neutral word.

    Such a statement prints its arguments and runs none of them, so a body that names a
    wrapper or a delete in it (#851) is text. The text is returned unchanged whenever the
    words cannot be read for certain: a heredoc (whose body the shell quotes differently),
    a comment, or an operator joined to a word. A statement whose words a substitution cuts
    short keeps its arguments, as does one whose output is piped on, unless every program
    down that pipeline only reads it as text (a data-only program or a text receiver such as
    ``teamchat``, the #757 class); ``printf ... | bash`` runs what it prints.
    """
    if "<<" in command:
        return command
    spans = shell_word_spans(command)
    complete = not command[spans[-1][1] :].strip() if spans else not command.strip()
    replaced: list[tuple[int, int]] = []
    pending: list[tuple[int, int]] | None = None
    piped: list[tuple[int, int]] | None = None
    receiver: list[str] = []
    starts_statement = True
    previous_end = 0

    def receiver_reads_text() -> bool:
        values = _unquoted_words(receiver)
        return values is not None and _reads_as_text(values)

    for start, end in spans:
        word = command[start:end]
        if "\n" in command[previous_end:start]:
            if pending is not None:
                replaced += pending
            if piped is not None and receiver_reads_text():
                replaced += piped
            pending, piped, receiver, starts_statement = None, None, [], True
        previous_end = end
        if word.startswith("#"):
            return command
        if word in _STATEMENT_ENDS or word in _PIPE_OPERATORS:
            if pending is not None and word in _STATEMENT_ENDS:
                replaced += pending
            if piped is not None and not receiver_reads_text():
                piped = None
            if word in _PIPE_OPERATORS:
                piped = (
                    None
                    if piped is None and pending is None
                    else [*(piped or []), *(pending or [])]
                )
            elif piped is not None:
                replaced += piped
                piped = None
            pending, receiver, starts_statement = None, [], True
            continue
        outside = unquoted_characters(word)
        if outside is None:
            return command
        if _OPERATOR_CHARS.intersection(outside):
            if word.strip("0123456789") in _REDIRECT_WORDS:
                continue
            return command
        if piped is not None:
            receiver.append(word)
        if starts_statement:
            pending = [] if word in _PRINTERS else None
            starts_statement = False
        elif pending is not None:
            pending.append((start, end))
    if pending is not None and complete:
        replaced += pending
    if piped is not None and complete and receiver_reads_text():
        replaced += piped
    for start, end in reversed(replaced):
        command = f"{command[:start]}{_PRINTED_WORD}{command[end:]}"
    return command


def _unquoted_words(raw: Sequence[str]) -> list[str] | None:
    """The values of raw shell words, quotes removed, or None when one cannot be read."""
    values: list[str] = []
    for word in raw:
        try:
            values.extend(linear_shlex.split(word))
        except ValueError as exc:
            log_and_continue(logger, exc, reason=f"gh_delete_routes: `{word}` is unreadable")
            return None
    return values


def _reads_as_text(statement: Sequence[str]) -> bool:
    """Whether a pipe's receiver only reads what it is sent: data-only, or a text receiver."""
    statement = _without_leading_keywords(statement)
    if _is_text_receiver(statement):
        return True
    return _is_data_only(statement) and not any(
        posixpath.basename(word) == _GH for word in statement[1:]
    )


_PLAIN_WORD: Final[str] = r"[A-Za-z0-9_./:,@%+=][A-Za-z0-9_./:,@%+=-]*"
#: A substitution that runs plain words. What it runs is judged as a command of its own.
_PLAIN_SUBSTITUTION: Final[str] = (
    r"\$\((?:[A-Za-z0-9_./:,@%+=^~{}$ \t-]|\"[A-Za-z0-9_./:,@%+=^~{}$-]*\")+\)"
)
#: One double-quoted word whose expansions are plain names or substitutions, so it stays one
#: word. It does not open with a ``-``: a word that is an option only through its expansion
#: leaves no endpoint.
_QUOTED_WORD: Final[str] = (
    r'"(?!-)(?:[A-Za-z0-9_./:,@%+=?&-]|\$[A-Za-z0-9_]+(?![A-Za-z0-9_])|\$\{[A-Za-z0-9_]+\}'
    rf'|{_PLAIN_SUBSTITUTION})+"'
)
_LITERAL_VALUE: Final[str] = rf"(?:{_PLAIN_WORD}|'[^']*'|\"[^\"$`\\]*\"|{_QUOTED_WORD})"
#: The file a redirect names, which supplies no word to the call: quoted or bare, with plain
#: variables in it. Each text matches in one way only, since the redirects repeat.
_TARGET_VARIABLE: Final[str] = r"\$[A-Za-z0-9_]+(?![A-Za-z0-9_])|\$\{[A-Za-z0-9_]+\}"
_TARGET_FILE: Final[str] = (
    rf"(?:(?:[A-Za-z0-9_./:,@%+=]|{_TARGET_VARIABLE})"
    rf"(?:[A-Za-z0-9_./:,@%+=-]|{_TARGET_VARIABLE})*|'[^'\n]*'"
    rf'|"(?:[A-Za-z0-9_./:,@%+=?& -]|{_TARGET_VARIABLE}|{_PLAIN_SUBSTITUTION})+")'
)
#: A redirect of the output, of the errors or of both to such a file.
_TO_A_FILE: Final[str] = rf"(?:&>>?|(?:(?<=[ \t])[0-9])?>(?:>|\|)?)[ \t]*{_TARGET_FILE}"
#: The ``gh api`` options that leave the call a GET.
_GET_OPTION: Final[str] = (
    r"(?:--allow-escape-sequences|--paginate|--slurp|--include|-i|--silent|--verbose"
    rf"|(?:--jq|-q|--template|-t)(?:[ \t]+|=){_LITERAL_VALUE}"
    r"|(?:-X[ \t]*|--method(?:[ \t]+|=))GET"
    r"|(?:-H|--header)[ \t]+(?:'Accept:[^']*'|\"Accept:[^\"$`\\]*\"))"
)
#: A ``gh api`` call that is a GET for certain: harmless options around exactly one endpoint,
#: then nothing but redirects to files (:data:`_TO_A_FILE`) up to the end of the command.
_CERTAIN_GET: Final[re.Pattern[str]] = re.compile(
    r"(?P<lead>(?:\A|[\n;|(]|&&|\b(?:do|then|else|if|elif|while|until)[ \t])[ \t]*(?:timeout[ \t]+[0-9]+[smh]?[ \t]+)?)"
    rf"gh[ \t]+api(?:[ \t]+{_GET_OPTION})*[ \t]+(?:{_PLAIN_WORD}|{_QUOTED_WORD})"
    rf"(?:[ \t]+{_GET_OPTION})*"
    rf"(?:[ \t]*(?:2>&1|{_TO_A_FILE}))*[ \t]*(?=\Z|[\n;|)]|&&)"
)
#: The commit of one plain name, asked of git in an address that begins with plain text. Git
#: prints one word for it, or the name itself, so the address stays one word without quotes.
_COMMIT_IN_AN_ADDRESS: Final[re.Pattern[str]] = re.compile(
    rf"(?<=[ \t]){_PLAIN_WORD}"
    # Two dots make a range of the name, for which git prints more than one word.
    r"\$\(git rev-parse (?![^\s)]*\.\.)[A-Za-z0-9_][A-Za-z0-9_./-]*\)"
    r"[A-Za-z0-9_./-]*(?![^\s;|&)])"
)
#: What gives ``git`` another meaning, or may cut its answer into words.
_CHANGES_GIT: Final[re.Pattern[str]] = re.compile(
    r"\bgit\s*\(\s*\)|\bfunction\b|\balias\b|\bhash\b|\bPATH\b|\benable\b|\bIFS\b"
)
#: Text before a call that could leave it inside a quote, an escape or a comment.
_QUOTING: Final[re.Pattern[str]] = re.compile(r"['\"\\#]")

#: Text whose nesting is not read level by level: a comment follows quoting rules of its own,
#: and an arm of a ``case`` holds a ``)`` that closes nothing.
_UNREAD_LEVELS: Final[re.Pattern[str]] = re.compile(r"(?:\A|[\s;&|(])#|\bcase\b")
_BACKTICK: Final[str] = "`"
#: The width of the ``$(``, ``<(`` or ``>(`` in front of a substitution's text.
_OPENER_WIDTH: Final[int] = 2
#: The options of a shell of which the last takes the program (``-c``, ``-ec``).
_PROGRAM_OPTION: Final[re.Pattern[str]] = re.compile(r"-[a-z]*c")
#: One word that is a single-quoted text and nothing else.
_SINGLE_QUOTED_WORD: Final[re.Pattern[str]] = re.compile(r"'[^']*'")


def _shell_words(command: str) -> list[tuple[int, int]]:
    """The words of ``command``, those inside and after a substitution included.

    A substitution is a command of its own, whose quotes are read afresh, and one part of a word
    for the text around it. So each level is read by itself, with the substitutions in it
    masked. Where the levels cannot be placed, only the words before the first one are given.
    """
    # The text in backticks loses a backslash before it is read, which may move its quotes.
    if _UNREAD_LEVELS.search(command) or (_BACKTICK in command and "\\" in command):
        return shell_word_spans(command)
    try:
        spans = sorted(substitution_inner_spans(command))
    except UnplaceableSubstitutionError as exc:
        log_and_continue(logger, exc, reason="gh_delete_routes: a substitution never closes")
        return shell_word_spans(command)
    words: list[tuple[int, int]] = []
    levels = [(0, len(command)), *spans]
    for index, (start, end) in enumerate(levels):
        parts: list[str] = []
        position = start
        for follower in range(index + 1, len(levels)):
            inner_start, inner_end = levels[follower]
            if inner_start > end:
                break
            if inner_start < position:
                continue  # part of a substitution that is masked already
            opener = inner_start - (1 if command[inner_start - 1] == _BACKTICK else _OPENER_WIDTH)
            parts += [command[position:opener], "x" * (inner_end + 1 - opener)]
            position = inner_end + 1
        parts.append(command[position:end])
        words += [(start + first, start + last) for first, last in shell_word_spans("".join(parts))]
    return words


def _with_quoted_programs_read(command: str) -> str:
    """``command`` with the certain GETs left out of each ``sh -c '...'`` program in it.

    A single-quoted program reaches its shell as it is typed, so it is a command of its own.
    """
    words = _shell_words(command)
    programs = [
        program
        for shell, option, program in zip(words, words[1:], words[2:], strict=False)
        if _SINGLE_QUOTED_WORD.fullmatch(command, *program)
        and _PROGRAM_OPTION.fullmatch(command, *option)
        and posixpath.basename(command[slice(*shell)]) in _SHELLS
    ]
    for start, end in sorted(programs, reverse=True):
        program = _without_certain_gets(command[start + 1 : end - 1])
        command = f"{command[: start + 1]}{program}{command[end - 1 :]}"
    return command


def _with_commits_as_words(command: str) -> str:
    """``command`` with each word that holds the commit of a plain name in double quotes."""
    if _CHANGES_GIT.search(command) is not None or _RUNS_TEXT.search(command) is not None:
        return command
    found = list(_COMMIT_IN_AN_ADDRESS.finditer(command))
    if not found:
        return command
    # Inside a longer quoted text the added quotes would end that text.
    word_starts = {start for start, _end in _shell_words(command)}
    pieces: list[str] = []
    position = 0
    for word in found:
        if word.start() in word_starts:
            pieces += [command[position : word.start()], f'"{word.group()}"']
            position = word.end()
    return "".join([*pieces, command[position:]])


def _without_certain_gets(command: str) -> str:
    """``command`` with each ``gh api`` call that is a GET for certain made one neutral word.

    A call counts only where the shell reads it as it stands: outside every quote, and in
    no heredoc, whose body another shell may read by other rules. What a substitution in it
    runs stays in the text, as a command after it.
    """
    if "<<" in command:
        return command
    command = _with_commits_as_words(_with_quoted_programs_read(command))
    word_starts = {start for start, _end in _shell_words(command)}
    kept = ""
    position = 0
    for found in _CERTAIN_GET.finditer(command):
        before = kept + command[position : found.end("lead")]
        if _QUOTING.search(before) and found.end("lead") not in word_starts:
            continue
        kept = before + _PRINTED_WORD
        for inner in re.finditer(_PLAIN_SUBSTITUTION, found.group()):
            kept += f"; {inner.group()[2:-1]}"
        position = found.end()
    return kept + command[position:]


#: A variable given one plain word by a statement of its own.
_PLAIN_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(
    r"(?P<lead>\A|[;\n]|&&)[ \t]*(?P<name>[A-Za-z_][A-Za-z0-9_]*)="
    rf"(?P<quote>[\"']?)(?P<value>{_PLAIN_WORD})(?P=quote)(?=[ \t]*(?:[;\n]|&&))"
)
#: Text in front of an assignment that may keep it from running, or from lasting.
_MAY_NOT_RUN: Final[re.Pattern[str]] = re.compile(
    r"[(){}'\"\\#]|\|\||\b(?:if|then|else|elif|case|do|while|until|return|exit|set)\b"
)
#: The names bash gives a value itself, or that change how it reads a text.
_SET_BY_BASH: Final[re.Pattern[str]] = re.compile(
    r"_|BASH\w*|COMP_?\w*|COPROC\w*|EPOCH\w*|HIST\w*|MAPFILE|OPT[A-Z]+|PIPESTATUS|REPLY"
    r"|(?:OLD)?PWD|S?RANDOM|SECONDS|LINENO|FUNCNAME|FUNCNEST|DIRSTACK|GROUPS|E?UID|PPID"
    r"|SHELLOPTS|SHLVL|HOST\w*|MACHTYPE|OSTYPE|COLUMNS|LINES|READLINE_\w*|LC_\w*|LANG|PS\d"
)
#: What starts a statement that runs although an earlier one failed.
_RUNS_ANYWAY: Final[re.Pattern[str]] = re.compile(r"[;\n]|\|\||(?<![&<>])&(?![&>0-9])")
#: ``printf -v NAME``, read with its quotes removed.
_SETS_BY_PRINTING: Final[re.Pattern[str]] = re.compile(r"\bprintf[ \t]+-v")
_QUOTES_REMOVED: Final[dict[int, None]] = dict.fromkeys(map(ord, "'\"\\"))
#: Setting it changes where a value is cut into words.
_FIELD_SEPARATOR: Final[str] = "IFS"
#: A quoted text, or an escaped character outside of one.
_QUOTED_TEXT: Final[re.Pattern[str]] = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"|\\.", re.DOTALL)
#: More variables than this are not read.
_MOST_VARIABLES: Final[int] = 20


def _with_plain_variables(command: str) -> str:
    """``command`` with each variable that surely holds one plain word written as that word.

    It holds the word where a statement of its own sets it once, in front of every use, and
    the name stands nowhere else (``read T``, ``unset T``). The value moves to where it is
    used, so a method or an address in it is judged there.
    """
    if "<<" in command or _FIELD_SEPARATOR in command or _RUNS_TEXT.search(command):
        return command
    for _ in range(_MOST_VARIABLES):
        changed = next(
            (
                text
                for found in itertools.islice(_PLAIN_ASSIGNMENT.finditer(command), _MOST_VARIABLES)
                if (text := _with_the_value_put_in(command, found)) is not None
            ),
            None,
        )
        if changed is None:
            break
        command = changed
    return command


def _with_the_value_put_in(command: str, found: re.Match[str]) -> str | None:
    """``command`` with one variable's value in its places, or None when it may hold another."""
    before, after = command[: found.start("name")], command[found.end() :]
    if _MAY_NOT_RUN.search(before):
        return None
    if _SET_BY_BASH.fullmatch(found["name"]):
        return None
    if found["lead"] == "&&" and _RUNS_ANYWAY.search(after):
        return None
    name = re.escape(found["name"])
    word = re.compile(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])")
    use = re.compile(rf"\$(?:{name}(?![A-Za-z0-9_])|\{{{name}\}})")
    if word.search(before) or len(word.findall(after)) != len(use.findall(after)):
        return None
    if _is_used_in_single_quotes(after, use):
        return None
    return before + _PRINTED_WORD + use.sub(lambda _use: found["value"], after)


def _is_used_in_single_quotes(text: str, use: re.Pattern[str]) -> bool:
    """Whether a ``use`` of a variable may stand in single quotes, where this shell leaves it."""

    def shown(quoted: re.Match[str]) -> str:
        return "'" if "'" in quoted[0] and use.search(quoted[0]) else ""

    return "'" in _QUOTED_TEXT.sub(shown, text)


def _could_carry_a_ref_delete(command: str) -> bool:
    """Whether the text of an unreadable ``command`` could carry a remote ref delete."""
    printed = _without_printed_arguments(command)
    # The variable a ``printf -v`` sets is one of the arguments left out of that text.
    sets_by_printing = _SETS_BY_PRINTING.search(command.translate(_QUOTES_REMOVED)) is not None
    command = printed if sets_by_printing else _with_plain_variables(printed)
    command = _without_certain_gets(command)
    return bool(
        _COULD_CARRY_REF_DELETE.search(command)
        or _xargs_may_run_gh(command)
        or _gh_takes_a_substitution(command)
        or _api_takes_an_expansion_word(command)
        or (
            _REF_PATH.search(command)
            # A backslash can hide an option letter (`-\\X`), so the option is unreadable then.
            and (_WRITING_OPTION.search(_FILTER_OPTION.sub("", command)) or "\\" in command)
        )
    )


def names_a_gh_delete(command: str, cwd: Path | None = None) -> bool:
    """Whether ``command`` deletes a remote branch through ``gh``.

    A command that is taken for one is none when each of its statements, read by itself, only
    reads (:func:`only_reads_through_gh`): a word of one program is no option of another.
    """
    return _could_be_a_gh_delete(command, cwd) and not only_reads_through_gh(command)


def _could_be_a_gh_delete(command: str, cwd: Path | None) -> bool:
    """Whether ``command``, read as a whole, deletes a branch or cannot be told from a delete.

    A command that cannot be read counts as a delete only when its text could carry a
    ref delete: an HTTP ``DELETE`` method, a git refs path, ``--delete-branch`` or a
    ``gh pr merge|close`` delete flag, or arguments the guard cannot see (``xargs``, a
    substitution after ``gh``, a variable endpoint or method). Unreadable text with none
    of those is not one. A command whose words the reader recognised as a delete (a
    non-canonical ``pr``/``api`` form, a tag delete, a sync, a configured alias) is one
    whatever its raw text looks like.
    """
    try:
        return bool(gh_delete_routes(command, cwd))
    except GhDeleteRecognised:
        return True
    except GhDeleteUnreadable:
        return _could_carry_a_ref_delete(command)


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


def _parse_hosted(url: str) -> _Hosted | None:
    """What ``url`` names (host, owner, name), or None when it is not a hosted repository URL."""
    url_found = _REMOTE_URL.fullmatch(url)
    if url_found is None:
        return None
    url_user, url_host, scp_user, scp_host, owner, repo_name = url_found.groups()
    ssh_style = scp_host is not None or "ssh" in url.lower().partition("://")[0]
    return _Hosted(
        owner,
        repo_name,
        _claimed_host(url_host or scp_host or ""),
        ssh_style,
        url_user or scp_user,
    )


def _same_repository(left: _Hosted, right: _Hosted) -> bool:
    """Whether two URLs name the same host, owner and repository (case-insensitively)."""
    return (left.host.lower(), left.owner.lower(), left.name.lower()) == (
        right.host.lower(),
        right.owner.lower(),
        right.name.lower(),
    )


def _resolves_to(directory: Path, remote: str, configured: _Hosted) -> bool:
    """Whether git's resolved fetch and push URLs of ``remote`` all name ``configured``.

    ``git remote get-url`` applies ``url.<base>.insteadOf`` and ``pushInsteadOf``, so it
    gives the URL git transports to, while ``gh`` resolves a repository without any
    rewrite. A rewrite that changes the repository, or an answer git cannot give, means
    the proofs made through the remote name could concern another repository than the one
    ``gh`` acts on.
    """
    for flags in (("--all",), ("--push", "--all")):
        answer = run_git(directory, "remote", "get-url", *flags, remote)
        resolved = answer.stdout.split()
        if answer.returncode != 0 or not resolved:
            return False
        for url in resolved:
            hosted = _parse_hosted(url)
            if hosted is None or not _same_repository(hosted, configured):
                return False
    return True


def _configured_remotes(directory: Path) -> tuple[dict[str, _Hosted], set[str]]:
    """``(remote to what its one configured URL names, remotes whose URL is ambiguous)``.

    git transports to the FIRST of several ``remote.<r>.url`` values and to a
    ``pushurl`` when one is set, so a remote with more than one URL, or a push URL that
    differs from its URL, does not name one repository and cannot be used for a proof.
    """
    listing = run_git(directory, "config", "--get-regexp", r"^remote\..*\.(url|pushurl)$")
    urls: dict[str, list[str]] = {}
    push_urls: dict[str, set[str]] = {}
    for line in listing.stdout.splitlines():
        key, _, value = line.partition(" ")
        key_found = _REMOTE_URL_KEY.fullmatch(key)
        push_found = _REMOTE_PUSH_URL_KEY.fullmatch(key)
        if key_found is not None:
            urls.setdefault(key_found.group(1), []).append(value.strip())
        elif push_found is not None:
            push_urls.setdefault(push_found.group(1), set()).add(value.strip())
    remotes: dict[str, _Hosted] = {}
    ambiguous: set[str] = set()
    for name, values in urls.items():
        if len(values) != 1 or push_urls.get(name, {values[0]}) != {values[0]}:
            ambiguous.add(name)
            continue
        hosted = _parse_hosted(values[0])
        if hosted is None:
            continue
        if not _resolves_to(directory, name, hosted):
            ambiguous.add(name)
            continue
        remotes[name] = hosted
    for name in push_urls:
        if name not in urls:
            ambiguous.add(name)
    return remotes, ambiguous


def judge_host(
    target: RemoteTarget, *, ssh_config_file: Path | None = None
) -> ProvenHost | RefusedHost:
    """The host ``target``'s URL really reaches, or a refusal naming why it cannot be proven.

    An ssh remote is resolved with ``ssh -G`` and nothing else (fail closed: see
    :func:`resolve_ssh_host_for_proof`). ``ssh_config_file`` is a test seam for ``ssh -F``.
    """
    host = target.host
    if not host:
        return RefusedHost("the remote URL names no host")
    if target.ssh_style:
        return resolve_ssh_host_for_proof(
            host,
            directory=target.directory,
            ssh_config_file=ssh_config_file,
            user=target.ssh_user,
        )
    return ProvenHost(host.lower())


def judged_host(target: RemoteTarget, *, ssh_config_file: Path | None = None) -> str:
    """The host ``target``'s URL really reaches, lowercased; ``""`` when that cannot be proven."""
    proof = judge_host(target, ssh_config_file=ssh_config_file)
    return proof.host if isinstance(proof, ProvenHost) else ""


def check_canonical_origin(
    route: GhDeleteRoute, target: RemoteTarget, *, ssh_config_file: Path | None = None
) -> None:
    """Refuse a canonical route whose host or repository is not the judged remote's.

    The canonical forms name the host and the repository explicitly (``gh`` would
    otherwise read the host from ``GH_HOST`` in an environment this guard cannot see):
    the route's host must be ``target``'s host (an ssh alias resolved) and its
    repository ``target``'s ``owner/name``.

    Raises:
        GhDeleteNotCanonical: When the repository or the host differs.
    """
    template = _PR_CANONICAL if route.kind != API else _API_CANONICAL
    template = template.replace("{verb}", route.kind.removeprefix("pr-"))
    judged = f"{target.owner}/{target.name}"
    if route.repository is None or route.repository.lower() != judged.lower():
        raise GhDeleteNotCanonical(
            f"the command names `{route.repository}`, not `{judged}` (remote `{target.remote}`)",
            template,
        )
    proof = judge_host(target, ssh_config_file=ssh_config_file)
    if isinstance(proof, RefusedHost):
        raise GhDeleteNotCanonical(
            f"the command names host `{route.host}`, but remote `{target.remote}` is on host "
            f"`unknown` ({proof.reason})",
            template,
        )
    if route.host != proof.host:
        raise GhDeleteNotCanonical(
            f"the command names host `{route.host}`, but remote `{target.remote}` is on host "
            f"`{proof.host}`",
            template,
        )


def remote_for_repository(
    directory: Path, repository: str | None, default_remote: str
) -> RemoteTarget:
    """The configured remote that is ``repository`` (None: ``default_remote``).

    Raises:
        GhDeleteUnreadable: When no remote's URL names it, or ``default_remote`` is not a
            hosted remote whose owner can be read.
    """
    remotes, ambiguous = _configured_remotes(directory)
    if repository is None:
        if default_remote in ambiguous:
            raise GhDeleteUnreadable(_AMBIGUOUS_REMOTE.format(remote=default_remote))
        named = remotes.get(default_remote)
        if named is None:
            raise GhDeleteUnreadable(
                f"remote `{default_remote}` is not configured with a hosted repository URL"
            )
        return RemoteTarget(
            default_remote,
            named.owner,
            named.name,
            named.host,
            named.ssh_style,
            directory,
            named.user,
        )
    wanted = repository.lower()
    ordered = sorted(remotes, key=lambda name: name != default_remote)
    for name in ordered:
        hosted = remotes[name]
        if f"{hosted.owner}/{hosted.name}".lower() == wanted:
            return RemoteTarget(
                name,
                hosted.owner,
                hosted.name,
                hosted.host,
                hosted.ssh_style,
                directory,
                hosted.user,
            )
    note = (
        f" ({_AMBIGUOUS_REMOTE.format(remote=', '.join(sorted(ambiguous)))})" if ambiguous else ""
    )
    raise GhDeleteUnreadable(f"no configured remote is the repository `{repository}`{note}")
