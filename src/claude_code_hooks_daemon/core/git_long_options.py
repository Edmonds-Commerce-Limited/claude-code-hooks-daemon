"""Long-option resolution the way git does it, for every guard that reads a git command.

git accepts an option spelled exactly, else any UNIQUE prefix of one, of any length
(`git fetch --fo` is `--force`); a prefix that fits several options is rejected as
ambiguous (`git fetch --f`). A guard must read a command the way git will, so it resolves
an argument here against the option list of the subcommand and treats an ambiguous prefix
as a reading it cannot make (fail closed).

The lists are the long options each subcommand's own usage prints (``git <subcommand> -h``,
git 2.47), in git's notation: ``--[no-]x`` stands for both ``--x`` and ``--no-x``. Hidden
options are not listed there, so an abbreviation can only be wider than git's own.
"""

from functools import cache
from typing import Final

_OPTIONS_END: Final[str] = "--"
_NEGATION: Final[str] = "[no-]"

_FETCH: Final[str] = (
    "--[no-]all --[no-]append --[no-]atomic --[no-]auto-gc --[no-]auto-maintenance "
    "--[no-]deepen --[no-]depth --[no-]dry-run --[no-]filter --[no-]force --[no-]jobs "
    "--[no-]keep --[no-]multiple --[no-]negotiate-only --[no-]negotiation-tip "
    "--[no-]porcelain --[no-]prefetch --[no-]progress --[no-]prune --[no-]prune-tags "
    "--[no-]quiet --[no-]recurse-submodules --[no-]server-option --[no-]set-upstream "
    "--[no-]shallow-exclude --[no-]shallow-since --[no-]show-forced-updates --[no-]stdin "
    "--[no-]tags --[no-]update-head-ok --[no-]update-shallow --[no-]upload-pack "
    "--[no-]verbose --[no-]write-commit-graph --[no-]write-fetch-head "
    "--all --auto --ipv4 --ipv6 --multiple --no-tags --refetch --refmap --unshallow"
)
_PULL: Final[str] = (
    "--[no-]all --[no-]allow-unrelated-histories --[no-]append --[no-]autostash "
    "--[no-]cleanup --[no-]commit --[no-]deepen --[no-]depth --[no-]dry-run --[no-]edit "
    "--[no-]ff --[no-]force --[no-]gpg-sign --[no-]ipv4 --[no-]ipv6 --[no-]jobs --[no-]keep "
    "--[no-]log --[no-]negotiation-tip --[no-]progress --[no-]prune --[no-]quiet "
    "--[no-]rebase --[no-]recurse-submodules --[no-]server-option --[no-]set-upstream "
    "--[no-]shallow-exclude --[no-]shallow-since --[no-]show-forced-updates --[no-]signoff "
    "--[no-]squash --[no-]stat --[no-]strategy --[no-]strategy-option --[no-]tags "
    "--[no-]update-shallow --[no-]upload-pack --[no-]verbose --[no-]verify "
    "--[no-]verify-signatures --ff-only --refmap --unshallow"
)
_BRANCH: Final[str] = (
    "--[no-]abbrev --[no-]color --[no-]column --[no-]copy --[no-]create-reflog "
    "--[no-]delete --[no-]edit-description --[no-]force --[no-]format --[no-]ignore-case "
    "--[no-]list --[no-]move --[no-]omit-empty --[no-]points-at --[no-]quiet "
    "--[no-]recurse-submodules --[no-]set-upstream-to --[no-]show-current --[no-]sort "
    "--[no-]track --[no-]unset-upstream --[no-]verbose --all --contains --format --merged "
    "--no-contains --no-merged --points-at --recurse-submodules --remotes"
)
_CHECKOUT: Final[str] = (
    "--[no-]conflict --[no-]detach --[no-]force --[no-]guess --[no-]ignore-other-worktrees "
    "--[no-]ignore-skip-worktree-bits --[no-]merge --[no-]orphan --[no-]overlay "
    "--[no-]overwrite-ignore --[no-]patch --[no-]pathspec-file-nul "
    "--[no-]pathspec-from-file --[no-]progress --[no-]quiet --[no-]recurse-submodules "
    "--[no-]track --ours --pathspec-from-file --theirs"
)
_SWITCH: Final[str] = (
    "--[no-]conflict --[no-]create --[no-]detach --[no-]discard-changes --[no-]force "
    "--[no-]force-create --[no-]guess --[no-]ignore-other-worktrees --[no-]merge "
    "--[no-]orphan --[no-]overwrite-ignore --[no-]progress --[no-]quiet "
    "--[no-]recurse-submodules --[no-]track"
)
_WORKTREE_ADD: Final[str] = (
    "--[no-]checkout --[no-]detach --[no-]force --[no-]guess-remote --[no-]lock "
    "--[no-]orphan --[no-]quiet --[no-]reason --[no-]track --checkout --detach --lock "
    "--orphan --reason"
)
_UPDATE_REF: Final[str] = "--[no-]create-reflog --[no-]stdin --deref --no-deref --stdin"
_SYMBOLIC_REF: Final[str] = (
    "--[no-]delete --[no-]quiet --[no-]recurse --[no-]short --delete --no-recurse --short"
)
_PUSH: Final[str] = (
    "--[no-]all --[no-]atomic --[no-]branches --[no-]delete --[no-]dry-run --[no-]exec "
    "--[no-]follow-tags --[no-]force --[no-]force-if-includes --[no-]force-with-lease "
    "--[no-]mirror --[no-]porcelain --[no-]progress --[no-]prune --[no-]push-option "
    "--[no-]quiet --[no-]receive-pack --[no-]recurse-submodules --[no-]repo "
    "--[no-]set-upstream --[no-]signed --[no-]tags --[no-]thin --[no-]verbose --all "
    "--branches --ipv4 --ipv6 --mirror --no-verify --verify"
)
_REBASE: Final[str] = (
    "--[no-]autosquash --[no-]autostash --[no-]committer-date-is-author-date --[no-]exec "
    "--[no-]force-rebase --[no-]fork-point --[no-]gpg-sign --[no-]ignore-whitespace "
    "--[no-]keep-base --[no-]onto --[no-]quiet --[no-]reapply-cherry-picks "
    "--[no-]rebase-merges --[no-]rerere-autoupdate --[no-]reschedule-failed-exec "
    "--[no-]reset-author-date --[no-]root --[no-]signoff --[no-]strategy "
    "--[no-]strategy-option --[no-]update-refs --[no-]verbose --[no-]whitespace --abort "
    "--apply --continue --edit-todo --empty --exec --ff --fork-point --interactive "
    "--keep-base --merge --no-ff --no-stat --no-verify --onto --quit --root "
    "--show-current-patch --skip --stat --verify"
)

