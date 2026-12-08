"""`notifications-check` marks closed subjects with nothing after the bot's last word.

The poll's broader behavior is tested in `generator/tests/test_shared_steps.py`
against a shell `gh`; these drive the closed-subject rule through `fake_gh`.
"""

from __future__ import annotations

import pytest
from tend.runtime.shared import notifications_check

from _fakes import FakeGh, graphql_subject

REPO = "owner/repo"
BOT = "tend-bot"
BOT_ACTED = "2026-01-02T10:00:00Z"
LATER = "2026-01-02T11:00:00Z"
EARLIER = "2026-01-02T09:00:00Z"


def _notification(
    kind: str = "pulls", reason: str = "author", repo: str = REPO
) -> dict[str, object]:
    return {
        "id": "999",
        "reason": reason,
        "repository": {"full_name": repo},
        "subject": {
            "url": f"https://api.github.com/repos/{repo}/{kind}/4",
            "title": "t",
        },
    }


def _settle(
    fake_gh: FakeGh, subject: object, notification: dict, patch: object = ""
) -> int:
    fake_gh.respond("api", "graphql", with_=subject)
    fake_gh.respond("api", "notifications/threads/999", with_=patch)
    return notifications_check._settled(REPO, BOT, [notification])


def _marked(fake_gh: FakeGh) -> bool:
    return bool(fake_gh.called("api", "notifications/threads/999"))


@pytest.mark.parametrize(
    ("subject", "reason"),
    [
        pytest.param(
            graphql_subject(
                pull=True, state="MERGED", author=BOT, created_at=BOT_ACTED
            ),
            "author",
            id="silent-merge-of-a-bot-pr",
        ),
        pytest.param(
            graphql_subject(
                pull=True,
                state="MERGED",
                comments=(("maintainer", EARLIER),),
                reviews=(
                    (BOT, BOT_ACTED, "Looks good.", "head-sha"),
                    ("maintainer", LATER, "", "head-sha"),
                ),
            ),
            "subscribed",
            id="empty-approval-then-merge",
        ),
        pytest.param(
            graphql_subject(
                pull=True,
                state="MERGED",
                reviews=((BOT, LATER, "", "head-sha"),),
                threads=((("maintainer", BOT_ACTED),),),
            ),
            "review_requested",
            id="bots-empty-approval-after-an-inline-reply",
        ),
        pytest.param(
            graphql_subject(
                state="CLOSED",
                author=BOT,
                created_at=EARLIER,
                comments=((BOT, BOT_ACTED),),
            ),
            "author",
            id="silent-close-of-a-bot-issue",
        ),
        pytest.param(
            graphql_subject(state="CLOSED"),
            "subscribed",
            id="subscribed-to-a-quiet-human-issue",
        ),
        pytest.param(
            graphql_subject(
                state="CLOSED",
                comments=((BOT, BOT_ACTED),),
                events=(("AssignedEvent", "maintainer", LATER),),
            ),
            "subscribed",
            id="timeline-event-after-the-bot",
        ),
    ],
)
def test_marks_a_closed_subject_left_silent_after_the_bot(
    fake_gh: FakeGh, subject: object, reason: str
) -> None:
    count = _settle(fake_gh, subject, _notification(reason=reason))

    assert count == 0
    assert _marked(fake_gh)


@pytest.mark.parametrize(
    ("subject", "reason"),
    [
        pytest.param(
            graphql_subject(
                state="CLOSED",
                comments=((BOT, BOT_ACTED), ("maintainer", LATER)),
            ),
            "subscribed",
            id="comment-with-close",
        ),
        pytest.param(
            graphql_subject(
                pull=True,
                state="MERGED",
                reviews=((BOT, BOT_ACTED, "Looks good.", "head-sha"),),
                threads=(((BOT, BOT_ACTED), ("maintainer", LATER)),),
            ),
            "subscribed",
            id="inline-reply",
        ),
        pytest.param(
            graphql_subject(
                pull=True,
                state="MERGED",
                reviews=(
                    (BOT, BOT_ACTED, "Looks good.", "head-sha"),
                    ("maintainer", LATER, "Merging, thanks", "head-sha"),
                ),
            ),
            "subscribed",
            id="commented-review-then-merge",
        ),
        pytest.param(
            graphql_subject(
                state="CLOSED",
                comments=((BOT, BOT_ACTED),),
                edits=(("maintainer", LATER),),
            ),
            "subscribed",
            id="edit-after-the-bot",
        ),
        pytest.param(
            graphql_subject(pull=True, author=BOT, created_at=BOT_ACTED),
            "author",
            id="open",
        ),
        pytest.param(
            graphql_subject(state="CLOSED"), "mention", id="never-acted-mention"
        ),
        pytest.param(
            graphql_subject(state="CLOSED", comments=(("maintainer", EARLIER),)),
            "subscribed",
            id="never-acted-with-a-comment",
        ),
        pytest.param(
            graphql_subject(state="CLOSED", author=BOT, truncated=True),
            "author",
            id="truncated",
        ),
        pytest.param(1, "author", id="unreadable"),
    ],
)
def test_counts_a_subject_that_may_still_need_the_bot(
    fake_gh: FakeGh, subject: object, reason: str
) -> None:
    count = _settle(fake_gh, subject, _notification(reason=reason))

    assert count == 1
    assert not _marked(fake_gh)


def test_counts_a_subject_whose_mark_fails(fake_gh: FakeGh) -> None:
    subject = graphql_subject(
        pull=True, state="MERGED", author=BOT, created_at=BOT_ACTED
    )

    assert _settle(fake_gh, subject, _notification(), patch=1) == 1


def test_counts_a_subject_in_another_repository_without_reading_it(
    fake_gh: FakeGh,
) -> None:
    count = notifications_check._settled(REPO, BOT, [_notification(repo="other/repo")])

    assert count == 1
    assert fake_gh.calls == []


def test_counts_everything_without_the_bots_login(fake_gh: FakeGh) -> None:
    assert notifications_check._settled(REPO, None, [_notification()]) == 1
    assert fake_gh.calls == []


def test_the_issue_timeline_spreads_no_pull_request_event() -> None:
    """GitHub rejects the whole query when a fragment names a type outside the union.

    `IssueTimelineItems` holds no review events, so spreading one there fails
    every read and leaves every thread to a session.
    """
    from tend.runtime.shared import subject_activity

    issue_branch = subject_activity.QUERY.split("... on PullRequest {")[0]
    assert "ReviewRequestedEvent" not in issue_branch
    assert "ReviewDismissedEvent" not in issue_branch
