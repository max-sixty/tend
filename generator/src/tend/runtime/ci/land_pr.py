"""Hand a reviewed PR's landing to the completion of its CI.

Under `merge: yolo` with the review's CI wait off, no session waits ~an hour
for a head's CI to land it. Records on the commit carry the landing across
instead:

* ``intend <pr> <sha> <base>`` — the review that settled everything about a
  head, except its CI, records the head for landing: a ``tend/land/<pr>``
  status whose description names the base the review judged and the checks
  its CI policy skips. The head must be this bot's push or belong to another
  bot's PR (Dependabot, Renovate), which no author will land; ``intend``
  refuses any other head, and a PR that has since moved off that head or
  base. Commit metadata doesn't establish who pushed, so the bot's push is
  read from the head repository's activity log: its newest entry for the
  PR's branch must name this bot as ``actor`` and the head as ``after``. A
  ``branch_creation`` counts. Pushing sessions used to record their own
  pushes as a status, since only they knew who pushed, but a session that
  skipped the step (the push that opens a PR, most often) left a clean,
  green head waiting for a maintainer; the log records every push without
  the session's help. Any other pusher, or a head the log can't show
  (a private fork, a deleted head repository), leaves its landing with a
  maintainer. The record is itself a status, so creating it wakes ``check``
  too, and a check that finished between the review's read and the record
  is not missed.
* ``check <sha>`` — tend-land runs this, with no agent, each time something
  that reports on a commit finishes: any of the repository's workflows but
  Tend's own, a commit status, or another app's check suite, so whatever its
  gate waits on also wakes it. It decides only what is crisp: whether a PR
  at that commit holds a landing record for its head and base, and whether
  every check but the recorded skips finished green. Green with a record
  starts a short landing session, which makes the landing decision per
  `/tend-ci-runner:merge-pr` — holds, findings, approval and ownership are
  judgement, read there, not here. A red on a PR with no human author starts
  a session that continues its repair per `/tend-ci-runner:continue-pr`,
  record or not, as the review that waited used to. ``check`` marks that
  hand-off with a ``tend/land/repair`` status, so the next event on the same
  red head (another failed workflow, a late status) starts no second
  session, whichever event arrives first.

GitHub's native auto-merge is not used: it stays enabled across pushes by
anyone with write access, so it can land a head no review read. The landing
session merges with the recorded ``sha``, which GitHub refuses once the head
moves.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.parse
from typing import Any, Literal

from tend.runtime.ci import poll_pr_checks
from tend.runtime.shared import _common, bot_identity

REPAIR_CONTEXT = f"{poll_pr_checks.LAND_CONTEXT}/repair"
#: GitHub truncates a longer status description, which would lose the policy.
DESCRIPTION_LIMIT = 140
Decision = Literal["land", "red", "skip"]


def context(number: int | str) -> str:
    """The status context recording PR *number*'s landing.

    One per PR, so a commit that heads two PRs carries a separate record for
    each, and the review of one never lands the other.
    """
    return f"{poll_pr_checks.LAND_CONTEXT}/{number}"


def _standing(
    statuses: list[dict[str, Any]], name: str, bot: str
) -> dict[str, Any] | None:
    """The bot's standing success status of context *name*, newest first.

    GitHub serves statuses newest first, and the latest of a context is the
    one that stands, so a later status of the same context replaces it.
    """
    for status in statuses:
        if status.get("context") != name:
            continue
        if (
            status.get("state") == "success"
            and _common.actor_login(status.get("creator")) == bot
        ):
            return status
        return None
    return None


def record(
    statuses: list[dict[str, Any]], bot: str, number: int
) -> dict[str, Any] | None:
    """PR *number*'s landing record, with its ``base`` and ``skip``."""
    status = _standing(statuses, context(number), bot)
    if status is None:
        return None
    try:
        policy = json.loads(status.get("description") or "")
    except json.JSONDecodeError:
        return None
    if not isinstance(policy, dict) or not isinstance(policy.get("base"), str):
        return None
    skip = policy.get("skip", [])
    if not isinstance(skip, list) or not all(isinstance(n, str) for n in skip):
        return None
    return {**status, "base": policy["base"], "skip": frozenset(skip)}


def no_human_author(pr: dict[str, Any], bot: str) -> bool:
    """True for this bot's PR or another bot's (Dependabot, Renovate)."""
    user = pr.get("user")
    return _common.actor_login(user) == bot or (
        isinstance(user, dict) and user.get("type") == "Bot"
    )


def decide(
    *,
    pr: dict[str, Any],
    sha: str,
    bot: str,
    landing: dict[str, Any] | None,
    rollup: dict[str, list[str]] | None,
    repair_started: bool,
) -> tuple[Decision, str]:
    """Whether the commit's state starts PR *pr*'s landing or repair, or neither."""
    number = pr["number"]
    if pr["head"]["sha"] != sha:
        return "skip", f"#{number}: no longer at {sha}"
    if landing is not None and pr["base"]["ref"] != landing["base"]:
        landing = None  # retargeted since the review: the record no longer holds
    if rollup is None:
        return "skip", f"#{number}: no complete check rollup for {sha}"
    if rollup["failed"]:
        # A failed check is final, so it is handed on even while siblings
        # still run, once per head.
        failed = f"#{number}: red on {sha}: {', '.join(rollup['failed'])}"
        if no_human_author(pr, bot) and not repair_started:
            return "red", failed
        return "skip", failed
    if landing is None:
        return "skip", f"#{number}: no landing recorded for {sha} on its base"
    if rollup["pending"]:
        return "skip", f"#{number}: still running: {', '.join(rollup['pending'])}"
    if rollup["unverified"]:
        return "skip", (
            f"#{number}: settled without a result: {', '.join(rollup['unverified'])}"
        )
    return "land", f"#{number}: every check on {sha} settled green"


