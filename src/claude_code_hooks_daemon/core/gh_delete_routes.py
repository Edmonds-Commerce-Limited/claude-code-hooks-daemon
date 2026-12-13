"""The GitHub routes that delete a remote branch, read out of a command line.

``git push --delete`` is not the only way to remove a branch from the remote:
``gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<name>`` does the same, and
``gh pr close|merge <n> --delete-branch`` deletes the pull request's head. This
module only READS those commands (and resolves the remote and the pull request
head they act on); the merged proof they are held to is the one
``git push --delete`` meets, applied by the destructive-git handler.

A ``gh`` command that could delete a branch or ref is exempt only in its canonical
form (see :func:`_non_canonical_reason`): one exact shape this module fully
understands, naming the repository explicitly, with no environment assignment,
wrapper, directory change, ``source``/``eval`` or subshell anywhere in the command.
Any other command that could delete a ref is refused, naming what made it
non-canonical and printing the canonical command.

Anything that cannot be read is reported as :class:`GhDeleteUnreadable`, which a
caller treats as a refusal (fail closed).
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.git_commit_parsing import (
    SimpleCommand,
    is_assignment_word,
    simple_commands,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, GhRunner
from claude_code_hooks_daemon.utils.github_ssh_alias import resolve_ssh_config_host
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

_REPO_NAME: Final[str] = "--repo"
_DELETE_BRANCH_NAME: Final[str] = "--delete-branch"
_DELETE_BRANCH_LETTER: Final[str] = "d"

_REPOSITORY_FLAG: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
#: A remote URL that names a hosted repository: `https://host/owner/name` or `git@host:owner/name`.
#: Groups: the URL form's host, the scp form's host, the owner and the name.
_REMOTE_URL: Final[re.Pattern[str]] = re.compile(
    r"(?:[a-z+]+://(?:[^@/]+@)?([^/]+)/|[^@/\s]+@([^:/\s]+):)([^/\s]+)/([^/\s]+?)(?:\.git)?/?",
    re.IGNORECASE,
)
_GITHUB_API_HOST: Final[str] = "api.github.com"
_GITHUB_HOST: Final[str] = "github.com"
_PR_FIELDS: Final[str] = "headRefName,headRepositoryOwner,baseRefName,headRefOid,state"
#: The state of a pull request that is still waiting for its merge.
PR_STATE_OPEN: Final[str] = "OPEN"
_REMOTE_URL_KEY: Final[re.Pattern[str]] = re.compile(r"remote\.(.+)\.url")


class GhDeleteUnreadable(Exception):
    """A command that deletes a remote branch through ``gh`` cannot be read exactly."""


_REPOSITORY_PLACEHOLDER: Final[str] = "<owner>/<name>"
_PR_CANONICAL: Final[str] = "gh pr {verb} <number|branch> --delete-branch -R {repository}"
_API_CANONICAL: Final[str] = "gh api -X DELETE repos/{repository}/git/refs/heads/<branch>"


class GhDeleteNotCanonical(GhDeleteUnreadable):
    """A ``gh`` command that could delete a branch is not in its canonical form.

    Attributes:
        reason: What made the command non-canonical.
        template: The canonical command, with ``{repository}`` where the judged
            remote's ``owner/name`` goes.
    """

    def __init__(self, reason: str, template: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.template = template

    def message(self, repository: str | None = None) -> str:
        """The refusal text, printing the canonical command for ``repository`` when known."""
        canonical = self.template.format(repository=repository or _REPOSITORY_PLACEHOLDER)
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
    #: The repository name its URL names.
    name: str = ""
    #: The host its URL names, lowercased and as written (an ssh alias is not resolved).
    host: str = ""
    #: Whether the URL is ssh-style, so its host may be an alias from the ssh config.
    ssh_style: bool = False


class _Hosted(NamedTuple):
    """What a configured remote's URL names."""

    owner: str
    name: str
    host: str
    ssh_style: bool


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
_GQL_REF_MUTATION: Final[re.Pattern[str]] = re.compile(
    r"(?:create|update|delete)\w*ref", re.IGNORECASE
)
_MOVE_REASON: Final[str] = (
    "a `gh api` PATCH of a git ref, or a POST carrying `force`, moves a branch, and the "
    "guarded route for that is `git push`"
)
#: Words that, anywhere as a word of a step, change where or how the command runs.
_CONTEXT_COMMANDS: Final[frozenset[str]] = frozenset(
    {
        "cd",
        "pushd",
        "popd",
        "source",
        ".",
        "eval",
        "export",
        "declare",
        "typeset",
        "readonly",
        "local",
        "{",
        "}",
    }
)
#: Words of the command line itself that open a subshell, a group or a substitution.
_GROUPING_WORDS: Final[frozenset[str]] = frozenset({"(", ")", "{", "}", "eval"})
_GROUPING_REASON: Final[str] = "the command holds a subshell, group, substitution or `eval`"
#: Words after which a command starts, and the operators that end one.
_COMMAND_STARTS: Final[frozenset[str]] = frozenset(
    {";", "&&", "||", "|", "|&", "&", "(", "{", "$", "!", "then", "do", "else", "elif"}
)
_LIST_OPERATORS: Final[frozenset[str]] = frozenset({";", "&&", "||", "|", "|&", "&"})
_PR_KIND: Final[str] = "pr"
_API_KIND: Final[str] = "api"


