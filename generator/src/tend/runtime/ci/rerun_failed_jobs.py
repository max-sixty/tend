"""Rerun one workflow run's failed jobs and report the new conclusions."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from tend.runtime.shared import _common


def _run_attempt(path: str) -> int:
    return int(_common.gh_json("api", path)["run_attempt"])


def _job(path: str, job_id: int) -> dict[str, Any]:
    return _common.gh_json("api", f"{path.rsplit('/runs/', 1)[0]}/jobs/{job_id}")


# Events whose runs belong to a PR, so a workflow's concurrency can follow it.
_PR_EVENTS = frozenset({"pull_request", "pull_request_target"})


def _superseding_prs(repo: str, run: dict[str, Any]) -> list[tuple[int, str]]:
    """Open PRs of a PR-triggered *run*'s branch whose head has moved off the
    run's commit.

    Rerunning such a run joins the PR's concurrency group, where a
    `cancel-in-progress` workflow cancels the current head's run. A run from
    any other event (a manual `workflow_dispatch`, a push) is not in that group
    and reruns even when an open PR shares its branch. The PRs are looked up by
    head branch rather than read from the run's `pull_requests`, which GitHub
    leaves empty when the head lives in a fork.
    """
    head_repo = run.get("head_repository")
    if run.get("event") not in _PR_EVENTS or not head_repo:
        return []
    head = quote(f"{head_repo['owner']['login']}:{run['head_branch']}", safe=":/")
    pulls = _common.gh_paginated(
        f"repos/{repo}/pulls?head={head}&state=open&per_page=100"
    )
    return [
        (int(pr["number"]), pr["head"]["sha"])
        for pr in pulls
        if pr["head"]["sha"] != run["head_sha"]
    ]


def main(run_id: str, *, sleep: Callable[[float], None] = time.sleep) -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    run_api = f"repos/{repo}/actions/runs/{run_id}"
    run = _common.gh_json("api", run_api)
    # Checked at the moment of the rerun: a head can move while the session
    # waits on the run it later decides to rerun.
    moved = _superseding_prs(repo, run)
    if moved:
        for number, head in moved:
            print(
                f"run {run_id} is on {run['head_sha']}, but PR #{number}'s head "
                f"is now {head} — superseded; not rerun. The current head's run "
                "is the one to watch."
            )
        return 3
    base_attempt = int(run["run_attempt"])
    _common.gh("run", "rerun", run_id, "--failed", "--repo", repo)

    attempt = base_attempt
    for _ in range(6):
        sleep(5)
        attempt = _run_attempt(run_api)
        if attempt > base_attempt:
            break
    if attempt <= base_attempt:
        print(
            f"no new attempt surfaced after the rerun (still attempt {attempt}) "
            "— the rerun did not take; UNVERIFIED"
        )
        return 1

    # `filter=latest` lists every job in the run, the ones the rerun left alone
    # too, so on a wide matrix a re-run job can sit past the first page.
    pages = _common.gh_pages(f"{run_api}/jobs?filter=latest&per_page=100")
    job_ids = [
        int(job["id"])
        for page in pages
        for job in page["jobs"]
        if int(job["run_attempt"]) == attempt
    ]
    if not job_ids:
        print(f"attempt {attempt} exists but lists no jobs yet — UNVERIFIED")
        return 1

    # No time bound: the jobs end by their own timeouts, or the session's ends
    # the wait.
    while True:
        jobs = [_job(run_api, job_id) for job_id in job_ids]
        if all(job["status"] == "completed" for job in jobs):
            for job in jobs:
                print(f"{job.get('conclusion') or ''}\t{job['name']}")
            return 0
        sleep(60)
