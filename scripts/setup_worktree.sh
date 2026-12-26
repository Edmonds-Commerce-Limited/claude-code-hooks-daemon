#!/bin/bash
#
# Worktree Setup Script
#
# Creates a git worktree with proper Python venv for agent team workflows.
# See CLAUDE/Worktree.md for full documentation.
#
# Usage:
#   ./scripts/setup_worktree.sh <branch-name>
#   ./scripts/setup_worktree.sh <branch-name> <base-branch>
#   ./scripts/setup_worktree.sh --here
#
# --here gives the checkout this script stands in its own venv: run it inside a
# worktree that exists already and has none.
#
# Examples:
#   # Create parent worktree from main:
#   ./scripts/setup_worktree.sh worktree-plan-00028
#
#   # Create child worktree from parent:
#   ./scripts/setup_worktree.sh worktree-child-plan-00028-handler-a worktree-plan-00028
#

set -euo pipefail
# A git hook names its own repository in these, and they win over git -C.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE

# Colours
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

# Project root (always /workspace or wherever the main repo is)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
WORKTREES_DIR="${PROJECT_ROOT}/untracked/worktrees"

# Load SSOT venv helpers (v3.7.0+ fingerprint-keyed layout).
# shellcheck source=install/output.sh
source "${SCRIPT_DIR}/install/output.sh"
# shellcheck source=install/mode_guard.sh
source "${SCRIPT_DIR}/install/mode_guard.sh"
# shellcheck source=install/python_fingerprint.sh
source "${SCRIPT_DIR}/install/python_fingerprint.sh"
# shellcheck source=install/venv.sh
source "${SCRIPT_DIR}/install/venv.sh"
# shellcheck source=install/venv_resolver.sh
source "${SCRIPT_DIR}/install/venv_resolver.sh"
# shellcheck source=lib/python_discovery.sh
source "${SCRIPT_DIR}/lib/python_discovery.sh"

# The oldest Python this script runs on; pyproject's requires-python may raise it.
SETUP_PYTHON_FLOOR="3.11"
SETUP_PYTHON=""

# _resolve_setup_python() - Set SETUP_PYTHON to the resolved interpreter every
# step below runs (version read, socket-path measure, venv build). Honours
# $HOOKS_DAEMON_PYTHON, else the newest compatible one on PATH. Never a bare
# python3: with none found the script stops and names the floor.
_resolve_setup_python() {
    local found
    if ! found="$(find_latest_python "${SETUP_PYTHON_FLOOR}" "${PROJECT_ROOT}/pyproject.toml")"; then
        echo -e "${RED}ERROR${NC}: no Python >= ${SETUP_PYTHON_FLOOR} found to run worktree setup." >&2
        echo "  Set HOOKS_DAEMON_PYTHON to a valid interpreter or install one on PATH." >&2
        return 1
    fi
    SETUP_PYTHON="${found}"
}

# Read the daemon version string so ensure_venv can stamp the venv with it.
_read_daemon_version() {
    local version_file="$1"
    "${SETUP_PYTHON}" - "$version_file" <<'PY'
import sys, re, pathlib
path = pathlib.Path(sys.argv[1])
match = re.search(r'__version__\s*=\s*"([^"]+)"', path.read_text())
if not match:
    sys.exit("version.py missing __version__")
print(match.group(1))
PY
}

usage() {
    echo "Usage: $0 <branch-name> [base-branch]"
    echo "       $0 --here"
    echo ""
    echo "Arguments:"
    echo "  branch-name   Branch name for the worktree (must start with 'worktree-')"
    echo "  base-branch   Optional base branch to create from (default: current branch)"
    echo "  --here        Set up the worktree you are in; no branch or worktree is created"
    echo ""
    echo "Examples:"
    echo "  # Parent worktree from main:"
    echo "  $0 worktree-plan-00028"
    echo ""
    echo "  # Child worktree from parent:"
    echo "  $0 worktree-child-plan-00028-handler-a worktree-plan-00028"
    exit 1
}