def _is_delete_branch_word(word: str) -> bool:
    """Whether ``word`` is, or may be a cluster of short flags holding, ``--delete-branch``."""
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
    if API in arguments:
        if _api_ref_action(arguments) is not None:
            return _API_KIND
        # A GraphQL document right after `api` is read by its own check; any other
        # place for it is judged by the words alone.
        if arguments[0] != API and any(_GQL_REF_MUTATION.search(word) for word in arguments):
            return _API_KIND
    return None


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


def _command_words(command: str) -> list[str] | None:
    """The shell words of ``command`` with its operators apart, or None when it cannot be split."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return None


def _grouped_gh_reason(command: str) -> tuple[str, str, str] | None:
    """``(reason, kind, verb)`` for a ref-deleting ``gh`` inside a group, subshell or substitution.

    Such a ``gh`` is split across the steps of the command, so it is read from the shell
    words instead: a ``gh`` word that starts a command and whose words up to the next
    list operator could delete a ref.
    """
    words = _command_words(command)
    if words is None or not any(word in _GROUPING_WORDS or "`" in word for word in words):
        return None
    for index, word in enumerate(words):
        if posixpath.basename(word) != _GH:
            continue
        if index and words[index - 1] not in _COMMAND_STARTS and words[index - 1] not in _WRAPPERS:
            continue
        end = next((i for i in range(index + 1, len(words)) if words[i] in _LIST_OPERATORS), None)
        arguments = words[index + 1 : end]
        kind = _could_delete_a_ref(arguments)
        if kind is not None:
            verb = next((w for w in arguments if w in _PR_VERBS), "merge")
            return _GROUPING_REASON, kind, verb
    return None


def _command_context_reason(command: str, steps: Sequence[SimpleCommand]) -> str | None:
    """Why the command around a ``gh`` call is not plain enough, or None.

    A directory change, an environment assignment, ``source``, ``eval`` or a subshell
    anywhere in the command can change which repository ``gh`` acts on.
    """
    words = _command_words(command)
    if words is None:
        return "the command line could not be split into words"
    if any(word in _GROUPING_WORDS or "`" in word for word in words):
        return _GROUPING_REASON
    for step in steps:
        head = step.words[0] if step.words else ""
        if is_assignment_word(head):
            return f"the command assigns an environment variable (`{head.split('=', 1)[0]}`)"
        if posixpath.basename(head) in _CONTEXT_COMMANDS:
            return f"the command runs `{head}`, which can change where or how `gh` runs"
    return None


def _step_reason(step: SimpleCommand, before: Sequence[str]) -> str | None:
    """Why the way one ``gh`` step runs is not plain enough, or None."""
    if before:
        return f"`{before[0]}` runs before `gh`"
    if step.words[0] != _GH:
        return f"`gh` is run as `{step.words[0]}`"
    if not step.moves_certain or step.directory:
        return "a directory change comes before `gh`"
    if any(word == "-C" or word.startswith("--chdir") for word in step.words):
        return "a directory option is given"
    return None


def _non_canonical(reason: str, kind: str, verb: str) -> GhDeleteNotCanonical:
    """The refusal for a ref-deleting ``gh`` command that is not in its canonical form."""
    template = _PR_CANONICAL.replace("{verb}", verb) if kind == _PR_KIND else _API_CANONICAL
    return GhDeleteNotCanonical(reason, template)


def _canonical_pr(step: SimpleCommand, arguments: Sequence[str]) -> GhDeleteRoute:
    """The route of ``gh pr close|merge <number|branch> --delete-branch -R <owner>/<name>``.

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
    if repository is None or not _REPOSITORY_FLAG.fullmatch(repository):
        raise refuse("the repository is not named with `-R <owner>/<name>`")
    return GhDeleteRoute(_PR_VERBS[verb], step, repository, selector=selectors[0])


