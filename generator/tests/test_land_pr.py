"""Tests for land_pr.py — the records that carry a landing past the review.

`decide` is tend-land's whole agentless judgement: whether a CI completion
starts a landing session (a recorded head on its recorded base, every check
green), a repair session (red, no human author), or nothing. It reads no
prose; holds and approval are the landing session's. `intend` decides which
heads get a record at all.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tend.runtime.ci import land_pr

BOT = "tend-bot"
SHA = "a" * 40
GREEN: dict[str, list[str]] = {"pending": [], "failed": [], "unverified": []}
RED = {**GREEN, "failed": ["ci / test url"]}
OWN = {"login": BOT, "type": "User"}
DEPENDABOT = {"login": "dependabot[bot]", "type": "Bot"}


def push(**overrides: Any) -> dict[str, Any]:
    """The newest activity-log entry for the PR's branch."""
    return {
        "activity_type": "push",
        "actor": {"login": BOT},
        "after": SHA,
        **overrides,
    }


def status(context: str = "tend/land/7", **overrides: Any) -> dict[str, Any]:
    return {
        "context": context,
        "state": "success",
        "creator": {"login": BOT},
        "description": json.dumps({"base": "main", "skip": []}),
        **overrides,
    }


def landing(**overrides: Any) -> dict[str, Any]:
    return {**status(), "base": "main", "skip": frozenset(), **overrides}


def pr(**overrides: Any) -> dict[str, Any]:
    return {
        "number": 7,
        "user": {"login": "alice", "type": "User"},
        "head": {"sha": SHA},
        "base": {"ref": "main"},
        **overrides,
    }


def decide(**overrides: Any) -> tuple[str, str]:
    args: dict[str, Any] = {
        "pr": pr(),
        "sha": SHA,
        "bot": BOT,
        "landing": landing(),
        "rollup": GREEN,
        "repair_started": False,
        **overrides,
    }
    return land_pr.decide(**args)


def test_a_recorded_head_on_its_base_with_every_check_green_starts_landing() -> None:
    assert decide()[0] == "land"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"landing": None}, "no landing recorded"),
        ({"pr": pr(base={"ref": "release"})}, "no landing recorded"),
        ({"pr": pr(head={"sha": "b" * 40})}, "no longer at"),
        ({"rollup": None}, "no complete check rollup"),
        ({"rollup": {**GREEN, "pending": ["ci / test"]}}, "still running"),
        ({"rollup": {**GREEN, "unverified": ["ci / test url"]}}, "without a result"),
        ({"rollup": RED}, "red on"),
    ],
)
def test_anything_short_of_a_green_recorded_head_starts_no_landing(
    overrides: dict[str, Any], reason: str
) -> None:
    decision, said = decide(**overrides)
    assert decision == "skip"
    assert reason in said


@pytest.mark.parametrize("author", [OWN, DEPENDABOT], ids=["self", "dependabot"])
@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "unrecorded"])
def test_a_red_on_a_pr_with_no_human_author_starts_its_repair_once(
    author: dict[str, str], recorded: bool
) -> None:
    """The review that waited repaired these; with no session waiting, the
    first event to see the red hands it on, record or not. Every later event
    on that head (another failed workflow, a late status) finds the hand-off
    marked and starts no second session, whichever event came first."""
    authored = pr(user=author)
    held = landing() if recorded else None
    first = decide(pr=authored, landing=held, rollup=RED, repair_started=False)
    assert first[0] == "red"
    later = decide(pr=authored, landing=held, rollup=RED, repair_started=True)
    assert later[0] == "skip"


def test_a_human_authors_red_is_theirs() -> None:
    assert decide(rollup=RED)[0] == "skip"


def test_a_failure_beside_running_checks_is_handed_on_now() -> None:
    red_running = {**RED, "pending": ["lint"]}
    assert decide(pr=pr(user=OWN), rollup=red_running)[0] == "red"


def test_a_record_belongs_to_one_pr() -> None:
    """Two PRs can share a head commit; the review of #7 records only #7."""
    statuses = [status()]
    assert land_pr.record(statuses, BOT, 7) is not None
    assert land_pr.record(statuses, BOT, 8) is None


def test_only_the_bots_latest_well_formed_success_record_stands() -> None:
    assert land_pr.record([status(state="error"), status()], BOT, 7) is None
    assert land_pr.record([status(creator={"login": "mallory"})], BOT, 7) is None
    assert land_pr.record([status(description="Reviewed")], BOT, 7) is None
    found = land_pr.record([status(context="ci/test"), status()], BOT, 7)
    assert found is not None
    assert (found["base"], found["skip"]) == ("main", frozenset())


def test_the_record_carries_the_reviews_skipped_checks() -> None:
    policy = json.dumps({"base": "main", "skip": ["bench"]})
    found = land_pr.record([status(description=policy)], BOT, 7)
    assert found is not None
    assert found["skip"] == frozenset({"bench"})


class FakeGitHub:
    """`_common` as `intend` reaches it: canned reads, recorded writes."""

    def __init__(self) -> None:
        self.view: dict[str, Any] = {
            "headRefOid": SHA,
            "state": "OPEN",
            "baseRefName": "main",
            "author": {"login": "alice", "is_bot": False},
            "headRefName": "fix/thing",
            "headRepository": {"nameWithOwner": "owner/repo"},
        }
        self.activity: list[dict[str, Any]] | None = [push()]
        self.statuses: list[dict[str, Any]] = []
        self.reads: list[tuple[str, ...]] = []
        self.writes: list[tuple[str, ...]] = []

    def json_call(self, *args: str, **_: Any) -> Any:
        if args[:2] == ("api", "user"):
            return {"login": BOT, "id": 4242}
        if args[0] == "api" and "/activity" in args[1]:
            self.reads.append(args)
            if self.activity is None:
                raise subprocess.CalledProcessError(1, args, stderr="Not Found")
            return self.activity
        return self.view

    def paginated(self, *_: Any, **__: Any) -> list[dict[str, Any]]:
        return self.statuses

    def run(self, *args: str, **_: Any) -> str:
        self.writes.append(args)
        return ""


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(land_pr._common, "gh_json", fake.json_call)
    monkeypatch.setattr(land_pr._common, "gh_paginated", fake.paginated)
    monkeypatch.setattr(land_pr._common, "gh", fake.run)
    return fake


