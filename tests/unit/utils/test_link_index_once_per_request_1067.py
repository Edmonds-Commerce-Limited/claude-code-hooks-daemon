"""One hook request checks the link index against the filesystem once (GitHub #1067).

``cp -r a b c to/`` asks for the links below each folder it reads, and every guard
that judges the command asks again. Each question checked the whole project's index
anew, so a plain copy of a few small folders cost seconds in a large project.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils.bounded_walk import Bounded
from claude_code_hooks_daemon.utils.link_index import LinkIndex, LinkScanResult
from claude_code_hooks_daemon.utils.request_memo import request_memo_scope


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    link_index.reset_link_indexes()
    root = tmp_path / "proj"
    (root / "a").mkdir(parents=True)
    (root / "a" / "first").symlink_to(root)
    link_index.prewarm(str(root))
    link_index.wait_for_link_index(30.0)
    yield root
    link_index.reset_link_indexes()


@pytest.fixture()
def checks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The root of each check of an index against the filesystem."""
    made: list[str] = []
    verify = LinkIndex.verify

    def counted(self: LinkIndex) -> Bounded[LinkScanResult]:
        made.append(self.root)
        return verify(self)

    monkeypatch.setattr(LinkIndex, "verify", counted)
    return made


def _links(root: Path) -> set[str]:
    scan = link_index.link_scan_for(str(root))
    assert scan is not None and scan.complete
    return {Path(link).name for link in scan.value.links}


def test_one_request_checks_the_index_once(project: Path, checks: list[str]) -> None:
    with request_memo_scope():
        assert [_links(project) for _ in range(5)] == [{"first"}] * 5
    assert checks == [str(project)]


def test_the_next_request_sees_a_new_link(project: Path, checks: list[str]) -> None:
    with request_memo_scope():
        assert _links(project) == {"first"}
    (project / "a" / "second").symlink_to(project)
    with request_memo_scope():
        assert _links(project) == {"first", "second"}
    assert len(checks) == 2


def test_outside_a_request_every_question_checks(project: Path, checks: list[str]) -> None:
    _links(project)
    _links(project)
    assert len(checks) == 2


def test_an_index_that_appears_during_a_request_is_used(tmp_path: Path) -> None:
    """The answer "no index yet" is not kept: the build may finish before the next question."""
    link_index.reset_link_indexes()
    with request_memo_scope():
        assert link_index.link_scan_for(str(tmp_path)) is None
        link_index.wait_for_link_index(30.0)
        assert link_index.link_scan_for(str(tmp_path)) is not None
    link_index.reset_link_indexes()
