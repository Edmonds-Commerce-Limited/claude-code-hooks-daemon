"""The branch-reject review markers live in a module light enough for handler discovery.

``core.branch_reject`` is a large module (dozens of frozen dataclasses) that the daemon
start path would otherwise import through every handler that names a review marker.
The markers and the two pure functions over them sit in ``branch_reject_markers``;
``branch_reject`` re-exports the same objects, so there is one definition.
"""

import json
import subprocess
import sys

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core import branch_reject, branch_reject_markers

NONCE = "0123456789abcdef0123456789abcdef"


class TestMarkers:
    """The marker constants and the functions over them."""

    def test_branch_reject_reexports_the_same_objects(self) -> None:
        assert branch_reject.REVIEWER_AGENT_TYPE is branch_reject_markers.REVIEWER_AGENT_TYPE
        assert branch_reject.PROMPT_MARKER is branch_reject_markers.PROMPT_MARKER
        assert branch_reject.prompt_nonce is branch_reject_markers.prompt_nonce
        assert branch_reject.is_reviewer_dispatch is branch_reject_markers.is_reviewer_dispatch

    def test_prompt_nonce_reads_a_well_formed_first_line(self) -> None:
        prompt = f"{branch_reject_markers.PROMPT_MARKER}{NONCE}\nthe rest"
        assert branch_reject_markers.prompt_nonce(prompt) == NONCE

    def test_prompt_nonce_refuses_a_malformed_first_line(self) -> None:
        assert branch_reject_markers.prompt_nonce("no marker here") is None
        assert branch_reject_markers.prompt_nonce(f"{branch_reject_markers.PROMPT_MARKER}x") is None

    def test_is_reviewer_dispatch_by_type_or_by_prompt(self) -> None:
        markers = branch_reject_markers
        assert markers.is_reviewer_dispatch(markers.REVIEWER_AGENT_TYPE, "anything")
        assert markers.is_reviewer_dispatch("general-purpose", f"{markers.PROMPT_MARKER}{NONCE}")
        assert not markers.is_reviewer_dispatch("general-purpose", "an ordinary prompt")


class TestImportFootprint:
    """Handler discovery leaves ``branch_reject`` itself unloaded."""

    def test_discovery_does_not_load_branch_reject(self) -> None:
        code = (
            "import json, sys; "
            "from claude_code_hooks_daemon.handlers.registry import HandlerRegistry; "
            "HandlerRegistry().discover(); "
            "print(json.dumps('claude_code_hooks_daemon.core.branch_reject' in sys.modules))"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            timeout=Timeout.REQUEST_LONG,
        )
        assert json.loads(done.stdout) is False
