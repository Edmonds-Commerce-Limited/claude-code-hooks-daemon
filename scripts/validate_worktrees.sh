#!/bin/bash
#
# Validate Worktree QA
#
# Runs QA sequentially in each active worktree to verify 100% pass.
# MUST run sequentially - concurrent QA causes daemon socket collisions
# and mypy cache corruption.
#
# See CLAUDE/Worktree.md for full documentation.
#
# Usage:
#   ./scripts/validate_worktrees.sh              # Validate all worktrees
#   ./scripts/validate_worktrees.sh worktree-plan-00028  # Validate one worktree
#

set -euo pipefail

# Colours
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
WORKTREES_DIR="${PROJECT_ROOT}/untracked/worktrees"

# Load SSOT venv resolver so fingerprint-keyed (v3.7.0+) and legacy
# (pre-v3.7.0) layouts are honoured with one precedence.
if ! declare -F resolve_existing_venv_python > /dev/null; then
    if [ -f "${SCRIPT_DIR}/install/venv_resolver.sh" ]; then
        # shellcheck source=install/venv_resolver.sh
        source "${SCRIPT_DIR}/install/venv_resolver.sh"
    fi
fi

# Track results
declare -a PASSED_WTS=()
declare -a FAILED_WTS=()

validate_worktree() {
    local wt_name="$1"
    local wt_dir="${WORKTREES_DIR}/${wt_name}"

    echo ""
    echo -e "${CYAN}========================================${NC}"
    echo -e "${CYAN}  Validating: ${wt_name}${NC}"
    echo -e "${CYAN}========================================${NC}"
    echo ""

    # Check worktree exists
    if [[ ! -d "${wt_dir}" ]]; then
        echo -e "${RED}ERROR${NC}: Worktree directory not found: ${wt_dir}"
        FAILED_WTS+=("${wt_name} (NOT FOUND)")
        return 1
    fi

    # Resolve venv python via SSOT (handles v3.7.0+ fingerprint-keyed
    # untracked/venv-*/ and legacy untracked/venv/ in one precedence).
    local wt_venv_python
    if declare -F resolve_existing_venv_python > /dev/null; then
        wt_venv_python="$(resolve_existing_venv_python "${wt_dir}")"
    else
        # FAIL FAST rather than falling back to the retired pre-v3.7.0
        # untracked/venv/ layout, which exists on no current install — that
        # fallback could only ever produce a misleading "NO VENV" verdict.
        echo -e "${RED}ERROR${NC}: venv resolver not available; cannot validate ${wt_name}" >&2
        FAILED_WTS+=("${wt_name} (NO RESOLVER)")
        return 1
    fi

    if ! venv_python_usable "${wt_venv_python}"; then
        echo -e "${RED}ERROR${NC}: Venv not usable. Run: cd ${wt_dir} && ./scripts/setup_worktree.sh --here"
        FAILED_WTS+=("${wt_name} (NO VENV)")
        return 1
    fi

    # pip lives alongside python inside the venv bin dir
    local wt_venv_bin wt_venv_pip
    wt_venv_bin="$(dirname "${wt_venv_python}")"
    wt_venv_pip="${wt_venv_bin}/pip"

    # Verify editable install points to worktree
    local editable_location
    editable_location=$("${wt_venv_pip}" show claude-code-hooks-daemon 2>/dev/null | grep "Editable project location" | cut -d' ' -f4- || echo "UNKNOWN")
    if [[ "${editable_location}" != "${wt_dir}" ]]; then
        echo -e "${RED}ERROR${NC}: Editable install points to wrong location"
        echo "  Expected: ${wt_dir}"
        echo "  Got: ${editable_location}"
        echo "  Fix: cd ${wt_dir} && ${wt_venv_pip} install -e '.[dev]'"
        FAILED_WTS+=("${wt_name} (WRONG VENV TARGET)")
        return 1
    fi
    echo -e "${GREEN}✓${NC} Venv editable install correct: ${editable_location}"

    # Run QA from within the worktree
    echo -e "${YELLOW}→${NC} Running QA suite..."
    local qa_log="/tmp/qa_${wt_name}_$$.txt"

    if (cd "${wt_dir}" && ./scripts/qa/run_all.sh > "${qa_log}" 2>&1); then
        echo -e "${GREEN}✓${NC} QA PASSED"
        PASSED_WTS+=("${wt_name}")
    else
        echo -e "${RED}✗${NC} QA FAILED - see ${qa_log}"
        # Diagnostic prints — grep-no-match (exit 1) is expected here, so we
        # wrap in `if` to keep set -e from aborting the function before the
        # final `return 1`. A real grep failure (exit >=2) is surfaced.
        if grep -A 12 "QA Summary" "${qa_log}" 2>/dev/null; then :; fi
        echo ""
        if grep "FAILED" "${qa_log}" 2>/dev/null; then :; fi
        FAILED_WTS+=("${wt_name}")
        return 1
    fi
}

# Main
echo -e "${CYAN}=== Worktree QA Validation ===${NC}"
echo ""
echo -e "${YELLOW}NOTE${NC}: Running QA sequentially (concurrent runs cause daemon"
echo "      socket collisions and mypy cache corruption)."

if [[ $# -gt 0 ]]; then
    # Validate specific worktree(s)
    for wt in "$@"; do
        validate_worktree "${wt}" || true
    done
else
    # Validate all worktrees
    if [[ ! -d "${WORKTREES_DIR}" ]]; then
        echo -e "${YELLOW}No worktrees found at ${WORKTREES_DIR}${NC}"
        exit 0
    fi

    # List all worktree directories
    for wt_dir in "${WORKTREES_DIR}"/worktree-*; do
        if [[ -d "${wt_dir}" ]]; then
            wt_name=$(basename "${wt_dir}")
            validate_worktree "${wt_name}" || true
        fi
    done
fi

# Summary
echo ""
echo -e "${CYAN}========================================${NC}"
echo -e "${CYAN}  Validation Summary${NC}"
echo -e "${CYAN}========================================${NC}"

if [[ ${#PASSED_WTS[@]} -gt 0 ]]; then
    for wt in "${PASSED_WTS[@]}"; do
        echo -e "  ${GREEN}✅ PASSED${NC}: ${wt}"
    done
fi

if [[ ${#FAILED_WTS[@]} -gt 0 ]]; then
    for wt in "${FAILED_WTS[@]}"; do
        echo -e "  ${RED}❌ FAILED${NC}: ${wt}"
    done
fi

echo ""
TOTAL=$(( ${#PASSED_WTS[@]} + ${#FAILED_WTS[@]} ))
echo "  Total: ${TOTAL}  Passed: ${#PASSED_WTS[@]}  Failed: ${#FAILED_WTS[@]}"

if [[ ${#FAILED_WTS[@]} -gt 0 ]]; then
    echo ""
    echo -e "${RED}NOT ALL WORKTREES PASSED${NC}"
    exit 1
else
    echo ""
    echo -e "${GREEN}ALL WORKTREES PASSED${NC}"
    exit 0
fi
