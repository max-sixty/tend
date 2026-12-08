"""Read who did what on an issue or PR, for deciding no session needs it.

Both notification steps ask the same question of a subject: has anyone but the
configured bot done something on it since a given moment? ``mark-notification-read``
asks it of the run's own window, ``notifications-check`` of the time since the
bot's last action on a closed subject.

Decisions this encodes:

- One GraphQL read covers the conversation comments, reviews, inline review
  thread comments, edits, and the timeline events a person acts through. The
  REST issue timeline omits inline review replies, so it can't answer this.
- A review with an empty body is the container for its inline comments, which
  are read on their own, so it is not someone else's activity. It is still an
  action by its author: the bot's standard approval has an empty body, and it
  is the bot's last word and records the head it reviewed.
- An edit counts as activity by the editor at the edit time: a person can
  change a request by editing it as well as by replying.
- Each connection reads its newest 100 entries. One with older entries left
  over raises :class:`Truncated`, so a caller that can't see every entry
  leaves the thread for a session rather than deciding on part of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tend.runtime.shared import _common


class Truncated(_common.UnexpectedShape):
    """A connection had more entries than one read returns."""


#: What a :func:`read` can fail with. A caller that can't read the subject
#: treats its notification as work.
UNREADABLE = (*_common.GH_READ_FAILED, KeyError, TypeError, ValueError)

_EDITED = "lastEditedAt editor { login }"
_COMMENTS = f"""
  pageInfo {{ hasPreviousPage }}
  nodes {{ author {{ login }} createdAt {_EDITED} }}
"""
_ISSUE_EVENTS = """
    __typename
    ... on ReopenedEvent { createdAt actor { login } }
    ... on AssignedEvent { createdAt actor { login } }
"""
# A fragment on a type outside a union is a validation error, so the PR-only
# events are spread only in the PR's timeline.
_PULL_EVENTS = f"""{_ISSUE_EVENTS}
    ... on ReviewRequestedEvent {{ createdAt actor {{ login }} }}
    ... on ReviewDismissedEvent {{ createdAt actor {{ login }} dismissalMessage }}
"""
QUERY = f"""
query($owner: String!, $name: String!, $number: Int!) {{
  repository(owner: $owner, name: $name) {{
    issueOrPullRequest(number: $number) {{
      __typename
      ... on Issue {{
        state createdAt author {{ login }} {_EDITED}
        comments(last: 100) {{ {_COMMENTS} }}
        timelineItems(last: 100, itemTypes: [REOPENED_EVENT, ASSIGNED_EVENT]) {{
          pageInfo {{ hasPreviousPage }}
          nodes {{ {_ISSUE_EVENTS} }}
        }}
      }}
      ... on PullRequest {{
        state createdAt author {{ login }} {_EDITED} headRefOid
        comments(last: 100) {{ {_COMMENTS} }}
        reviews(last: 100) {{
          pageInfo {{ hasPreviousPage }}
          nodes {{ author {{ login }} body submittedAt {_EDITED} commit {{ oid }} }}
        }}
        reviewThreads(last: 100) {{
          pageInfo {{ hasPreviousPage }}
          nodes {{ comments(last: 100) {{ {_COMMENTS} }} }}
        }}
        timelineItems(
          last: 100,
          itemTypes: [REOPENED_EVENT, ASSIGNED_EVENT, REVIEW_REQUESTED_EVENT,
                      REVIEW_DISMISSED_EVENT]
        ) {{
          pageInfo {{ hasPreviousPage }}
          nodes {{ {_PULL_EVENTS} }}
        }}
      }}
    }}
  }}
}}
"""


@dataclass(frozen=True)
class Entry:
    """One thing someone did on the subject.

    *kind* is ``comment`` (conversation or inline), ``review``, ``edit``, or
    ``event`` (a timeline event a person acts through). *commit* is the
    reviewed head, on a review. *silent* marks a review with an empty body,
    which :meth:`Activity.by_others` doesn't count.
    """

    at: str
    login: str
    kind: str
    commit: str | None = None
    silent: bool = False


@dataclass(frozen=True)
class Activity:
    is_pull: bool
    state: str
    author: str
    created_at: str
    head: str | None
    entries: tuple[Entry, ...]

    def by_others(self, bot: str, since: str, *, events: bool = True) -> bool:
        """Whether anyone but *bot* acted at or after *since*.

        Timestamps are ISO-8601 in UTC, so string order is time order.
        """
        return any(
            entry.login != bot
            and not entry.silent
            and entry.at >= since
            and (events or entry.kind != "event")
            for entry in self.entries
        )

    def bot_last_action(self, bot: str) -> str | None:
        """When *bot* last wrote on the subject, opening it included."""
        times = [entry.at for entry in self.entries if entry.login == bot]
        if self.author == bot:
            times.append(self.created_at)
        return max(times, default=None)


def _nodes(connection: Any) -> list[dict[str, Any]]:
    if connection["pageInfo"]["hasPreviousPage"]:
        raise Truncated("a connection holds more than 100 entries")
    return [node for node in connection["nodes"] if isinstance(node, dict)]


def _edit(node: dict[str, Any]) -> list[Entry]:
    at = node.get("lastEditedAt")
    if not at:
        return []
    return [Entry(at, _common.actor_login(node.get("editor")), "edit")]


def _comments(connection: Any) -> list[Entry]:
    entries = []
    for node in _nodes(connection):
        login = _common.actor_login(node.get("author"))
        entries += [Entry(node["createdAt"], login, "comment"), *_edit(node)]
    return entries


def _entries(subject: dict[str, Any]) -> list[Entry]:
    entries = [*_edit(subject), *_comments(subject["comments"])]
    for node in _nodes(subject["timelineItems"]):
        if node["__typename"] == "ReviewDismissedEvent" and not node.get(
            "dismissalMessage"
        ):
            continue
        login = _common.actor_login(node.get("actor"))
        entries.append(Entry(node["createdAt"], login, "event"))
    if subject["__typename"] != "PullRequest":
        return entries
    for node in _nodes(subject["reviews"]):
        # A pending review has no submission time and is visible only to its
        # author.
        if node.get("submittedAt"):
            login = _common.actor_login(node.get("author"))
            commit = (node.get("commit") or {}).get("oid")
            silent = not str(node.get("body") or "").strip()
            entries.append(Entry(node["submittedAt"], login, "review", commit, silent))
        entries += _edit(node)
    for thread in _nodes(subject["reviewThreads"]):
        entries += _comments(thread["comments"])
    return entries


def read(repo: str, number: int) -> Activity:
    """Read issue or PR *number* of *repo*; raises one of :data:`UNREADABLE`."""
    owner, _, name = repo.partition("/")
    response = _common.gh_json(
        "api",
        "graphql",
        "-f",
        f"query={QUERY}",
        "-f",
        f"owner={owner}",
        "-f",
        f"name={name}",
        "-F",
        f"number={number}",
        quiet=True,
    )
    if response.get("errors"):
        raise _common.UnexpectedShape(f"GraphQL errors: {response['errors']}")
    subject = response["data"]["repository"]["issueOrPullRequest"]
    if not isinstance(subject, dict):
        raise _common.UnexpectedShape(f"{repo}#{number} is not an issue or PR")
    return Activity(
        is_pull=subject["__typename"] == "PullRequest",
        state=subject["state"],
        author=_common.actor_login(subject.get("author")),
        created_at=subject["createdAt"],
        head=subject.get("headRefOid"),
        entries=tuple(_entries(subject)),
    )