def _fields(write: tuple[str, ...]) -> dict[str, str]:
    return dict(arg.split("=", 1) for arg in write if "=" in arg)


def test_intend_records_pr_reviewed_base_and_skipped_checks(
    github: FakeGitHub,
) -> None:
    assert land_pr.intend("7", SHA, "main", skip=frozenset({"bench"})) == 0
    (write,) = github.writes
    fields = _fields(write)
    assert fields["context"] == "tend/land/7"
    assert json.loads(fields["description"]) == {"base": "main", "skip": ["bench"]}


def test_intend_reads_the_bots_push_from_the_activity_log(
    github: FakeGitHub,
) -> None:
    """The log names who pushed each head, so the pushing session records
    nothing; the branch's opening push counts like any other."""
    assert land_pr.intend("7", SHA, "main") == 0
    ((_, path, *_),) = github.reads
    assert path.startswith("repos/owner/repo/activity?ref=refs/heads/fix/thing&")
    github.activity = [push(activity_type="branch_creation")]
    assert land_pr.intend("7", SHA, "main") == 0


@pytest.mark.parametrize(
    "activity",
    [
        [push(actor={"login": "eve"})],
        # The bot pushed earlier; someone else's push set the head.
        [push(actor={"login": "eve"}), push(after="b" * 40)],
        # The bot's newest push left another head (a force-push since).
        [push(after="b" * 40)],
        [],
        # A log GitHub won't serve: a private fork, a deleted repository.
        None,
    ],
    ids=["other-pusher", "other-pusher-newest", "other-head", "empty", "unreadable"],
)
def test_intend_leaves_a_head_the_log_doesnt_show_the_bot_pushing(
    github: FakeGitHub, activity: list[dict[str, Any]] | None
) -> None:
    github.activity = activity
    assert land_pr.intend("7", SHA, "main") == 3
    assert github.writes == []


def test_intend_leaves_a_pr_whose_head_repository_is_gone(github: FakeGitHub) -> None:
    github.view["headRepository"] = None
    assert land_pr.intend("7", SHA, "main") == 3
    assert github.reads == []
    assert github.writes == []


def test_intend_needs_no_record_of_a_push_on_another_bots_pr(
    github: FakeGitHub,
) -> None:
    """Dependabot pushes its own heads, and no author will land them."""
    github.activity = [push(actor={"login": "dependabot[bot]"})]
    github.view["author"] = {"login": "app/dependabot", "is_bot": True}
    assert land_pr.intend("7", SHA, "main") == 0
    (write,) = github.writes
    assert _fields(write)["context"] == "tend/land/7"


@pytest.mark.parametrize(
    "view",
    [
        {"headRefOid": "b" * 40, "state": "OPEN", "baseRefName": "main"},
        {"headRefOid": SHA, "state": "CLOSED", "baseRefName": "main"},
        # Retargeted between the review and the record.
        {"headRefOid": SHA, "state": "OPEN", "baseRefName": "release"},
    ],
)
def test_intend_refuses_a_pr_that_moved_since_the_review(
    github: FakeGitHub, view: dict[str, str]
) -> None:
    github.view = view
    assert land_pr.intend("7", SHA, "main") == 3
    assert github.writes == []


def test_intend_refuses_a_policy_the_record_cannot_hold(github: FakeGitHub) -> None:
    skip = frozenset(f"a long advisory check name {n}" for n in range(6))
    assert land_pr.intend("7", SHA, "main", skip=skip) == 3
    assert github.writes == []


def test_check_names_every_eligible_pr_at_the_commit(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Two PRs can share a head; each recorded one gets its own landing."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    pulls = [pr(number=7), pr(number=8), pr(number=9, user=OWN)]
    github.statuses = [status("tend/land/7"), status("tend/land/8")]
    monkeypatch.setattr(
        land_pr._common,
        "gh_paginated",
        lambda path, **_: pulls if "/pulls" in path else github.statuses,
    )
    monkeypatch.setattr(land_pr.poll_pr_checks, "fetch_rollup", lambda **_: GREEN)
    assert land_pr.check(SHA) == 0
    assert output.read_text() == "land_prs=[7, 8]\nred_prs=[]\n"
    assert github.writes == []


def test_check_marks_the_repair_it_starts(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    pulls = [pr(number=9, user=OWN)]
    monkeypatch.setattr(
        land_pr._common,
        "gh_paginated",
        lambda path, **_: pulls if "/pulls" in path else github.statuses,
    )
    monkeypatch.setattr(land_pr.poll_pr_checks, "fetch_rollup", lambda **_: RED)
    assert land_pr.check(SHA) == 0
    assert output.read_text() == "land_prs=[]\nred_prs=[9]\n"
    (write,) = github.writes
    assert _fields(write)["context"] == "tend/land/repair"
    # The next event on the same red head finds the mark.
    github.statuses = [status(context="tend/land/repair", description="Red")]
    output.write_text("")
    assert land_pr.check(SHA) == 0
    assert output.read_text() == "land_prs=[]\nred_prs=[]\n"
