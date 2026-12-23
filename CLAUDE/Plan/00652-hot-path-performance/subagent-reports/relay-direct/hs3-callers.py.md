Origin: worktree relay-direct, ignored scratch file hs3/callers.py

```python
"""Print callers of the hottest leaf groups from a saved plain-path profile.

Run with PYTHONPATH=/workspace/src:<this dir>.
"""

from __future__ import annotations

import cProfile
import io
import pstats
from pathlib import Path

import payloads
import profile_guard

OUT = Path(__file__).parent


def main() -> None:
    handler = profile_guard.build_handler()
    inputs = [
        hi for hi in payloads.build(500) if not hi["tool_input"]["command"].startswith("find . ")
    ]
    for hi in inputs[:50]:
        handler.matches(hi)
    prof = cProfile.Profile()
    prof.enable()
    for hi in inputs:
        handler.matches(hi)
    prof.disable()
    s = io.StringIO()
    st = pstats.Stats(prof, stream=s).sort_stats("cumulative")
    for pat in (
        r"first_matching_glob",
        r"heredoc_operators.py:\d+\(run\)",
        r"scan_heredocs",
        r"strip_quoted_heredoc_bodies",
        r"split_unquoted_spans",
        r"method 'startswith'",
        r"_token_mention_judged",
        r"effective_cwds",
    ):
        st.print_callers(pat)
    (OUT / "plain_callers.txt").write_text(s.getvalue())


if __name__ == "__main__":
    main()

```