_USAGE: Final[dict[str, str]] = {
    "fetch": _FETCH,
    "pull": _PULL,
    "branch": _BRANCH,
    "checkout": _CHECKOUT,
    "switch": _SWITCH,
    "worktree add": _WORKTREE_ADD,
    "update-ref": _UPDATE_REF,
    "symbolic-ref": _SYMBOLIC_REF,
    "push": _PUSH,
    "rebase": _REBASE,
}


class AmbiguousOptionError(ValueError):
    """An option prefix that fits several options, which git itself rejects."""


@cache
def _options(command: str) -> frozenset[str]:
    """The long options of ``command``, each ``--[no-]x`` expanded to ``--x`` and ``--no-x``."""
    usage = _USAGE[command]
    names: set[str] = set()
    for word in usage.split():
        if _NEGATION in word:
            names.add(word.replace(_NEGATION, ""))
            names.add(word.replace(_NEGATION, "no-"))
        else:
            names.add(word)
    return frozenset(names)


def resolve_long_option(command: str, argument: str) -> str | None:
    """The full long option ``argument`` names for git subcommand ``command``, else None.

    An exact name wins; otherwise a prefix of any length that fits exactly one option. The
    text from ``=`` on is a value and is ignored.

    Args:
        command: One of the subcommands this module lists (``fetch``, ``worktree add``, ...).
        argument: A word starting with ``--``.

    Returns:
        The full option name, or None when ``argument`` is ``--`` or fits no option.

    Raises:
        KeyError: ``command`` has no option list here.
        AmbiguousOptionError: ``argument`` is a prefix of several options.
    """
    options = _options(command)
    name = argument.split("=", 1)[0]
    if name == _OPTIONS_END:
        return None
    if name in options:
        return name
    found = sorted(option for option in options if option.startswith(name))
    if len(found) > 1:
        raise AmbiguousOptionError(f"`{name}` fits {', '.join(found)}")
    return found[0] if found else None
