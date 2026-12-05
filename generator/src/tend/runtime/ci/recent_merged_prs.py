"""List pull requests merged over the past seven days.

Used by ``/tend-ci-runner:weekly`` to select recent fixes and multi-round
reviews for its failure-mechanism sweep.

Why GraphQL search with ``totalCount`` fields rather than ``gh pr list``:

- ``gh pr list --json reviews,commits`` traverses nested commit authors and
  exceeds GitHub's 500,000-node GraphQL limit at ``--limit 100``.
- A fixed ``--limit 100`` drops most of a busy week on high-throughput repos.
- ``closingIssuesReferences`` inside a 100-node search page times out with HTTP
  502 on busy repos, so this census sticks to scalar counts and labels.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from typing import Any

from tend.runtime.shared import _common

WINDOW = timedelta(days=7)
SEARCH_LIMIT = 1000

QUERY = """
query($q: String!, $endCursor: String) {
  search(query: $q, type: ISSUE, first: 100, after: $endCursor) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes {
      ... on PullRequest {
        number
        title
        mergedAt
        author { login }
        labels(first: 10) { nodes { name } }
        reviews { totalCount }
        reviewThreads { totalCount }
        commits { totalCount }
      }
    }
  }
}
"""


def collect(pages: list[dict[str, Any]], *, since: str) -> dict[str, Any]:
    """Flatten paginated GraphQL search pages, ordered by review activity."""
    total_count = int(pages[0]["data"]["search"]["issueCount"]) if pages else 0
    by_number: dict[int, dict[str, Any]] = {}
    for page in pages:
        for node in page["data"]["search"]["nodes"]:
            if not node:
                continue
            number = int(node["number"])
            by_number[number] = {
                "number": number,
                "title": node["title"],
                "merged_at": node["mergedAt"],
                "author": _common.actor_login(node.get("author")),
                "labels": [label["name"] for label in node["labels"]["nodes"]],
                "reviews": int(node["reviews"]["totalCount"]),
                "review_threads": int(node["reviewThreads"]["totalCount"]),
                "commits": int(node["commits"]["totalCount"]),
            }

    pull_requests = sorted(
        by_number.values(),
        key=lambda pr: (
            pr["review_threads"],
            pr["reviews"],
            pr["commits"],
            pr["merged_at"],
            pr["number"],
        ),
        reverse=True,
    )
    return {
        "since": since,
        "total_count": total_count,
        "truncated": total_count > SEARCH_LIMIT,
        "pull_requests": pull_requests,
    }


def main(*, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    repo = _common.repository()
    since = (now - WINDOW).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    query = f"repo:{repo} is:pr is:merged merged:>={since}"
    pages = _common.gh_pages(
        "graphql",
        "-f",
        f"query={QUERY}",
        "-f",
        f"q={query}",
    )
    report = collect(pages, since=since)
    if report["truncated"]:
        print(
            f"WARNING: GitHub search matched {report['total_count']} merged PRs "
            f"since {since} (limit {SEARCH_LIMIT}); only "
            f"{len(report['pull_requests'])} were returned, so some PRs in the "
            "window are missing.",
            file=sys.stderr,
        )
    _common.dump(report)
    return 0
