"""Decide whether the notifications workflow has work for an agent."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from typing import Any

from tend.runtime.ci import active_subject_runs
from tend.runtime.shared import _common, subject_activity

GRAPHQL_QUERY = """
query($q: String!) {
  search(query: $q, type: ISSUE, first: 100) {
    nodes { ... on PullRequest {
      mergeable headRefOid
      comments(last: 100) { nodes { author { login } body } }
    } }
  }
}
"""


def _output(name: str, value: str | int) -> None:
    _common.set_output(name, str(value))


def _notifications(cutoff: str) -> list[Any]:
    try:
        return _common.gh_paginated(f"notifications?before={cutoff}", quiet=True)
    except _common.GH_READ_FAILED:
        print("::warning::notifications fetch failed; queue left for the next cycle")
        return []


def _subject(notification: object, repo: str) -> tuple[str, str, int] | None:
    """The API URL, snapshot title, and number of a same-repository issue or PR."""
    if not isinstance(notification, dict):
        return None
    if (notification.get("repository") or {}).get("full_name") != repo:
        return None
    subject = notification.get("subject") or {}
    url = str(subject.get("url") or "")
    head, _, tail = url.rpartition("/")
    if not tail.isdigit() or head.rpartition("/")[2] not in ("issues", "pulls"):
        return None
    return url, str(subject.get("title") or ""), int(tail)


def _unowned(repo: str, notifications: list[Any], now: datetime) -> list[Any]:
    """The notifications no dedicated Tend run still holds.

    A session defers a subject that `active-subject-runs` lists, so booting one
    for it while a long review or triage runs only pays for that deferral. The
    session's check stays the authority: an unreadable runs listing, or a
    subject this can't match, counts as work.
    """
    subjects = [_subject(notification, repo) for notification in notifications]
    if not any(subjects):
        return notifications
    try:
        runs = active_subject_runs.fetch_active_runs(repo)
        job_subjects = active_subject_runs.fetch_job_subjects(repo, runs)
    except (*_common.GH_READ_FAILED, KeyError, TypeError, ValueError):
        print("::warning::active run listing failed; counting every notification")
        return notifications
    own_run_id = int(os.environ.get("GITHUB_RUN_ID") or 0)

    def held(url: str, title: str, number: int) -> bool:
        def owned(subject_title: str) -> bool:
            return bool(
                active_subject_runs.subject_runs(
                    runs,
                    subject_title=subject_title,
                    own_run_id=own_run_id,
                    now=now,
                    job_subjects=job_subjects,
                    subject_number=number,
                )
            )

        if not owned(title):
            return False
        # The snapshot title can be stale, and the session matches the live
        # one; an unreadable subject leaves the decision to the session.
        try:
            live = _common.gh_json("api", url)["title"]
        except (*_common.GH_READ_FAILED, KeyError, TypeError):
            return False
        return owned(str(live))

    return [
        notification
        for notification, subject in zip(notifications, subjects, strict=True)
        if subject is None or not held(*subject)
    ]


def closed_without_reply(
    activity: subject_activity.Activity, bot: str, reason: object
) -> bool:
    """Whether a closed subject was left with nothing after the bot's last word.

    A subject the bot opened or acted on qualifies when no one else commented,
    reviewed or edited after the bot's last action: a silent merge or close. A
    subject the bot never acted on qualifies only through a plain subscription
    and only when no one but its author's opening post is on it. Timeline
    events don't count here; reopening makes the subject open again.
    """
    if activity.state not in ("CLOSED", "MERGED"):
        return False
    last = activity.bot_last_action(bot)
    if last is None:
        return reason == "subscribed" and not activity.by_others(bot, "", events=False)
    return not activity.by_others(bot, last, events=False)


def _settled(repo: str, bot: str | None, notifications: list[Any]) -> int:
    """Mark closed subjects with nothing after the bot's last word read.

    Returns how many notifications remain work. A subject this can't read, an
    open one, another repository's, and a thread whose mark fails all count.
    """
    if bot is None:
        return len(notifications)
    remaining = 0
    for notification in notifications:
        subject = _subject(notification, repo)
        try:
            if subject is None or not closed_without_reply(
                subject_activity.read(repo, subject[2]), bot, notification.get("reason")
            ):
                remaining += 1
                continue
            _common.gh(
                "api",
                f"notifications/threads/{notification['id']}",
                "-X",
                "PATCH",
                "--silent",
                quiet=True,
            )
        except subject_activity.UNREADABLE:
            remaining += 1
            continue
        print(
            f"Marked {subject[0]} read: closed with nothing after the bot's last action"
        )
    return remaining


def _is_deferred(pr: dict[str, Any], bot: str) -> bool:
    marker = f"<!-- tend-conflict-deferred head={pr.get('headRefOid', '')} -->"
    comments = pr.get("comments")
    nodes = comments.get("nodes", []) if isinstance(comments, dict) else []
    return any(
        _common.actor_login(comment.get("author")) == bot
        and str(comment.get("body") or "").rstrip().split("\n")[-1] == marker
        for comment in nodes
        if isinstance(comment, dict)
    )


def _bot() -> str | None:
    try:
        bot = _common.gh("api", "user", "--jq", ".login", quiet=True).strip()
    except subprocess.CalledProcessError:
        bot = ""
    if not bot:
        print("::warning::could not read the bot's login; retrying next cycle")
        return None
    return bot


def _conflicts(repo: str, bot: str | None) -> int:
    try:
        if bot is None:
            raise ValueError("authenticated GitHub login was unreadable")
        response = _common.gh_json(
            "api",
            "graphql",
            "-f",
            f"query={GRAPHQL_QUERY}",
            "-f",
            f"q=repo:{repo} author:{bot} is:pr is:open",
            quiet=True,
        )
        nodes = response["data"]["search"]["nodes"]
        if not isinstance(nodes, list):
            raise TypeError("GraphQL search nodes were not an array")
        # `mergeable` is computed lazily: the first read after the base branch
        # moves returns `UNKNOWN` and enqueues the computation, so counting
        # anything but a settled `CONFLICTING` boots a session after every merge
        # into the default branch. A conflict behind an `UNKNOWN` is counted on
        # the next poll, which reads the value this one enqueued; the resolver
        # test-merges locally either way.
        return sum(
            pr.get("mergeable") == "CONFLICTING" and not _is_deferred(pr, bot)
            for pr in nodes
            if isinstance(pr, dict)
        )
    except (
        json.JSONDecodeError,
        KeyError,
        subprocess.CalledProcessError,
        TypeError,
        ValueError,
    ):
        print("::warning::bot PR conflict scan failed; retrying next cycle")
        return 0


#: How old a notification must be before this poll takes it. The event run a
#: notification started usually finishes, and marks it read, within this, so a
#: poll doesn't boot a session only to find that run still holds its subject.
GRACE = timedelta(minutes=10)


def main(*, now: datetime | None = None) -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    now = now or datetime.now(UTC)
    cutoff = (now - GRACE).strftime("%Y-%m-%dT%H:%M:%SZ")
    _output("cutoff", cutoff)

    try:
        _common.gh(
            "api",
            f"repos/{repo}/subscription",
            "-X",
            "PUT",
            "-F",
            "subscribed=true",
            "-F",
            "ignored=false",
            "--silent",
            quiet=True,
        )
    except subprocess.CalledProcessError:
        print("::warning::could not enable repository watching; retrying next cycle")

    notifications = _notifications(cutoff)
    bot = _bot()
    unowned = _unowned(repo, notifications, now) if notifications else []
    if owned := len(notifications) - len(unowned):
        print(f"{owned} notification(s) held by a running Tend workflow")
    count = _settled(repo, bot, unowned)
    _output("count", count)
    conflict_count = _conflicts(repo, bot)
    _output("conflict_count", conflict_count)

    if count == 0 and conflict_count == 0:
        print("No notification or conflict work — skipping")
    else:
        if count:
            print(f"{count} notification task(s) — proceeding")
        if conflict_count:
            print(f"{conflict_count} possible conflicted bot PR(s) — proceeding")
    return 0