# Validate arguments
if [[ $# -lt 1 ]]; then
    usage
fi

BRANCH_NAME="$1"
BASE_BRANCH="${2:-}"
HERE="false"
if [[ "${BRANCH_NAME}" == "--here" ]]; then
    if [[ $# -gt 1 ]]; then
        usage
    fi
    HERE="true"
    BRANCH_NAME="$(git -C "${PROJECT_ROOT}" rev-parse --abbrev-ref HEAD)"
fi

# Validate branch name prefix
if [[ "${HERE}" == "false" ]] && [[ ! "${BRANCH_NAME}" =~ ^worktree- ]]; then
    echo -e "${RED}ERROR${NC}: Branch name must start with 'worktree-'"
    echo "  Got: ${BRANCH_NAME}"
    echo "  Expected: worktree-plan-NNNNN or worktree-child-<parent>-<task>"
    exit 1
fi

# Validate child worktree has base branch specified
if [[ "${BRANCH_NAME}" =~ ^worktree-child- ]] && [[ -z "${BASE_BRANCH}" ]]; then
    echo -e "${YELLOW}WARNING${NC}: Child worktree without base branch."
    echo "  Child worktrees should branch from their parent:"
    echo "  $0 ${BRANCH_NAME} worktree-plan-NNNNN"
    echo ""
    echo "  Creating from current branch instead..."
fi

WORKTREE_DIR="${WORKTREES_DIR}/${BRANCH_NAME}"
if [[ "${HERE}" == "true" ]]; then
    WORKTREE_DIR="${PROJECT_ROOT}"
fi

echo -e "${CYAN}=== Worktree Setup ===${NC}"
echo "  Branch:    ${BRANCH_NAME}"
echo "  Base:      ${BASE_BRANCH:-<current branch>}"
echo "  Directory: ${WORKTREE_DIR}"
echo ""

# Step 0a: a worktree must not be created from INSIDE a worktree.
#
# A worktree carries the whole tree, `scripts/` included, so running the copy
# that is right there is the natural thing to do — and PROJECT_ROOT comes from
# this script's own location, so the new worktree would land under the INNER
# checkout. An agent dispatched with `isolation: worktree` already has one, and
# cannot tell its cwd apart from a normal checkout.
#
# The path length is only the visible half, and Step 0 below now catches that.
# The expensive half is that work committed in the nested tree lives on a branch
# inside a tree the coordinator later reaps. Plan 00422 N9, Plan 00433.
#
# The documented CHILD worktree workflow is unaffected: a child is created from
# the main checkout with a parent base branch, so this never fires for it.
preflight_not_nested() {
    local git_dir common_dir
    if ! git_dir="$(git -C "${PROJECT_ROOT}" rev-parse --absolute-git-dir)"; then
        echo -e "${YELLOW}WARNING${NC}: could not ask git whether this checkout is a worktree."
        echo "  Proceeding anyway — a broken check must not block worktree creation."
        return 0
    fi
    if ! common_dir="$(git -C "${PROJECT_ROOT}" rev-parse --path-format=absolute --git-common-dir)"
    then
        echo -e "${YELLOW}WARNING${NC}: could not resolve this repository's common git dir."
        echo "  Proceeding anyway — a broken check must not block worktree creation."
        return 0
    fi

    # Equal in a normal checkout; in a LINKED worktree the git dir is
    # <common>/worktrees/<name> while the common dir stays the main one.
    if [[ "${git_dir}" == "${common_dir}" ]]; then
        return 0
    fi

    local enclosing
    enclosing="$(dirname "${common_dir}")"
    echo -e "${RED}ERROR${NC}: this checkout is itself a git worktree, so nothing was created."
    echo "  Here:      ${PROJECT_ROOT}"
    echo "  Enclosing: ${enclosing}"
    echo ""
    echo "  Creating a worktree from here nests it under this one. Its socket path"
    echo "  grows by the length of this directory, its commits land on a branch"
    echo "  inside a tree the coordinator may reap, and its QA is graded against"
    echo "  whichever daemon that tree resolves."
    echo ""
    echo "  Run it in the enclosing checkout instead:"
    # The base branch is appended only when there is one: this line is meant to
    # be copied, and a trailing argument separator invites an empty second
    # argument the script would then have to interpret.
    local rerun="cd ${enclosing} && ./scripts/setup_worktree.sh ${BRANCH_NAME}"
    if [[ -n "${BASE_BRANCH:-}" ]]; then
        rerun="${rerun} ${BASE_BRANCH}"
    fi
    echo "    ${rerun}"
    echo ""
    echo "  If you were dispatched with isolation: worktree, you already have an"
    echo "  isolated checkout — this one — and need no second. To give it its own"
    echo "  venv, run here: ./scripts/setup_worktree.sh --here"
    return 1
}

if [[ "${HERE}" == "false" ]] && ! preflight_not_nested; then
    exit 1
fi

# Step 0: the worktree's daemon socket path must fit under the AF_UNIX cap.
#
# Over the cap the daemon does NOT fail: it silently relocates its runtime
# files to /tmp and starts fine. The acceptance gates then look for a socket
# under untracked/, find none, and print "Start it with: ./bin/hooks-daemon
# restart" — a remedy guaranteed not to work, because a restart lands in /tmp
# for the same reason. That is hours later, in a worktree nobody is watching.
#
# The length is a property of the BRANCH NAME, so a short name works and a
# descriptive one silently does not. Measured here, before anything is created,
# so the cost is a rename rather than a debugging session. Plan 00422 N6.
preflight_socket_path() {
    local worktree_dir="$1"
    local self_install="false"
    if is_self_install_checkout "${PROJECT_ROOT}"; then
        self_install="true"
    fi

    # Measured under the resolved SETUP_PYTHON, with paths.py loaded by FILE rather
    # than imported by package path. Both halves are load-bearing (Plan 00431):
    #
    #   - a venv is not required, so the check still runs in a worktree created
    #     from inside another worktree, which has none yet and is exactly where
    #     the path is long enough to matter;
    #   - importing `claude_code_hooks_daemon.daemon.paths` would execute the
    #     package `__init__`, which pulls in FrontController and therefore
    #     pydantic. `paths.py` itself is stdlib-only, so loading the file skips
    #     that and the limit still comes from the daemon's own constant — never
    #     a second copy of 104 living in this script.
    local paths_module="${PROJECT_ROOT}/src/claude_code_hooks_daemon/daemon/paths.py"
    if [[ ! -f "${paths_module}" ]]; then
        echo -e "${YELLOW}WARNING${NC}: could not find paths.py, so the socket path was not measured."
        echo "  Looked for: ${paths_module}"
        echo "  Proceeding anyway — a broken check must not block worktree creation."
        return 0
    fi

    local report
    if ! report="$("${SETUP_PYTHON}" - "${paths_module}" "${worktree_dir}" "${self_install}" <<'PY'
import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("_hooks_daemon_paths", sys.argv[1])
if spec is None or spec.loader is None:
    sys.exit(f"cannot load {sys.argv[1]}")
paths = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paths)

root = Path(sys.argv[2])
path = paths.prospective_socket_path(root, self_install=sys.argv[3] == "true")
overflow = paths.socket_path_overflow(path)
print(f"{overflow} {len(str(path))} {paths._UNIX_SOCKET_PATH_LIMIT} {path}")
PY
    )"; then
        echo -e "${YELLOW}WARNING${NC}: socket-path pre-flight could not run."
        echo "  Proceeding anyway — a broken check must not block worktree creation."
        return 0
    fi

    local overflow length limit sock_path
    read -r overflow length limit sock_path <<<"${report}"

    if [[ "${overflow}" -gt 0 ]]; then
        echo -e "${RED}ERROR${NC}: the daemon socket path for this branch is ${overflow} byte(s) over the limit."
        echo "  Path:   ${sock_path}"
        echo "  Length: ${length} bytes (AF_UNIX limit here: ${limit})"
        echo ""
        echo "  Nothing has been created. The daemon would still START, but it would"
        echo "  put its socket in /tmp, and the acceptance gates would then report"
        echo "  'no live socket found under untracked/' with a restart instruction"
        echo "  that cannot fix it."
        echo ""
        echo "  Fix: shorten the branch name by at least ${overflow} character(s)."
        return 1
    fi

    echo -e "${GREEN}✓${NC} Socket path fits (${length}/${limit} bytes)"
    return 0
}

if ! _resolve_setup_python; then
    exit 1
fi

# A worktree that exists cannot get a shorter path from here, and its tests run without a
# daemon of its own, so --here goes on after the message.
if ! preflight_socket_path "${WORKTREE_DIR}" && [[ "${HERE}" == "false" ]]; then
    exit 1
fi

# Steps 1 to 3: a new worktree; --here has one.
create_worktree() {
    mkdir -p "${WORKTREES_DIR}"
    if [[ -d "${WORKTREE_DIR}" ]]; then
        echo -e "${RED}ERROR${NC}: Worktree directory already exists: ${WORKTREE_DIR}"
        echo "  To give it its own venv: cd ${WORKTREE_DIR} && ./scripts/setup_worktree.sh --here"
        echo "  To remove: git worktree remove ${WORKTREE_DIR}"
        return 1
    fi
    echo -e "${YELLOW}→${NC} Creating git worktree..."
    if [[ -n "${BASE_BRANCH}" ]]; then
        git -C "${PROJECT_ROOT}" worktree add "${WORKTREE_DIR}" -b "${BRANCH_NAME}" "${BASE_BRANCH}"
    else
        git -C "${PROJECT_ROOT}" worktree add "${WORKTREE_DIR}" -b "${BRANCH_NAME}"
    fi
}

cd "${PROJECT_ROOT}"
if [[ "${HERE}" == "false" ]]; then
    if ! create_worktree; then
        exit 1
    fi
    echo -e "${GREEN}✓${NC} Worktree created"
fi

# Step 4: Create fingerprint-keyed Python venv via SSOT helper.
# ensure_venv picks untracked/venv-{fingerprint}/ so concurrent containers
# with the same Python share one venv, and distinct Pythons don't collide.
DAEMON_VERSION="$(_read_daemon_version "${WORKTREE_DIR}/src/claude_code_hooks_daemon/version.py")"
echo -e "${YELLOW}→${NC} Creating Python venv (fingerprint-keyed)..."
WT_VENV_PATH="$(ensure_venv "${WORKTREE_DIR}" "v${DAEMON_VERSION}" "${SETUP_PYTHON}")"
if [[ -z "${WT_VENV_PATH}" ]] || ! venv_python_usable "${WT_VENV_PATH}/bin/python"; then
    echo -e "${RED}✗${NC} Failed to create venv via ensure_venv"
    exit 1
fi
echo -e "${GREEN}✓${NC} Venv created at ${WT_VENV_PATH}"

# Step 4b: Sync the dev extras into that venv.
#
# ensure_venv builds the RUNTIME venv a client install needs — no pytest, no
# ruff, no mypy — because the client installer never asks for the `dev` extra.
# A worktree exists to run QA, so it needs the same dev toolchain the main
# checkout gets from venv-include.bash's install_deps: `--frozen --all-extras`
# into the same fingerprint venv, so it matches uv.lock exactly. Link mode
# follows ensure_venv's choice: copy inside a container (uv's cache and the
# bind-mounted target are cross-device), uv's default elsewhere.
echo -e "${YELLOW}→${NC} Installing dev extras (the test, lint and type tools) from uv.lock..."
WT_LINK_MODE="${UV_LINK_MODE:-}"
if [[ -z "${WT_LINK_MODE}" ]] && _uv_in_container; then
    WT_LINK_MODE="copy"
fi
# --python pins the venv's own interpreter (00466 N114): without it uv may
# rebuild the venv on the Python it prefers rather than the one it was made on.
WT_VENV_PYTHON="${WT_VENV_PATH}/bin/python"
if [[ -n "${WT_LINK_MODE}" ]]; then
    UV_LINK_MODE="${WT_LINK_MODE}" UV_PROJECT_ENVIRONMENT="${WT_VENV_PATH}" \
        uv sync --frozen --all-extras --python "${WT_VENV_PYTHON}" --project "${WORKTREE_DIR}" --quiet
else
    UV_PROJECT_ENVIRONMENT="${WT_VENV_PATH}" \
        uv sync --frozen --all-extras --python "${WT_VENV_PYTHON}" --project "${WORKTREE_DIR}" --quiet
fi
if ! "${WT_VENV_PYTHON}" -c "import pytest"; then
    echo -e "${RED}✗${NC} Dev extras did not install: 'import pytest' fails in ${WT_VENV_PATH}"
    echo "  QA cannot run in this worktree. Fix: UV_PROJECT_ENVIRONMENT=${WT_VENV_PATH} uv sync --frozen --all-extras --python ${WT_VENV_PYTHON} --project ${WORKTREE_DIR}"
    exit 1
fi
echo -e "${GREEN}✓${NC} Dev extras installed (the test runner imports)"

# The venv's name declares its Python (`-py311-` is 3.11). A venv running any
# other Python makes the daemon and every QA run in this worktree lie about the
# interpreter they test, so refuse it (00466 N114).
# The name is venv-{slug}-py{MM}-{hash}; read py{MM} from the right, since the
# slug is a path and can contain anything.
WT_VENV_NAME="$(basename "${WT_VENV_PATH}")"
WT_VENV_NAME="${WT_VENV_NAME%-*}"
WT_DECLARED_PY="${WT_VENV_NAME##*-py}"
if [[ ! "${WT_DECLARED_PY}" =~ ^[0-9]+$ ]]; then
    WT_DECLARED_PY=""
fi
WT_ACTUAL_PY="$("${WT_VENV_PYTHON}" -c 'import sys; print("%d%d" % sys.version_info[:2])')"
if [[ -z "${WT_DECLARED_PY}" ]] || [[ "${WT_DECLARED_PY}" != "${WT_ACTUAL_PY}" ]]; then
    echo -e "${RED}✗${NC} ${WT_VENV_PATH} runs Python ${WT_ACTUAL_PY}, but its name declares py${WT_DECLARED_PY:-(none)}."
    echo "  uv did not build it on the interpreter it was fingerprinted from. Remove it and re-run."
    exit 1
fi
echo -e "${GREEN}✓${NC} Venv Python matches its fingerprint (py${WT_ACTUAL_PY})"

# Step 5: Verify editable install points to correct source.
# uv sync already installed the package editable via pyproject; just verify.
# Asked of the interpreter, not of pip: a uv-managed venv ships no pip, and a
# missing binary inside a $(...) assignment under `set -e` aborts the whole
# script silently, before the steps below ever run.
EDITABLE_LOCATION=$("${WT_VENV_PATH}/bin/python" - <<'PY'
import claude_code_hooks_daemon
from pathlib import Path

# <checkout>/src/claude_code_hooks_daemon/__init__.py -> <checkout>
print(Path(claude_code_hooks_daemon.__file__).resolve().parents[2])
PY
)
if [[ "${EDITABLE_LOCATION}" == "$(cd "${WORKTREE_DIR}" && pwd -P)" ]]; then
    echo -e "${GREEN}✓${NC} Editable install points to worktree source: ${EDITABLE_LOCATION}"
else
    echo -e "${RED}✗${NC} Editable install points to WRONG location: ${EDITABLE_LOCATION}"
    echo "  Expected: ${WORKTREE_DIR}"
    echo "  This means tests will import from the wrong source!"
    exit 1
fi

# Step 7: Verify the QA entry point is accessible
if [[ -x "${WORKTREE_DIR}/scripts/qa/llm_qa.py" ]]; then
    echo -e "${GREEN}✓${NC} QA scripts accessible"
else
    echo -e "${YELLOW}⚠${NC}  QA scripts may not be executable (run chmod +x if needed)"
fi

# Step 8: Create daemon untracked directory
mkdir -p "${WORKTREE_DIR}/.claude/hooks-daemon/untracked"
echo -e "${GREEN}✓${NC} Daemon untracked directory created"

# Step 9: Provision .claude/hooks-daemon.env for the new worktree.
#
# The file is gitignored, so `git worktree add` never brings it across, and
# init.sh only enters self-install mode when it EXISTS. Without it every hook
# wrapper in the worktree answers with its "not installed" fallback — which
# for Stop is decision=block, i.e. indistinguishable from a working gate.
#
# Written by the installer's own create_daemon_env, so there is one definition
# of this file's content; never copied from another checkout, which would
# carry that checkout's hand-edits (and defeat worktree isolation). The
# content it writes is checkout-agnostic: HOOKS_DAEMON_ROOT_DIR="$PROJECT_PATH"
# is expanded by init.sh against whichever checkout sources it.
echo -e "${YELLOW}→${NC} Provisioning .claude/hooks-daemon.env..."
if ! "${WT_VENV_PATH}/bin/python" - "${WORKTREE_DIR}" <<'PY'
import sys
from pathlib import Path

worktree = Path(sys.argv[1])
sys.path.insert(0, str(worktree))
from install import create_daemon_env

create_daemon_env(worktree, daemon_root="$PROJECT_PATH")
PY
then
    echo -e "${RED}✗${NC} Failed to write ${WORKTREE_DIR}/.claude/hooks-daemon.env"
    echo "  Without it the worktree's hooks answer 'daemon not installed'."
    exit 1
fi

echo ""
echo -e "${GREEN}=== Worktree Ready ===${NC}"
echo ""
echo "Quick start:"
echo "  cd ${WORKTREE_DIR}"
echo ""
echo "Run QA (targeted; full QA is the coordinator's batched integration gate):"
echo "  cd ${WORKTREE_DIR} && ./scripts/qa/llm_qa.py changed"
echo ""
echo "Verify daemon (run from INSIDE the worktree — ./bin/hooks-daemon anchors"
echo "to its own location, so it resolves this worktree's venv, not the main one):"
echo "  ./bin/hooks-daemon restart"
echo "  ./bin/hooks-daemon status"
echo ""
echo "Agent prompt template:"
echo "  You are working in a git worktree at ${WORKTREE_DIR}/"
echo "  DO NOT work in /workspace - only work in YOUR worktree directory."
echo "  Run the daemon CLI as ./bin/hooks-daemon from that worktree."
echo "  Before committing, run TARGETED QA: ./scripts/qa/llm_qa.py changed, plus"
echo "  ./scripts/qa/llm_qa.py <tool>, and pytest tests/unit/qa/test_x.py naming"
echo "  each test file you touched by its path."
echo "  Do not run full QA: it is the coordinator's batched integration gate,"
echo "  run once over every ready branch merged together. Hand over a commit hash."
