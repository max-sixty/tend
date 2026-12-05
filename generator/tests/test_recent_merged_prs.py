"""Tests for tend.runtime.ci.recent_merged_prs.

The weekly failure-mechanism sweep uses this census to select recent fixes and
multi-round reviews across low- and high-volume repositories. It must paginate
beyond 100 PRs, order PRs by review activity so busy repos surface multi-round
reviews at the top, and surface GitHub Search's 1,000-result truncation.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tend.runtime.ci import recent_merged_prs

from tests import GH_PREAMBLE, fake_bin, runtime_command, tool_path

# Fixed clock: 2026-12-06T09:17:00Z.
NOW = datetime(2026, 12, 6, 9, 17, 0, tzinfo=UTC)

FAKE_GH = (
    GH_PREAMBLE
    + r"""case "$1 $2" in
  "api --paginate")
    emit "$(cat "$SEARCH_PAGES")"
    ;;
  *)
    exit 1
    ;;
esac
"""
)


def _pr(
    number: int,
    *,
    merged_at: str,
    title: str | None = None,
    author: str | None = "maintainer",
    labels: tuple[str, ...] = (),
    reviews: int = 1,
    threads: int = 0,
    commits: int = 1,
) -> dict:
    return {
        "number": number,
        "title": title or f"PR {number}",
        "mergedAt": merged_at,
        "author": None if author is None else {"login": author},
        "labels": {"nodes": [{"name": label} for label in labels]},
        "reviews": {"totalCount": reviews},
        "reviewThreads": {"totalCount": threads},
        "commits": {"totalCount": commits},
    }


def _page(nodes: list[dict], *, issue_count: int, more: bool = False) -> dict:
    return {
        "data": {
            "search": {
                "issueCount": issue_count,
                "pageInfo": {"hasNextPage": more, "endCursor": "c"},
                "nodes": nodes,
            }
        }
    }


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bindir = fake_bin(tmp_path, gh=FAKE_GH)
    (tmp_path / "pages.json").write_text(json.dumps(_page([], issue_count=0)))
    return {
        "PATH": tool_path(bindir),
        "GH_CALLS": str(tmp_path / "gh-calls.log"),
        "SEARCH_PAGES": str(tmp_path / "pages.json"),
        "GITHUB_REPOSITORY": "owner/repo",
    }


def _pages(env: dict[str, str], *pages: dict) -> None:
    Path(env["SEARCH_PAGES"]).write_text("".join(json.dumps(page) for page in pages))


def test_collects_paginated_merged_prs_ordered_by_review_activity(
    env: dict[str, str],
) -> None:
    """Multi-page GraphQL results deduplicate, handle deleted authors and empty
    nodes, and order PRs by review activity through the runtime CLI."""
    _pages(
        env,
        _page(
            [
                _pr(
                    12,
                    merged_at="2026-12-05T12:00:00Z",
                    title="Move callers onto canonical helper",
                    author=None,
                    reviews=2,
                    threads=1,
                    commits=2,
                ),
                {},
            ],
            issue_count=3,
            more=True,
        ),
        _page(
            [
                _pr(
                    12,
                    merged_at="2026-12-05T12:00:00Z",
                    title="Move callers onto canonical helper",
                    author=None,
                    reviews=2,
                    threads=1,
                    commits=2,
                ),
                _pr(
                    10,
                    merged_at="2026-12-03T10:00:00Z",
                    title="fix: guard sibling selector",
                    labels=("bug",),
                    reviews=4,
                    threads=3,
                    commits=5,
                ),
                _pr(
                    15,
                    merged_at="2026-12-06T08:00:00Z",
                    title="docs: update readme",
                    reviews=1,
                    threads=0,
                    commits=1,
                ),
            ],
            issue_count=3,
            more=False,
        ),
    )

    result = subprocess.run(
        runtime_command("recent-merged-prs"),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "WARNING" not in result.stderr
    payload = json.loads(result.stdout)
    assert payload["total_count"] == 3
    assert payload["truncated"] is False
    assert payload["pull_requests"] == [
        {
            "number": 10,
            "title": "fix: guard sibling selector",
            "merged_at": "2026-12-03T10:00:00Z",
            "author": "maintainer",
            "labels": ["bug"],
            "reviews": 4,
            "review_threads": 3,
            "commits": 5,
        },
        {
            "number": 12,
            "title": "Move callers onto canonical helper",
            "merged_at": "2026-12-05T12:00:00Z",
            "author": "",
            "labels": [],
            "reviews": 2,
            "review_threads": 1,
            "commits": 2,
        },
        {
            "number": 15,
            "title": "docs: update readme",
            "merged_at": "2026-12-06T08:00:00Z",
            "author": "maintainer",
            "labels": [],
            "reviews": 1,
            "review_threads": 0,
            "commits": 1,
        },
    ]


def test_queries_7_day_window_and_warns_on_search_truncation(
    env: dict[str, str],
) -> None:
    _pages(
        env,
        _page(
            [_pr(1, merged_at="2026-12-05T00:00:00Z")],
            issue_count=1250,
            more=False,
        ),
    )

    stdout, stderr = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(os, "environ", env.copy())
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            returncode = recent_merged_prs.main(now=NOW)

    assert returncode == 0
    assert "WARNING: GitHub search matched 1250 merged PRs" in stderr.getvalue()
    payload = json.loads(stdout.getvalue())
    assert payload["since"] == "2026-11-29T09:17:00Z"
    assert payload["total_count"] == 1250
    assert payload["truncated"] is True
    calls = Path(env["GH_CALLS"]).read_text()
    assert "q=repo:owner/repo is:pr is:merged merged:>=2026-11-29T09:17:00Z" in calls
