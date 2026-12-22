"""Tests for the persisted evidence lifecycles used by scheduled skills."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from click.testing import CliRunner
from tend.cli import main
from tend.runtime.ci import review_reviewers, review_runs

NOW = datetime(2026, 9, 6, tzinfo=UTC)


def test_evidence_cli_rejects_invalid_target_before_creating_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_prepare(target: str) -> int:
        pytest.fail(f"invalid target reached evidence creation: {target}")

    monkeypatch.setattr(review_reviewers, "prepare", unexpected_prepare)
    result = CliRunner().invoke(
        main, ["runtime", "review-reviewers", "prepare-evidence", "garbage"]
    )
    assert result.exit_code == 2
    assert "expected owner/repo" in result.stderr


@pytest.mark.parametrize("command", ["review-runs", "review-reviewers"])
def test_evidence_cli_reports_missing_state(
    command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "missing-state.json"
    monkeypatch.setenv(f"{command.upper().replace('-', '_')}_STATE", str(state))
    result = CliRunner().invoke(main, ["runtime", command, "append-evidence"])
    assert result.exit_code == 2
    assert str(state) in result.stderr
    assert not result.stdout


def test_review_runs_prepare_persists_the_current_tracker_and_closes_stale_ones(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = tmp_path / "state.json"
    monkeypatch.setenv("REVIEW_RUNS_STATE", str(state))
    calls: list[tuple[str, ...]] = []
    issues = [
        {"number": 5, "title": "review-runs-tracking: 2026-09", "state": "OPEN"},
        {"number": 4, "title": "review-runs-tracking: 2026-08", "state": "OPEN"},
        {"number": 3, "title": "review-runs-tracking: 2026-08", "state": "CLOSED"},
    ]

    def json_call(*args: str) -> object:
        if args[:2] == ("issue", "list"):
            return issues
        if args[:2] == ("issue", "view"):
            return {
                "comments": [{"author": {"login": "bot"}, "body": f"history-{args[2]}"}]
            }
        raise AssertionError(args)

    monkeypatch.setattr(review_runs._common, "gh_json", json_call)
    monkeypatch.setattr(
        review_runs._common,
        "gh",
        lambda *args, **kwargs: calls.append(args) or "",
    )

    assert review_runs.prepare(now=NOW) == 0

    assert json.loads(state.read_text()) == {
        "tracking_number": 5,
        "month": "2026-09",
    }
    assert json.loads(capsys.readouterr().out) == {
        "tracking_number": 5,
        "month": "2026-09",
        "current_comments": [{"author": "bot", "body": "history-5"}],
        "previous_comments": [{"author": "bot", "body": "history-3"}],
    }
    assert any(call[:3] == ("issue", "close", "4") for call in calls)


def test_review_runs_prepare_creates_the_monthly_tracker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = tmp_path / "state.json"
    monkeypatch.setenv("REVIEW_RUNS_STATE", str(state))
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    calls: list[tuple[tuple[str, ...], str | None]] = []

    def json_call(*args: str) -> object:
        if args[:2] == ("issue", "list"):
            return []
        if args[:2] == ("issue", "view"):
            return {"comments": []}
        raise AssertionError(args)

    def run(*args: str, input: str | None = None) -> str:
        calls.append((args, input))
        if args[:2] == ("issue", "create"):
            return "https://github.com/owner/repo/issues/12\n"
        return ""

    monkeypatch.setattr(review_runs._common, "gh_json", json_call)
    monkeypatch.setattr(review_runs._common, "gh", run)

    assert review_runs.prepare(now=NOW) == 0

    assert json.loads(state.read_text())["tracking_number"] == 12
    assert json.loads(capsys.readouterr().out)["current_comments"] == []
    create = next(args for args, _ in calls if args[:2] == ("issue", "create"))
    assert "review-runs-tracking: 2026-09" in create
    assert review_runs.BODY in create
    # `gh issue create --label` refuses a label the repo lacks, so the first
    # tracker on a fresh install needs the label created ahead of it.
    commands = [args[:2] for args, _ in calls]
    label_create = commands.index(("label", "create"))
    assert calls[label_create][0][2] == "review-runs-tracking"
    assert label_create < commands.index(("issue", "create"))


def test_review_runs_append_updates_the_latest_evidence_comment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = tmp_path / "state.json"
    findings = tmp_path / "findings.md"
    state.write_text(json.dumps({"tracking_number": 5, "month": "2026-09"}))
    findings.write_text("\n## Run 42\nnew evidence\n")
    monkeypatch.setenv("REVIEW_RUNS_STATE", str(state))
    monkeypatch.setenv("REVIEW_RUNS_FINDINGS", str(findings))
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    monkeypatch.setattr(review_runs._common, "repository", lambda: "owner/repo")
    monkeypatch.setattr(
        review_runs._common, "gh_json", lambda *args: {"login": "bot", "id": 4242}
    )
    monkeypatch.setattr(
        review_runs._common,
        "gh_paginated",
        lambda *args: [
            {"id": 7, "user": {"login": "bot"}, "body": "\n## Run 41\nold\n"},
            {"id": 8, "user": {"login": "human"}, "body": "\n## Run 1\nnoise\n"},
        ],
    )
    writes: list[tuple[tuple[str, ...], str | None]] = []
    monkeypatch.setattr(
        review_runs._common,
        "gh",
        lambda *args, input=None: writes.append((args, input)) or "",
    )

    assert review_runs.append() == 0

    args, body = writes[0]
    assert "repos/owner/repo/issues/comments/7" in args
    assert (
        json.loads(body or "")["body"]
        == "\n## Run 41\nold\n\n## Run 42\nnew evidence\n"
    )
    assert json.loads(capsys.readouterr().out)["action"] == "appended"


def test_review_reviewers_prepare_persists_gist_and_returns_both_windows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = tmp_path / "state.json"
    monkeypatch.setenv("REVIEW_REVIEWERS_STATE", str(state))
    current = {
        "id": "current",
        "html_url": "https://gist.github.com/current",
        "description": "review-reviewers evidence: owner/target 2026-09",
    }
    previous = {
        "id": "previous",
        "html_url": "https://gist.github.com/previous",
        "description": "review-reviewers evidence: owner/target 2026-08",
    }
    monkeypatch.setattr(
        review_reviewers._common,
        "gh_json",
        lambda *args, **kwargs: [
            {"number": 9, "title": "review-reviewers-tracking: 2026-09"}
        ],
    )
    monkeypatch.setattr(
        review_reviewers._common, "gh_paginated", lambda *args: [current, previous]
    )
    monkeypatch.setattr(
        review_reviewers,
        "_gist_content",
        lambda gist_id: {"current": "now", "previous": "before"}[gist_id],
    )

    assert review_reviewers.prepare("owner/target", now=NOW) == 0

    output = json.loads(capsys.readouterr().out)
    assert json.loads(state.read_text()) == {
        "target": "owner/target",
        "month": "2026-09",
        "tracking_number": 9,
        "gist_id": "current",
        "gist_url": "https://gist.github.com/current",
    }
    assert output["current_evidence"] == "now"
    assert output["previous_evidence"] == "before"


def test_review_reviewers_prepare_creates_and_indexes_a_secret_gist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = tmp_path / "state.json"
    monkeypatch.setenv("REVIEW_REVIEWERS_STATE", str(state))
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    previous = {
        "id": "previous",
        "description": "review-reviewers evidence: owner/target 2026-08",
    }
    api_inputs: list[tuple[tuple[str, ...], str | None]] = []
    run_calls: list[tuple[tuple[str, ...], str | None]] = []

    def json_call(*args: str, input: str | None = None, **_: object) -> object:
        api_inputs.append((args, input))
        if args[:2] == ("issue", "list"):
            return []
        if args[:2] == ("api", "gists"):
            return {
                "id": "current",
                "html_url": "https://gist.github.com/current",
            }
        raise AssertionError(args)

    def run(*args: str, input: str | None = None) -> str:
        run_calls.append((args, input))
        if args[:2] == ("issue", "create"):
            return "https://github.com/owner/repo/issues/9\n"
        return ""

    monkeypatch.setattr(review_reviewers._common, "gh_json", json_call)
    monkeypatch.setattr(
        review_reviewers._common, "gh_paginated", lambda *args: [previous]
    )
    monkeypatch.setattr(review_reviewers._common, "gh", run)
    monkeypatch.setattr(review_reviewers._common, "repository", lambda: "owner/repo")
    monkeypatch.setattr(
        review_reviewers,
        "_gist_content",
        lambda gist_id: {"current": "now", "previous": "before"}[gist_id],
    )

    assert review_reviewers.prepare("owner/target", now=NOW) == 0

    output = json.loads(capsys.readouterr().out)
    assert output["tracking_number"] == 9
    assert output["gist_id"] == "current"
    _, create_input = next(
        call for call in api_inputs if call[0][:2] == ("api", "gists")
    )
    assert json.loads(create_input or "") == {
        "description": "review-reviewers evidence: owner/target 2026-09",
        "public": False,
        "files": {
            "findings.md": {
                "content": (
                    "# review-reviewers evidence — owner/target — 2026-09\n\n"
                    "Secret gist. Append-only log of observations and diagnoses used "
                    "for causal assessment.\n"
                )
            }
        },
    }
    _, announce_input = next(
        call
        for call in run_calls
        if call[0][:2] == ("api", "repos/owner/repo/issues/9/comments")
    )
    assert "https://gist.github.com/current" in json.loads(announce_input or "")["body"]
    commands = [args[:2] for args, _ in run_calls]
    label_create = commands.index(("label", "create"))
    assert run_calls[label_create][0][2] == "review-reviewers-tracking"
    assert label_create < commands.index(("issue", "create"))


def test_review_reviewers_append_refetches_before_patching(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = tmp_path / "state.json"
    findings = tmp_path / "findings.md"
    state.write_text(
        json.dumps({"gist_id": "current", "gist_url": "https://gist/current"})
    )
    findings.write_text("\n## Run 42\nnew\n")
    monkeypatch.setenv("REVIEW_REVIEWERS_STATE", str(state))
    monkeypatch.setenv("REVIEW_REVIEWERS_FINDINGS", str(findings))
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    monkeypatch.setattr(review_reviewers, "_gist_content", lambda _: "old\n")
    writes: list[str] = []
    monkeypatch.setattr(
        review_reviewers._common,
        "gh",
        lambda *args, input=None: writes.append(input or "") or "",
    )

    assert review_reviewers.append() == 0

    assert json.loads(writes[0]) == {
        "files": {"findings.md": {"content": "old\n\n## Run 42\nnew\n"}}
    }
    assert json.loads(capsys.readouterr().out)["action"] == "appended"


def test_review_runs_outage_trackers_reads_every_undrained_tracker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    since = tmp_path / "since"
    since.write_text("2026-09-17T19:39:09Z\n")
    monkeypatch.setenv("REVIEW_RUNS_SINCE_FILE", str(since))
    issues = [
        # A maintainer closed it mid-window, so its rows were never drained.
        {
            "number": 30,
            "title": review_runs.OUTAGE_TITLE,
            "state": "CLOSED",
            "closedAt": "2026-09-18T05:39:34Z",
        },
        # Another bot session closed it mid-window; the drain still owes it.
        {
            "number": 21,
            "title": review_runs.OUTAGE_TITLE,
            "state": "CLOSED",
            "closedAt": "2026-09-18T06:20:00Z",
        },
        # Drained, then reopened and closed again with a new row below the
        # marker.
        {
            "number": 22,
            "title": review_runs.OUTAGE_TITLE,
            "state": "CLOSED",
            "closedAt": "2026-09-18T07:00:00Z",
        },
        # The previous sweep's own close, marked drained.
        {
            "number": 20,
            "title": review_runs.OUTAGE_TITLE,
            "state": "CLOSED",
            "closedAt": "2026-09-17T19:57:33Z",
        },
        # Closed before the anchor: an earlier sweep's window.
        {
            "number": 10,
            "title": review_runs.OUTAGE_TITLE,
            "state": "CLOSED",
            "closedAt": "2026-09-16T07:00:00Z",
        },
        # Shares the label but is a durable tracker, not an outage row set.
        {
            "number": 31,
            "title": "Bot lacks push access",
            "state": "OPEN",
            "closedAt": None,
        },
        {
            "number": 32,
            "title": review_runs.OUTAGE_TITLE,
            "state": "OPEN",
            "closedAt": None,
        },
    ]

    def json_call(*args: str, **kwargs: object) -> object:
        if args[:2] == ("issue", "list"):
            return issues
        if args[:2] == ("issue", "view"):
            comments = [{"body": f"row-{args[2]}"}]
            if args[2] in ("20", "22"):
                comments.append({"body": f"{review_runs.DRAINED_MARKER}\nread"})
            if args[2] == "22":
                comments.append({"body": "row-22-after-reopen"})
            return {"body": f"body-{args[2]}", "comments": comments}
        raise AssertionError(args)

    monkeypatch.setattr(review_runs._common, "gh_json", json_call)

    assert review_runs.outage_trackers() == 0

    output = json.loads(capsys.readouterr().out)
    assert output["since"] == "2026-09-17T19:39:09Z"
    assert [tracker["number"] for tracker in output["trackers"]] == [21, 22, 30, 32]
    assert output["trackers"][2] == {
        "number": 30,
        "state": "CLOSED",
        "rows": ["body-30", "row-30"],
    }
    assert output["trackers"][3]["state"] == "OPEN"


def test_review_runs_close_outage_trackers_marks_only_the_open_trackers_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = tmp_path / "review-runs-outage.json"
    report.write_text(
        json.dumps(
            {
                "since": "2026-09-17T19:39:09Z",
                "trackers": [
                    {"number": 30, "state": "CLOSED", "rows": ["body-30"]},
                    {"number": 32, "state": "OPEN", "rows": ["body-32"]},
                    # A failed run appended a row after the sweep read it.
                    {"number": 33, "state": "OPEN", "rows": ["body-33"]},
                ],
            }
        )
    )
    live = {"32": [], "33": [{"body": "row-33"}]}
    monkeypatch.setattr(
        review_runs._common,
        "gh_json",
        lambda *args, **kwargs: {"body": f"body-{args[2]}", "comments": live[args[2]]},
    )
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        review_runs._common, "gh", lambda *args, **kwargs: calls.append(args) or ""
    )

    result = CliRunner().invoke(
        main, ["runtime", "review-runs", "close-outage-trackers", str(report)]
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"closed": [32], "left_open": [33]}
    [call] = calls
    assert call[:5] == ("issue", "close", "32", "--reason", "completed")
    assert call[5] == "--comment"
    assert call[6].startswith(review_runs.DRAINED_MARKER)