def _status(repo: str, sha: str, name: str, description: str) -> None:
    fields = [
        "-f",
        "state=success",
        "-f",
        f"context={name}",
        "-f",
        f"description={description}",
    ]
    run_id = os.environ.get("GITHUB_RUN_ID")
    if run_id:
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        fields += ["-f", f"target_url={server}/{repo}/actions/runs/{run_id}"]
    _common.gh("api", f"repos/{repo}/statuses/{sha}", "-X", "POST", *fields)


def pushed_by(repo: str, branch: str, sha: str, bot: str) -> bool:
    """Whether *bot* made the newest push to *branch* of *repo*, leaving *sha*.

    Read from the repository activity log, whose newest entry for a branch is
    the push that set its current head. A log GitHub won't serve (a private
    fork, a deleted repository) answers no.
    """
    ref = urllib.parse.quote(f"refs/heads/{branch}", safe="/")
    try:
        entries = _common.gh_json(
            "api", f"repos/{repo}/activity?ref={ref}&per_page=1", quiet=True
        )
    except subprocess.CalledProcessError:
        return False
    if not isinstance(entries, list) or not entries:
        return False
    newest = entries[0]
    return (
        isinstance(newest, dict)
        and _common.actor_login(newest.get("actor")) == bot
        and newest.get("after") == sha
    )


def _pushed_by_bot(view: dict[str, Any], sha: str, bot: str) -> bool:
    head_repo = (view.get("headRepository") or {}).get("nameWithOwner")
    return bool(head_repo) and pushed_by(head_repo, view["headRefName"], sha, bot)


def intend(pr: str, sha: str, base: str, *, skip: frozenset[str] = frozenset()) -> int:
    """Record that the review settled *sha* on *base* and it lands once green.

    Exit 3 records nothing and leaves the landing to a maintainer: the head
    isn't this bot's push on a PR with a human or this bot as author, the PR
    moved off *sha* or *base*, or *skip* doesn't fit the record.
    """
    repo = _common.repository()
    bot, _ = bot_identity.read()
    view = _common.gh_json(
        "pr",
        "view",
        pr,
        "--repo",
        repo,
        "--json",
        "headRefOid,state,baseRefName,author,headRefName,headRepository",
    )
    if (
        view["state"] != "OPEN"
        or view["headRefOid"] != sha
        or view["baseRefName"] != base
    ):
        print(
            f"PR #{pr} is no longer open at {sha} on {base}; no landing recorded",
            file=sys.stderr,
        )
        return 3
    if not view["author"]["is_bot"] and not _pushed_by_bot(view, sha, bot):
        print(
            f"the activity log doesn't show this bot pushing {sha} as the head "
            f"of PR #{pr}; its landing stays with a maintainer",
            file=sys.stderr,
        )
        return 3
    description = json.dumps(
        {"base": base, "skip": sorted(skip)}, separators=(",", ":")
    )
    if len(description) > DESCRIPTION_LIMIT:
        print(
            "the skipped checks don't fit in a landing record; "
            "its landing stays with a maintainer",
            file=sys.stderr,
        )
        return 3
    _status(repo, sha, context(pr), description)
    print(
        f"landing recorded on {sha}: tend-land starts the landing of PR #{pr} "
        "once every check is green"
    )
    return 0


def check(sha: str) -> int:
    """Name every PR at *sha* whose landing or repair its state now starts."""
    repo = os.environ["GITHUB_REPOSITORY"]
    bot, _ = bot_identity.read()
    pulls = [
        pr
        for pr in _common.gh_paginated(f"repos/{repo}/pulls?state=open&per_page=100")
        if pr["head"]["sha"] == sha
    ]
    started: dict[str, list[int]] = {"land": [], "red": []}
    statuses = (
        _common.gh_paginated(f"repos/{repo}/commits/{sha}/statuses") if pulls else []
    )
    repair_started = _standing(statuses, REPAIR_CONTEXT, bot) is not None
    for pr in pulls:
        landing = record(statuses, bot, pr["number"])
        rollup = poll_pr_checks.fetch_rollup(
            repo=repo,
            sha=sha,
            run_id="",
            workflow="",
            skip=landing["skip"] if landing else frozenset(),
            allow_filtered_empty=True,
        )
        decision, reason = decide(
            pr=pr,
            sha=sha,
            bot=bot,
            landing=landing,
            rollup=rollup,
            repair_started=repair_started,
        )
        print(f"{decision}: {reason}")
        if decision != "skip":
            started[decision].append(pr["number"])
    if started["red"]:
        _status(repo, sha, REPAIR_CONTEXT, "Red; repair started")
    if not pulls:
        print(f"no open PR at {sha}")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        # Every eligible PR, for the workflow's per-PR matrix.
        with open(output, "a", encoding="utf-8") as handle:
            handle.writelines(
                f"{key}_prs={json.dumps(numbers)}\n" for key, numbers in started.items()
            )
    return 0
