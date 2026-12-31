"""Tests for the tend-notifications pre-check (`notifications_check.main`).

It runs against a fake `gh` and an injected clock. The closed-subject rule
it applies, `_settled`, is tested on its own in
shared/steps/test_notifications_closed_subjects.py.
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
from tend.runtime.shared import notification_snapshot, notifications_check

from tests import GH_PREAMBLE, fake_bin, tool_path


def _output(env: dict[str, str], key: str) -> str:
    """The value a pre-check wrote to `$GITHUB_OUTPUT` under *key*.

    Exactly one write: a second would leave the step's consumers reading
    whichever line Actions kept, so two is a defect rather than a last-wins.
    """
    lines = Path(env["GITHUB_OUTPUT"]).read_text().splitlines()
    values = [line.split("=", 1)[1] for line in lines if line.startswith(f"{key}=")]
    assert len(values) == 1, f"expected exactly one {key}, got: {lines}"
    return values[0]


# ---------------------------------------------------------------------------
# notifications_check.py — the tend-notifications pre-check
# ---------------------------------------------------------------------------

# `gh` stand-in for the notifications pre-check. The real notifications call
# uses `--paginate --slurp`, so the fake puts each fixture item on its own page.
# Counting more than one item therefore exercises the page flattening too.
FAKE_GH_NOTIFICATIONS = (
    GH_PREAMBLE
    + r"""
case "$1:$2" in
  api:--paginate)
    case "$4" in
      repos/*/actions/runs\?*)
        [ -z "${FAIL_RUNS:-}" ] || exit 1
        status=${4#*status=}; status=${status%%&*}
        emit "$(jq -c --arg s "$status" \
          '{workflow_runs: [.[] | select(.status == $s)]}' "$RUNS_JSON")"
        exit 0 ;;
    esac
    [ -z "${FAIL_NOTIFS:-}" ] || exit 1
    # A 200 carrying something other than JSON, verbatim.
    if [ -n "${RAW_BODY:-}" ]; then cat "$RAW_BODY"; exit 0; fi
    # GitHub applies the strict `before` boundary server-side. The fixture uses
    # the pre-check's fixed cutoff so boundary and fresh activity stay unread.
    pages=$(jq -c --arg cutoff "$NOTIF_CUTOFF" \
      '[.[] | select(.updated_at < $cutoff)]' "$NOTIFICATIONS_JSON")
    if [ "$pages" = "[]" ]; then
      emit '[]'
    else
      emit "$(printf '%s\n' "$pages" | jq -c '.[] | [.]')"
    fi
    ;;
  api:repos/*/actions/runs\?per_page=*)
    [ -z "${FAIL_RUNS:-}" ] || exit 1
    emit "$(jq -c '{workflow_runs: .}' "$RUNS_JSON")"
    ;;
  api:repos/*/subscription)
    [ -z "${FAIL_SUBSCRIPTION_WRITE:-}" ] || exit 1
    echo "put" >> "$SUBSCRIPTION_WRITES"
    emit '{"subscribed":true,"ignored":false}'
    ;;
  api:user)
    [ -z "${FAIL_PRS:-}" ] || exit 1
    emit '{"login":"test-bot","id":4242}'
    ;;
  api:graphql)
    if [ "${3:-}" = "--input" ]; then
      body=$(cat)
      emit "$(printf '%s' "$body" | jq -c --slurpfile jobs "$JOBS_JSON" '
        {data: {nodes: [
          .variables.ids[] | ltrimstr("WFR_") as $id | {
            id: .,
            checkSuite: {
              checkRuns: {
                pageInfo: {hasNextPage: false, endCursor: null},
                nodes: ($jobs[0][$id] // [])
              }
            }
          }
        ]}}
      ')"
      exit 0
    fi
    case "$*" in
      # subject_activity's read: every subject is an open issue with no activity.
      *issueOrPullRequest*)
        emit '{"data": {"repository": {"issueOrPullRequest": {
          "__typename": "Issue", "state": "OPEN",
          "createdAt": "2026-01-01T00:00:00Z", "author": {"login": "someone"},
          "comments": {"pageInfo": {"hasPreviousPage": false}, "nodes": []},
          "timelineItems": {"pageInfo": {"hasPreviousPage": false}, "nodes": []}
        }}}}'
        exit 0 ;;
    esac
    [ -z "${FAIL_PRS:-}" ] || exit 1
    emit "$(jq -c '{data: {search: {nodes: [.[] | .comments = {nodes: .comments}]}}}' "$PULLS_JSON")"
    ;;
  api:repos/*/contents/.config/tend.yaml)
    # Another repository's Tend config, read raw: a file under CONFIGS_DIR
    # named for the repository, a 404 for none, or a 502 on FAIL_CONFIG.
    repo=${2#repos/}; repo=${repo%%/contents/*}
    if [ -n "${FAIL_CONFIG:-}" ]; then
      echo "gh: Bad Gateway (HTTP 502)" >&2; exit 1
    fi
    config="$CONFIGS_DIR/${repo//\//__}.yaml"
    if [ -f "$config" ]; then cat "$config"; exit 0; fi
    echo "gh: Not Found (HTTP 404)" >&2; exit 1
    ;;
  *) exit 1 ;;
