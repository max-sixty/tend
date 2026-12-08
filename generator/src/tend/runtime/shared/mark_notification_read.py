"""Mark the notification thread for the triggering event read.

The scheduled ``tend-notifications`` poll otherwise burns tokens rediscovering
work this run already did. Shared verbatim by both harness actions, which gate
the step on a successful run (``if: success()``).

Decisions this encodes:

- A thread whose ``updated_at`` predates this run's start is marked. The
  comparison is made here rather than through the API's ``before`` filter,
  which has returned threads bumped after the cutoff. Every page of the
  repository's unread threads is read, since a busy inbox outgrows the first.
- A thread updated since the run started is marked only when every action on
  the subject since then was the configured bot's own — usually the reply or
  review this run posted. Activity by anyone else that arrived mid-run is what
  the next workflow run has to see, so it stays unread; so does an open PR
  the bot authored, whose unfinished work the poll hands to a session, and a
  PR whose live head is neither the event's head nor one this run reviewed.
  Commit dates can't say when a commit was pushed, so the head comparison is
  what tells a mid-run push apart. Anything this can't read leaves the thread
  unread.
- Without ``run_started_at`` that comparison cannot be made, and marking
  unconditionally would swallow exactly the mid-run activity the guard exists
  to preserve — so a failed or absent timestamp skips this cycle and leaves
  the thread to the scheduled poll.
- The agent run already succeeded, so nothing here may fail the step: a
  transient API error warns and returns 0.
- ``issue_comment`` fires for both issues and PR conversation comments, but a
  PR notification's ``subject.url`` always names ``/pulls/N``; the issue's
  ``pull_request`` field is what tells the two apart.
- Review events reach tend-mention re-posted by tend-mention-relay as
  ``repository_dispatch``, whose ``client_payload.pr`` names the PR.
- A ``tend-triage`` matrix job supplies its issue in ``TEND_ISSUE_NUMBER``;
  a scheduled workflow's manual run names none.

Inputs (env): ``GITHUB_EVENT_NAME``, ``GITHUB_EVENT_PATH``,
``GITHUB_REPOSITORY``, ``GITHUB_RUN_ID`` (from Actions), plus the bot's
``GITHUB_TOKEN``, which reaches ``gh`` through the environment.
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta
from typing import Any

from tend.runtime.shared import _common, bot_identity, subject_activity

#: How far before ``run_started_at`` activity still counts as mid-run, for
#: clock skew between the two GitHub timestamps.
CUSHION = timedelta(seconds=5)


def subject_url(repo: str) -> str | None:
    """The notification ``subject.url`` for the triggering event.

    ``None`` for an event that names no single issue or PR, which is nothing
    to mark read — and equally for one that should name a number but does not,
    since this step runs only after the agent already succeeded and a payload
    shape it cannot read must not turn that green run red.
    """
    number = _common.subject_number()
    if number is None:
        return None
    event_name = os.environ["GITHUB_EVENT_NAME"]
    on_an_issue = event_name in ("issues", "workflow_dispatch") or (
        event_name == "issue_comment"
        and not _common.dig(_common.event_payload(), "issue", "pull_request")
    )
    kind = "issues" if on_an_issue else "pulls"
    return f"https://api.github.com/repos/{repo}/{kind}/{number}"


def threads_to_mark(
    notifications: list[Any], url: str, run_started_at: str
) -> tuple[list[str], list[str]]:
    """The ids of the threads for *url*, split by the run's start.

    The first list was last touched before the run started; the second since.
    Both timestamps are ISO-8601 in UTC, so comparing them as strings orders
    them chronologically. A thread carrying no stamp is in neither: its age is
    unknown, and marking it could swallow the mid-run activity this guards.
    """
    settled: list[str] = []
    touched: list[str] = []
    for notification in notifications:
        if not (
            isinstance(notification, dict)
            and _common.dig(notification, "subject", "url") == url
            and notification.get("id") is not None
            and isinstance(notification.get("updated_at"), str)
        ):
            continue
        before = notification["updated_at"] < run_started_at
        (settled if before else touched).append(str(notification["id"]))
    return settled, touched


def only_the_bot_since(
    activity: subject_activity.Activity, bot: str, run_started_at: str
) -> bool:
    """Whether everything on the subject since the run started was *bot*'s.

    See the module docstring for the PR conditions.
    """
    started = datetime.fromisoformat(run_started_at)
    since = (started - CUSHION).strftime("%Y-%m-%dT%H:%M:%SZ")
    if activity.by_others(bot, since):
        return False
    if not activity.is_pull:
        return True
    if activity.state == "OPEN" and activity.author == bot:
        return False
    seen = {_common.subject_sha()} | {
        entry.commit
        for entry in activity.entries
        if entry.login == bot and entry.kind == "review" and entry.at >= since
    }
    return activity.head is not None and activity.head in seen


def _quiet(repo: str, url: str, run_started_at: str) -> bool:
    """:func:`only_the_bot_since` for *url*, ``False`` on any failed read."""
    try:
        bot, _ = bot_identity.read()
        activity = subject_activity.read(repo, int(url.rpartition("/")[2]))
        return only_the_bot_since(activity, bot, run_started_at)
    except subject_activity.UNREADABLE:
        return False


def main() -> int:
    env = _common.require_env(
        "GITHUB_EVENT_NAME",
        "GITHUB_EVENT_PATH",
        "GITHUB_REPOSITORY",
        "GITHUB_RUN_ID",
    )
    repo = env["GITHUB_REPOSITORY"]

    url = subject_url(repo)
    if url is None:
        return 0

    run_id = env["GITHUB_RUN_ID"]
    try:
        run = _common.gh_json("api", f"repos/{repo}/actions/runs/{run_id}")
    except _common.GH_READ_FAILED:
        run = None
    run_started_at = run.get("run_started_at") if isinstance(run, dict) else None
    if not isinstance(run_started_at, str) or not run_started_at:
        _common.annotate(
            "warning",
            "Could not read run_started_at; leaving notification unread (non-fatal)",
        )
        return 0

    # An unreachable API, or a 200 carrying HTML or an error object rather than
    # the inbox, is the same non-fatal outcome: warn and leave the thread.
    try:
        notifications = _common.gh_paginated(f"repos/{repo}/notifications?per_page=50")
    except _common.GH_READ_FAILED:
        _common.annotate("warning", "Failed to mark notification as read (non-fatal)")
        return 0

    settled, touched = threads_to_mark(notifications, url, run_started_at)
    if touched and _quiet(repo, url, run_started_at):
        settled += touched
    for thread_id in settled:
        try:
            _common.gh("api", f"notifications/threads/{thread_id}", "-X", "PATCH")
        except subprocess.CalledProcessError:
            continue
    return 0