def _canonical_api(step: SimpleCommand, arguments: Sequence[str]) -> GhDeleteRoute:
    """The route of ``gh api -X DELETE repos/<owner>/<name>/git/refs/heads/<branch>``.

    Raises:
        GhDeleteNotCanonical: When the words are anything else.
    """

    def refuse(reason: str) -> GhDeleteNotCanonical:
        return _non_canonical(reason, _API_KIND, "")

    if len(arguments) != 4 or arguments[:3] != [API, "-X", _DELETE_METHOD]:
        raise refuse("the words are not exactly `api -X DELETE <endpoint>`")
    found = _CANONICAL_ENDPOINT.fullmatch(arguments[3])
    if found is None or not _CANONICAL_BRANCH.fullmatch(found.group(3)):
        raise refuse(
            f"the endpoint `{arguments[3]}` is not a literal "
            "`repos/<owner>/<name>/git/refs/heads/<branch>` path"
        )
    return GhDeleteRoute(API, step, f"{found.group(1)}/{found.group(2)}", ref=found.group(3))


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

    Every ``gh`` step that could delete a branch or ref must be in its canonical form,
    in a command with nothing around it that could change what ``gh`` acts on.
    """
    if _GH not in command:
        return []
    grouped = _grouped_gh_reason(command)
    if grouped is not None:
        raise _non_canonical(*grouped)
    steps = simple_commands(command)
    routes: list[GhDeleteRoute] = []
    for step in steps:
        parts = _prefix_and_arguments(step.words)
        if parts is None or not parts[1]:
            continue
        before, arguments = parts
        if arguments[0] == API:
            # A GraphQL request that deletes a ref is refused with its own reason.
            _check_graphql_request(step, arguments[1:], cwd)
        kind = _could_delete_a_ref(arguments)
        if kind is None:
            continue
        reason = _step_reason(step, before) or _command_context_reason(command, steps)
        if reason:
            verb = next((word for word in arguments if word in _PR_VERBS), "merge")
            raise _non_canonical(reason, kind, verb)
        if kind == _PR_KIND:
            routes.append(_canonical_pr(step, arguments))
        else:
            if _api_ref_action(arguments) == "move":
                raise _non_canonical(_MOVE_REASON, _API_KIND, "")
            routes.append(_canonical_api(step, arguments))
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


def _configured_remotes(directory: Path) -> dict[str, _Hosted]:
    """Remote name to what its configured URL names, for the hosted ones."""
    listing = run_git(directory, "config", "--get-regexp", r"^remote\..*\.url$")
    remotes: dict[str, _Hosted] = {}
    for line in listing.stdout.splitlines():
        key, _, url = line.partition(" ")
        key_found = _REMOTE_URL_KEY.fullmatch(key)
        url_found = _REMOTE_URL.fullmatch(url.strip())
        if key_found is not None and url_found is not None:
            url_host, scp_host, owner, name = url_found.groups()
            ssh_style = scp_host is not None or url.strip().lower().startswith("ssh")
            remotes[key_found.group(1)] = _Hosted(
                owner, name, _claimed_host(url_host or scp_host or ""), ssh_style
            )
    return remotes


def check_canonical_origin(route: GhDeleteRoute, target: RemoteTarget) -> None:
    """Refuse a canonical route whose repository or host is not the judged remote's.

    The canonical forms name the repository explicitly and carry no host, so ``gh`` acts
    on github.com: the route's repository must be ``target``'s ``owner/name`` and
    ``target``'s host (an ssh alias resolved) must be github.com.

    Raises:
        GhDeleteNotCanonical: When the repository differs, or the host is not github.com.
    """
    template = _PR_CANONICAL if route.kind != API else _API_CANONICAL
    template = template.replace("{verb}", route.kind.removeprefix("pr-"))
    judged = f"{target.owner}/{target.name}"
    if route.repository is None or route.repository.lower() != judged.lower():
        raise GhDeleteNotCanonical(
            f"the command names `{route.repository}`, not `{judged}` (remote `{target.remote}`)",
            template,
        )
    judged_host = target.host
    if judged_host and target.ssh_style:
        judged_host = resolve_ssh_config_host(judged_host)
    if judged_host != _GITHUB_HOST:
        raise GhDeleteNotCanonical(
            f"remote `{target.remote}` is on host `{judged_host or 'unknown'}`, and this "
            f"command acts on {_GITHUB_HOST}",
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
    remotes = _configured_remotes(directory)
    if repository is None:
        named = remotes.get(default_remote)
        if named is None:
            raise GhDeleteUnreadable(
                f"remote `{default_remote}` is not configured with a hosted repository URL"
            )
        return RemoteTarget(default_remote, named.owner, named.name, named.host, named.ssh_style)
    wanted = repository.lower()
    ordered = sorted(remotes, key=lambda name: name != default_remote)
    for name in ordered:
        hosted = remotes[name]
        if f"{hosted.owner}/{hosted.name}".lower() == wanted:
            return RemoteTarget(name, hosted.owner, hosted.name, hosted.host, hosted.ssh_style)
    raise GhDeleteUnreadable(f"no configured remote is the repository `{repository}`")
