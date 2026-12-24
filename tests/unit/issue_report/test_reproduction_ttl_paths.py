"""A reproduction's fixtures live in a time-limit folder of scratch (Plan 00665 DESIGN-scratch-ttl.md).

Once a scratch entry outside ``ttl-<limit>/`` is refused at write time, a reproduction naming
``untracked/scratch/<name>/...`` points at a fixture nobody can make. The generator accepts a path
in a ttl folder, refuses one directly under the root, and still refuses client code.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.issue_report.reproduction import check_reproduction


class TestWhereAFixtureMayLive:
    @pytest.mark.parametrize("limit", ["1m", "5m", "60m", "24h"])
    def test_a_fixture_in_a_ttl_folder_is_accepted(self, limit: str) -> None:
        text = f"Run bash untracked/scratch/ttl-{limit}/1800000000-repro/repro.sh and see the deny."

        assert check_reproduction(text) == ()

    def test_a_fixture_directly_under_the_root_is_refused_naming_scratch_new(self) -> None:
        problems = check_reproduction("Run bash untracked/scratch/notes/repro.sh and see the deny.")

        assert [p.offending for p in problems] == ["untracked/scratch/notes/repro.sh"]
        assert "scratch new <name> --ttl" in problems[0].reason

    def test_client_code_is_still_refused(self) -> None:
        problems = check_reproduction("Run bash app/billing/repro.sh and see the deny.")

        assert [p.offending for p in problems] == ["app/billing/repro.sh"]

    def test_the_refusals_point_at_a_ttl_folder(self) -> None:
        problems = check_reproduction("Run bash /home/someone/repro.sh and see the deny.")

        assert "untracked/scratch/ttl-24h/" in problems[0].reason