esac
"""
)

# The injected clock puts "now" at 12:00, so the queue snapshot ends at 11:50.
NOTIF_FRESH = "2026-01-02T11:55:00Z"
NOTIF_SETTLED = "2026-01-02T11:45:00Z"
NOTIF_CUTOFF = "2026-01-02T11:50:00Z"


def _notif(
    tid: str,
    kind: str,
    number: int,
    updated_at: str,
    repo: str = "owner/repo",
    title: str = "",
) -> dict:
    """One unread notification as `GET /notifications` returns it.

    *kind* is the subject's path segment: `pulls` or `issues`.
    """
    return {
        "id": tid,
        "updated_at": updated_at,
        "repository": {"full_name": repo},
        "subject": {
            "url": f"https://api.github.com/repos/{repo}/{kind}/{number}",
            "type": "PullRequest" if kind == "pulls" else "Issue",
            "title": title or f"subject {number}",
        },
    }


@pytest.fixture
def notifications_env(tmp_path: Path) -> dict[str, str]:
    """Fake gh on PATH, plus the workflow env the pre-check reads."""
    bindir = fake_bin(tmp_path, gh=FAKE_GH_NOTIFICATIONS)

    notifications = tmp_path / "notifications.json"
    notifications.write_text("[]")
    pulls = tmp_path / "pulls.json"
    pulls.write_text("[]")
    runs = tmp_path / "runs.json"
    runs.write_text("[]")
    jobs = tmp_path / "jobs.json"
    jobs.write_text("{}")
    subscription_writes = tmp_path / "subscription-writes"
    subscription_writes.write_text("")
    configs = tmp_path / "configs"
    configs.mkdir()

    return {
        "PATH": tool_path(bindir),
        "GH_CALLS": str(tmp_path / "gh-calls.log"),
        "GITHUB_OUTPUT": str(tmp_path / "output.txt"),
        "GITHUB_REPOSITORY": "owner/repo",
        "NOTIFICATIONS_JSON": str(notifications),
        "PULLS_JSON": str(pulls),
        "RUNS_JSON": str(runs),
        "JOBS_JSON": str(jobs),
        "NOTIF_CUTOFF": NOTIF_CUTOFF,
        "SUBSCRIPTION_WRITES": str(subscription_writes),
        "CONFIGS_DIR": str(configs),
    }


def _run_check(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(os, "environ", env.copy())
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            returncode = notifications_check.main(
                now=datetime(2026, 1, 2, 12, tzinfo=UTC)
            )
    return subprocess.CompletedProcess(
        ["tend runtime notifications-check"],
        returncode,
        stdout.getvalue(),
        stderr.getvalue(),
    )


def _write_json(env: dict[str, str], key: str, value: object) -> None:
    Path(env[key]).write_text(json.dumps(value))


def test_notifications_check_watches_the_repository_and_reports_no_work_on_an_empty_inbox(
    notifications_env: dict[str, str],
) -> None:
    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "0"
    assert _output(notifications_env, "conflict_count") == "0"
    assert _output(notifications_env, "cutoff") == NOTIF_CUTOFF
    assert Path(notifications_env["SUBSCRIPTION_WRITES"]).read_text() == "put\n", (
        result.stdout + result.stderr
    )
    calls = Path(notifications_env["GH_CALLS"]).read_text()
    assert "-X PUT -F subscribed=true -F ignored=false" in calls


def test_notifications_check_counts_a_complete_cutoff_snapshot_without_acknowledging(
    notifications_env: dict[str, str],
) -> None:
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("11", "issues", 7, NOTIF_SETTLED),
            _notif("22", "pulls", 8, NOTIF_SETTLED, repo="other/repo"),
            _notif("33", "issues", 9, NOTIF_CUTOFF),
            _notif("44", "issues", 10, NOTIF_FRESH),
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "2"
    calls = Path(notifications_env["GH_CALLS"]).read_text()
    assert f"notifications?before={NOTIF_CUTOFF}" in calls
    assert "--paginate" in calls
    assert "notifications/threads/" not in calls


def _config(env: dict[str, str], repo: str, text: str | bytes) -> None:
    """Give *repo* a `.config/tend.yaml` on its default branch."""
    path = Path(env["CONFIGS_DIR"]) / f"{repo.replace('/', '__')}.yaml"
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text)


@pytest.mark.parametrize(
    ("config", "counted"),
    [
        # No Tend there: a mention from that repo is still ours to answer.
        (None, True),
        # Tend under another bot, as on a repo whose own poll reads another inbox.
        ("bot_name: other-bot\n", True),
        # This bot, but no poll there would ever read the thread.
        ("bot_name: test-bot\nworkflows:\n  notifications: false\n", True),
        (
            "bot_name: test-bot\nworkflows:\n  notifications:\n    enabled: false\n",
            True,
        ),
        # This bot with notifications on: that repo's own poll owns the thread.
        ("bot_name: test-bot\n", False),
        (
            "bot_name: Test-Bot\nworkflows:\n  notifications:\n    cron: '0 * * * *'\n",
            False,
        ),
    ],
)
def test_notifications_check_leaves_a_sibling_repos_threads_to_its_own_poll(
    notifications_env: dict[str, str], config: str | None, counted: bool
) -> None:
    if config is not None:
        _config(notifications_env, "other/repo", config)
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("22", "pulls", 8, NOTIF_SETTLED, repo="other/repo"),
            _notif("23", "issues", 9, NOTIF_SETTLED, repo="other/repo"),
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == ("2" if counted else "0")
    calls = Path(notifications_env["GH_CALLS"]).read_text()
    # One contents read per distinct repository, and nothing marked read.
    assert calls.count("repos/other/repo/contents/.config/tend.yaml") == 1
    assert "notifications/threads/" not in calls


def test_notifications_check_leaves_threads_unread_when_a_config_read_fails(
    notifications_env: dict[str, str],
) -> None:
    notifications_env["FAIL_CONFIG"] = "1"
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("11", "issues", 7, NOTIF_SETTLED),
            _notif("22", "pulls", 8, NOTIF_SETTLED, repo="other/repo"),
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "1"
    assert "could not read other/repo's Tend config" in result.stderr
    assert (
        "notifications/threads/" not in Path(notifications_env["GH_CALLS"]).read_text()
    )


@pytest.mark.parametrize(
    "body",
    [
        # Blips served with a 200: neither is a Tend config naming a bot.
        b"<!DOCTYPE html><html><body>Unicorn! Server Error</body></html>\n",
        b'{"message": "Server Error", "status": "500"}\n',
        b"workflows:\n  notifications: true\n",
        b"- bot_name: test-bot\n",
        b"bot_name: [test-bot]\n",
        # Bodies whose parse raises something other than a YAMLError.
        b"bot_name: test-bot\n\xff\xfe\n",
        b"bot_name: test-bot\nx: 2026-02-30\n",
        b"bot_name: test-bot\nx: !!bool maybe\n",
        b"bot_name: test-bot\nx: " + b"[" * 5000 + b"]" * 5000 + b"\n",
    ],
)
def test_notifications_poll_leaves_threads_unread_when_a_config_is_unusable(
    notifications_env: dict[str, str], body: bytes
) -> None:
    _config(notifications_env, "other/repo", body)
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("11", "issues", 7, NOTIF_SETTLED),
            _notif("22", "pulls", 8, NOTIF_SETTLED, repo="other/repo"),
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "1"
    assert _output(notifications_env, "conflict_count") == "0"
    assert "could not read other/repo's Tend config" in result.stderr

    stdout, stderr = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(os, "environ", notifications_env.copy())
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            assert notification_snapshot.snapshot(NOTIF_CUTOFF) == 0
    assert [n["id"] for n in json.loads(stdout.getvalue())] == ["11"]
    assert (
        "notifications/threads/" not in Path(notifications_env["GH_CALLS"]).read_text()
    )


def test_notifications_snapshot_returns_only_the_threads_this_poll_owns(
    notifications_env: dict[str, str],
) -> None:
    _config(notifications_env, "sibling/repo", "bot_name: test-bot\n")
    _config(notifications_env, "foreign/repo", "bot_name: other-bot\n")
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("33", "issues", 3, "2026-01-02T11:40:00Z", repo="foreign/repo"),
            _notif("22", "issues", 2, "2026-01-02T11:30:00Z", repo="sibling/repo"),
            _notif("44", "issues", 4, "2026-01-02T11:35:00Z", repo="plain/repo"),
            _notif("11", "issues", 1, "2026-01-02T11:20:00Z"),
        ],
    )

    stdout, stderr = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(os, "environ", notifications_env.copy())
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            assert notification_snapshot.snapshot(NOTIF_CUTOFF) == 0

    ids = [n["id"] for n in json.loads(stdout.getvalue())]
    assert ids == ["11", "44", "33"], stderr.getvalue()
    calls = Path(notifications_env["GH_CALLS"]).read_text()
    assert f"notifications?before={NOTIF_CUTOFF}" in calls


def _run(run_id: int, workflow: str, title: str, status: str = "in_progress") -> dict:
    """One workflow run as the Actions runs listing returns it."""
    return {
        "id": run_id,
        "node_id": f"WFR_{run_id}",
        "path": f".github/workflows/{workflow}.yaml",
        "display_title": title,
        "status": status,
        "updated_at": NOTIF_SETTLED,
        "html_url": f"https://github.com/owner/repo/actions/runs/{run_id}",
    }


def test_notifications_check_skips_subjects_a_running_workflow_holds(
    notifications_env: dict[str, str],
) -> None:
    # The session would only defer these, so they boot no agent.
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("11", "pulls", 7, NOTIF_SETTLED, title="Bump foo"),
            _notif("22", "issues", 8, NOTIF_SETTLED, title="Flaky test"),
        ],
    )
    _write_json(
        notifications_env,
        "RUNS_JSON",
        [
            _run(101, "tend-review", "#7 Bump foo"),
            _run(102, "tend-triage", "triage [8]", status="queued"),
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "0"
    assert "2 notification(s) held by a running Tend workflow" in result.stdout
    assert "No notification or conflict work" in result.stdout


def test_notifications_check_counts_subjects_without_an_owner(
    notifications_env: dict[str, str],
) -> None:
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("11", "pulls", 7, NOTIF_SETTLED, title="Bump foo"),
            _notif("22", "issues", 8, NOTIF_SETTLED, title="Other"),
            _notif("33", "issues", 9, NOTIF_SETTLED, "other/repo", "Bump foo"),
        ],
    )
    _write_json(
        notifications_env,
        "RUNS_JSON",
        [
            _run(101, "tend-review", "#7 Bump foo"),
            # Not a dedicated Tend workflow, and this poll's own run.
            _run(102, "ci", "#8 Other"),
            _run(103, "tend-mention", "#8 Other"),
        ],
    )
    notifications_env["GITHUB_RUN_ID"] = "103"

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "2"


def test_notifications_check_matches_owners_by_number_not_title(
    notifications_env: dict[str, str],
) -> None:
    # #7 was retitled after its mention run started, and #8 shares a title
    # with another PR's review: the run-name's number decides both.
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [
            _notif("11", "pulls", 7, NOTIF_SETTLED, title="Bump foo to 2.0"),
            _notif("22", "pulls", 8, NOTIF_SETTLED, title="Bump bar"),
        ],
    )
    _write_json(
        notifications_env,
        "RUNS_JSON",
        [
            _run(101, "tend-mention", "#7 Bump foo"),
            _run(102, "tend-review", "#9 Bump bar"),
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "1"


def test_notifications_check_counts_every_notification_when_runs_are_unreadable(
    notifications_env: dict[str, str],
) -> None:
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [_notif("11", "pulls", 7, NOTIF_SETTLED, title="Bump foo")],
    )
    _write_json(
        notifications_env, "RUNS_JSON", [_run(101, "tend-review", "#7 Bump foo")]
    )
    notifications_env["FAIL_RUNS"] = "1"

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "1"
    assert "active run listing failed" in result.stdout


def test_notifications_check_ignores_an_unsettled_mergeable(
    notifications_env: dict[str, str],
) -> None:
    # A lazily-computed `UNKNOWN` is not a conflict: only a settled
    # `CONFLICTING` counts, so a merge into the base branch boots no session.
    _write_json(
        notifications_env,
        "PULLS_JSON",
        [
            {
                "number": 11,
                "mergeable": "MERGEABLE",
                "headRefOid": "head-11",
                "comments": [],
            },
            {
                "number": 22,
                "mergeable": "UNKNOWN",
                "headRefOid": "head-22",
                "comments": [],
            },
            {
                "number": 33,
                "mergeable": "CONFLICTING",
                "headRefOid": "head-33",
                "comments": [],
            },
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "0"
    assert _output(notifications_env, "conflict_count") == "1"
    assert "1 possible conflicted bot PR(s)" in result.stdout
    calls = Path(notifications_env["GH_CALLS"]).read_text()
    assert "api graphql" in calls
    assert "comments(last: 100)" in calls
    assert "repo:owner/repo author:test-bot is:pr is:open" in calls
    assert "app/dependabot" not in calls
    assert "app/renovate" not in calls


def test_notifications_check_survives_a_colour_forcing_job_environment(
    notifications_env: dict[str, str],
) -> None:
    """A consumer whose workflow env carries `CLICOLOR_FORCE=1` — a `env:`
    override, or a `setup:` step that wrote one into `$GITHUB_ENV` — would
    otherwise get ANSI codes inside every `gh` body. Both readers catch the
    decode error and fall back to zero, so the poll skips every cycle with
    nothing but a `::warning::` on a green job to say so."""
    notifications_env["CLICOLOR_FORCE"] = "1"
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [_notif("11", "issues", 7, NOTIF_SETTLED)],
    )
    _write_json(
        notifications_env,
        "PULLS_JSON",
        [
            {
                "number": 33,
                "mergeable": "CONFLICTING",
                "headRefOid": "head-33",
                "comments": [],
            }
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "1"
    assert _output(notifications_env, "conflict_count") == "1"


def test_notifications_check_suppresses_only_the_marked_bot_head(
    notifications_env: dict[str, str],
) -> None:
    _write_json(
        notifications_env,
        "PULLS_JSON",
        [
            {
                "number": 22,
                "mergeable": "CONFLICTING",
                "headRefOid": "head-22",
                "comments": [
                    {
                        "author": {"login": "test-bot"},
                        "body": "<!-- tend-conflict-deferred head=head-22 -->",
                    }
                ],
            },
            {
                "number": 33,
                "mergeable": "CONFLICTING",
                "headRefOid": "head-33",
                "comments": [
                    {
                        "author": {"login": "test-bot"},
                        "body": "<!-- tend-conflict-deferred head=old-head -->",
                    }
                ],
            },
            {
                "number": 44,
                "mergeable": "CONFLICTING",
                "headRefOid": "head-44",
                "comments": [
                    {
                        "author": {"login": "someone-else"},
                        "body": "<!-- tend-conflict-deferred head=head-44 -->",
                    }
                ],
            },
            {
                "number": 55,
                "mergeable": "CONFLICTING",
                "headRefOid": "head-55",
                "comments": [
                    {
                        "author": {"login": "test-bot"},
                        "body": (
                            "Quoting <!-- tend-conflict-deferred head=head-55 -->"
                            " is not resolver state."
                        ),
                    }
                ],
            },
        ],
    )

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "conflict_count") == "3"
    calls = Path(notifications_env["GH_CALLS"]).read_text()
    assert "comments(last: 100)" in calls


def test_notifications_check_retries_a_failed_conflict_scan_next_cycle(
    notifications_env: dict[str, str],
) -> None:
    notifications_env["FAIL_PRS"] = "1"

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "conflict_count") == "0"
    assert "bot PR conflict scan failed" in result.stdout


def test_notifications_check_still_reads_the_queue_when_watching_repair_fails(
    notifications_env: dict[str, str],
) -> None:
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [_notif("999", "issues", 7, NOTIF_SETTLED)],
    )
    notifications_env["FAIL_SUBSCRIPTION_WRITE"] = "1"

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "1"
    assert "could not enable repository watching" in result.stdout


def test_notifications_check_gives_up_cleanly_when_the_fetch_keeps_failing(
    notifications_env: dict[str, str],
) -> None:
    """The step is `bash -e`, so an untolerated `gh` failure would fail the job
    red. A cycle that can't enumerate just skips — the next one picks it up.
    """
    _write_json(
        notifications_env,
        "NOTIFICATIONS_JSON",
        [_notif("999", "issues", 7, NOTIF_SETTLED)],
    )
    notifications_env["FAIL_NOTIFS"] = "1"

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "0"


def test_notifications_check_tolerates_an_html_200(
    notifications_env: dict[str, str], tmp_path: Path
) -> None:
    """A GitHub blip can answer 200 with an HTML error page: `gh` exits zero and
    the body isn't JSON. Without the parse guard the run would carry on against
    a non-JSON snapshot and fail the step.
    """
    body = tmp_path / "body.html"
    body.write_text("<html>unicorn</html>")
    notifications_env["RAW_BODY"] = str(body)

    result = _run_check(notifications_env)

    assert result.returncode == 0, result.stderr
    assert _output(notifications_env, "count") == "0"
