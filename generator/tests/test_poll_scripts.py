"""Tests for the CI-poll scripts in tend.runtime.ci.

poll_pr_checks.py queries a *commit's* rollup, never the PR's — the false
green this design exists to prevent is a poll silently retargeting a head
another actor pushed. The fake `gh` serves raw GraphQL fixtures while the
Python reducer decides which conclusions count as red, which check runs are
superseded, and which never read as green at all. Sleep is injected, so the
poll loop runs without waiting between reads.
"""

from __future__ import annotations

import json
import re
import subprocess
import zlib
from collections.abc import Callable
from pathlib import Path

import pytest
from tend.runtime.ci import poll_pr_checks, rerun_failed_jobs

from tests import GH_PREAMBLE, fake_bin, tool_path

REPO_ROOT = Path(__file__).resolve().parents[2]

HEAD_SHA = "aaaa111122223333aaaa111122223333aaaa1111"

# First-page GraphQL responses are served in sequence: poll N reads
# $ROLLUP_DIR/N.json, falling back to final.json once the sequence runs out.
# Like `gh api graphql --paginate --slurp`, the fake then follows each page's
# `pageInfo` — a page with `hasNextPage` and an `endCursor` is followed by
# $ROLLUP_DIR/page-<cursor>.json — and prints the pages as one array, so a
# page reachable only through the cursor is unreachable without the flag. The
# run endpoint serves `run_attempt` values consumed line-by-line from
# $ATTEMPTS (the last line repeats), so a rerun's attempt bump is scriptable.
# A `--paginate` jobs listing also serves $JOBS_JSON.2, when present, as its
# second page — so that page is unreachable without the flag.
FAKE_GH = (
    GH_PREAMBLE
    + r"""case "$*" in
  "api --paginate --slurp graphql "*)
    [ "${GRAPHQL_READABLE:-true}" = "true" ] || exit 1
    n=$(( $(cat "$GRAPHQL_CALLS" 2>/dev/null || echo 0) + 1 ))
    echo "$n" > "$GRAPHQL_CALLS"
    f="$ROLLUP_DIR/$n.json"
    [ -f "$f" ] || f="$ROLLUP_DIR/final.json"
    files="$f"
    while cursor=$(jq -r '[.. | objects | select(has("hasNextPage"))][0]
        | select(.hasNextPage) | .endCursor // empty' "$f") && [ -n "$cursor" ]; do
      f="$ROLLUP_DIR/page-$cursor.json"
      files="$files $f"
    done
    # shellcheck disable=SC2086
    jq -cs . $files
    ;;
  "api repos/owner/repo/commits/"*)
    [ "${COMMIT_EXISTS:-true}" = "true" ]
    ;;
  "pr view "*)
    [ "${PR_READABLE:-true}" = "true" ] || exit 1
    emit "$(cat "$HEAD_JSON")"
    ;;
  "run rerun "*)
    ;;
  "api --paginate --slurp repos/owner/repo/actions/runs?"*)
    [ "${RUNS_READABLE:-true}" = "true" ] || exit 1
    jq -cs . "$RUNS_JSON"
    ;;
  "api --paginate --slurp repos/owner/repo/pulls?head="*)
    # The open PRs whose head is <owner>:feature, from $PULLS_DIR/<owner>.json.
    head=${4#*head=}
    f="$PULLS_DIR/${head%%:*}.json"
    if [ "${head%%&*}" = "${head%%:*}:feature" ] && [ -f "$f" ]; then
      jq -cs . "$f"
    else
      echo '[[]]'
    fi
    ;;
  "api --paginate --slurp "*"/jobs"*)
    if [ -f "$JOBS_JSON.2" ]; then
      jq -cs . "$JOBS_JSON" "$JOBS_JSON.2"
    else
      jq -cs . "$JOBS_JSON"
    fi
    ;;
  api*)
    path=$2
    case "$path" in
      repos/*/actions/jobs/*)
        emit "$(cat "$JOB_DIR/${path##*/}.json")"
        ;;
      repos/*/actions/runs/*)
        a=$(head -n 1 "$ATTEMPTS")
        if [ "$(wc -l < "$ATTEMPTS")" -gt 1 ]; then
          tail -n +2 "$ATTEMPTS" > "$ATTEMPTS.tmp" && mv "$ATTEMPTS.tmp" "$ATTEMPTS"
        fi
        emit "{\"run_attempt\": $a, \"event\": \"${RUN_EVENT:-pull_request}\", \"head_sha\": \"$RUN_HEAD\", \"head_branch\": \"feature\", \"head_repository\": {\"owner\": {\"login\": \"${RUN_HEAD_OWNER:-owner}\"}}}"
        ;;
      *) exit 1 ;;
    esac
    ;;
  *) exit 1 ;;
esac
"""
)


def _check_run(
    name: str,
    *,
    status: str = "COMPLETED",
    conclusion: str = "SUCCESS",
    workflow: str = "ci",
    run_id: int = 100,
    started: str | None = "2026-01-01T00:00:00Z",
    workflow_id: int | None = None,
    event: str = "pull_request",
) -> dict:
    # Distinct workflow files get distinct IDs; a test sharing a display name
    # across files passes ``workflow_id`` explicitly.
    if workflow_id is None:
        workflow_id = zlib.crc32(workflow.encode())
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": status,
        "conclusion": conclusion if status == "COMPLETED" else None,
        "startedAt": started,
        "detailsUrl": f"https://github.com/o/r/actions/runs/{run_id}/job/1",
        "checkSuite": {
            "workflowRun": {
                "databaseId": run_id,
                "createdAt": "2026-01-01T00:00:00Z",
                "event": event,
                "workflow": {"databaseId": workflow_id, "name": workflow},
            }
        },
    }


def _status_ctx(context: str, state: str) -> dict:
    return {
        "__typename": "StatusContext",
        "context": context,
        "state": state,
        "targetUrl": "https://example.com/status",
    }


def _resp(*nodes: dict, has_next: bool = False, end_cursor: str | None = None) -> str:
    return json.dumps(
        {
            "data": {
                "repository": {
                    "object": {
                        "statusCheckRollup": {
                            "contexts": {
                                "pageInfo": {
                                    "hasNextPage": has_next,
                                    "endCursor": end_cursor,
                                },
                                "nodes": list(nodes),
                            }
                        }
                    }
                }
            }
        }
    )


# The PR under test (#7): its head commit, fork repository and branch.
PR_HEAD = {
    "headRefOid": HEAD_SHA,
    "headRefName": "feature",
    "headRepository": {"name": "repo"},
    "headRepositoryOwner": {"login": "contributor"},
}


NULL_ROLLUP = json.dumps(
    {"data": {"repository": {"object": {"statusCheckRollup": None}}}}
)


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bindir = fake_bin(tmp_path, gh=FAKE_GH)

    rollups = tmp_path / "rollups"
    rollups.mkdir()
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    pulls_dir = tmp_path / "pulls"
    pulls_dir.mkdir()
    (tmp_path / "head.json").write_text(json.dumps(PR_HEAD))
    (tmp_path / "jobs.json").write_text(json.dumps({"jobs": []}))
    (tmp_path / "attempts").write_text("1\n")
    (tmp_path / "runs.json").write_text(json.dumps({"workflow_runs": []}))

    return {
        "PATH": tool_path(bindir),
        "GH_CALLS": str(tmp_path / "gh-calls.log"),
        "GRAPHQL_CALLS": str(tmp_path / "graphql-calls"),
        "ROLLUP_DIR": str(rollups),
        "HEAD_JSON": str(tmp_path / "head.json"),
        "JOBS_JSON": str(tmp_path / "jobs.json"),
        "JOB_DIR": str(jobs_dir),
        "PULLS_DIR": str(pulls_dir),
        "RUN_HEAD": HEAD_SHA,
        "ATTEMPTS": str(tmp_path / "attempts"),
        "RUNS_JSON": str(tmp_path / "runs.json"),
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_RUN_ID": "555",
        "GITHUB_WORKFLOW": "tend-review",
        # No session deadline unless a test sets one, whatever the session
        # running this suite exports.
        "TEND_DEADLINE": "",
    }


def _serve(env: dict[str, str], *responses: str) -> None:
    """Serve *responses* in order; the last repeats for every later call."""
    for i, resp in enumerate(responses, start=1):
        (Path(env["ROLLUP_DIR"]) / f"{i}.json").write_text(resp)
    (Path(env["ROLLUP_DIR"]) / "final.json").write_text(responses[-1])


def _serve_page(env: dict[str, str], cursor: str, response: str) -> None:
    """Serve *response* to any call that asks for the page after *cursor*."""
    (Path(env["ROLLUP_DIR"]) / f"page-{cursor}.json").write_text(response)


class WaitNeverEnded(Exception):
    """The script under test was still waiting after :data:`SLEEP_LIMIT` sleeps."""


#: The waits have no time bound, so a fake clock stops one that never ends.
SLEEP_LIMIT = 200


def _clock() -> Callable[[float], None]:
    calls = 0

    def sleep(_: float) -> None:
        nonlocal calls
        calls += 1
        if calls > SLEEP_LIMIT:
            raise WaitNeverEnded

    return sleep


def _invoke(
    module: object,
    env: dict[str, str],
    args: list[str],
    *,
    sleep: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    sleep = sleep or _clock()
    from functools import partial

    from click.testing import CliRunner
    from tend.runtime.cli import runtime

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(module, "main", partial(module.main, sleep=sleep))
        result = CliRunner().invoke(
            runtime,
            [module.__name__.rsplit(".", 1)[-1].replace("_", "-"), *args],
            env=env,
        )
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return subprocess.CompletedProcess(
        args, result.exit_code, result.stdout, result.stderr
    )


def _poll_args(
    env: dict[str, str],
    *args: str,
    sleep: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    return _invoke(poll_pr_checks, env, ["poll", *args], sleep=sleep)


def _poll(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _poll_args(env, "7", HEAD_SHA)


def _approval(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _invoke(poll_pr_checks, env, ["approval", "7", HEAD_SHA])


def test_settled_green(env: dict[str, str]) -> None:
    _serve(env, _resp(_check_run("tests"), _status_ctx("codecov/patch", "SUCCESS")))

    result = _poll(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "green" in result.stdout


OMNIBUS_RED = _check_run("check-ok-to-merge", conclusion="FAILURE", run_id=100)
MATRIX_RUNNING = _check_run("matrix", status="IN_PROGRESS", run_id=200)


@pytest.mark.parametrize(
    ("responses", "verdict", "named", "polled"),
    [
        # Nothing failing approves at once, even beside a running check.
        ((_resp(_check_run("tests"), MATRIX_RUNNING),), "approve:", "", False),
        # This run and tend-review are all there is: nothing else gates.
        (
            (
                _resp(
                    _check_run("own", status="IN_PROGRESS", workflow="x", run_id=555),
                    _check_run("review", status="IN_PROGRESS", workflow="tend-review"),
                ),
            ),
            "approve:",
            "",
            False,
        ),
        # A red with nothing pending is terminal.
        (
            (_resp(OMNIBUS_RED, _check_run("matrix")),),
            "withhold: red",
            "check-ok-to-merge",
            False,
        ),
        # A red beside a running check waits, and its replacement settles green.
        (
            (
                _resp(OMNIBUS_RED, MATRIX_RUNNING),
                _resp(
                    _check_run("check-ok-to-merge", run_id=101), _check_run("matrix")
                ),
            ),
            "approve:",
            "",
            True,
        ),
        # A red that still stands once the rest settles withholds ...
        (
            (
                _resp(OMNIBUS_RED, MATRIX_RUNNING),
                _resp(OMNIBUS_RED, _check_run("matrix")),
            ),
            "withhold: red",
            "check-ok-to-merge",
            True,
        ),
        # ... and so does a status context.
        (
            (
                _resp(_status_ctx("codecov/patch", "FAILURE"), MATRIX_RUNNING),
                _resp(_status_ctx("codecov/patch", "FAILURE"), _check_run("matrix")),
            ),
            "withhold: red",
            "codecov/patch",
            True,
        ),
    ],
)
def test_approval_verdict(
    env: dict[str, str],
    responses: tuple[str, ...],
    verdict: str,
    named: str,
    polled: bool,
) -> None:
    _serve(env, *responses)

    result = _approval(env)

    assert result.stdout.startswith(verdict), result.stdout + result.stderr
    assert result.returncode == (0 if verdict == "approve:" else 1)
    assert named in result.stdout
    assert (Path(env["GRAPHQL_CALLS"]).read_text().strip() != "1") is polled


def test_approval_is_undecided_when_the_head_moves_while_it_waits(
    env: dict[str, str],
) -> None:
    """A red beside running checks waits for them, and a push during that wait
    makes the reviewed commit's approval moot."""
    Path(env["HEAD_JSON"]).write_text(json.dumps(PR_HEAD | {"headRefOid": "b" * 40}))
    _serve(env, _resp(OMNIBUS_RED, MATRIX_RUNNING))

    result = _approval(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "moved" in result.stderr


def _conflicting_head(env: dict[str, str], sha: str = HEAD_SHA) -> None:
    Path(env["HEAD_JSON"]).write_text(
        json.dumps(PR_HEAD | {"headRefOid": sha, "mergeable": "CONFLICTING"})
    )


def test_a_conflicting_head_leaves_the_approval_undecided(
    env: dict[str, str],
) -> None:
    """GitHub runs no `pull_request` CI on a conflicting head, so the external
    checks left on it can't stand in for the PR's CI."""
    _conflicting_head(env)
    _serve(env, _resp(_status_ctx("Cloudflare Pages", "SUCCESS")))

    result = _approval(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "conflicts with its base" in result.stderr


def test_a_conflicting_head_still_withholds_on_a_red(env: dict[str, str]) -> None:
    _conflicting_head(env)
    _serve(env, _resp(OMNIBUS_RED, _check_run("matrix")))

    result = _approval(env)

    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.startswith("withhold: red")


def test_a_conflicting_head_never_polls_green(env: dict[str, str]) -> None:
    _conflicting_head(env)
    _serve(env, _resp(_status_ctx("Cloudflare Pages", "SUCCESS")))

    result = _poll(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "conflicts with its base" in result.stdout
    assert "verdict: UNVERIFIED" in result.stdout


def test_a_conflict_on_a_newer_head_does_not_retarget_the_verdict(
    env: dict[str, str],
) -> None:
    """`mergeable` describes the PR's current head, not the polled commit."""
    _conflicting_head(env, "b" * 40)
    _serve(env, _resp(_check_run("tests")))

    assert _approval(env).returncode == 0
    assert _poll(env).returncode == 0


@pytest.mark.parametrize(
    ("response", "code", "named"),
    [
        # A red beside a running check withholds as it stands, naming both.
        (_resp(OMNIBUS_RED, MATRIX_RUNNING), 1, "not waited for:\nmatrix"),
        # Nothing failing approves beside a running check, as with the wait.
        (_resp(_check_run("tests"), MATRIX_RUNNING), 0, ""),
        # A red with nothing pending withholds, as with the wait.
        (_resp(OMNIBUS_RED, _check_run("matrix")), 1, "check-ok-to-merge"),
    ],
)
def test_approval_without_the_wait_reads_once(
    env: dict[str, str], response: str, code: int, named: str
) -> None:
    _serve(env, response)

    result = _invoke(poll_pr_checks, env, ["approval", "7", HEAD_SHA, "--no-wait"])

    assert result.returncode == code, result.stdout + result.stderr
    assert named in result.stdout + result.stderr
    assert Path(env["GRAPHQL_CALLS"]).read_text().strip() == "1"


def test_no_wait_combines_with_skip(env: dict[str, str]) -> None:
    """The flag parses beside `--skip`, which still drops the skipped red."""
    _serve(env, _resp(OMNIBUS_RED, MATRIX_RUNNING))

    result = _invoke(
        poll_pr_checks,
        env,
        ["approval", "7", HEAD_SHA, "--no-wait", "--skip", "check-ok-to-merge"],
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("approve:")


@pytest.mark.parametrize(
    ("responses", "code", "named", "reads"),
    [
        # Pending checks are reported, not waited for.
        (
            (_resp(_check_run("tests"), MATRIX_RUNNING),),
            2,
            "still pending",
            "1",
        ),
        # A red beside pending checks is final for that check: it is
        # reported red now, naming what still runs.
        (
            (_resp(_check_run("lint", conclusion="FAILURE"), MATRIX_RUNNING),),
            1,
            "not waited for:\nmatrix",
            "1",
        ),
        # A settled read is confirmed once, then judged as the wait judges it.
        ((_resp(_check_run("tests")),), 0, "green", "2"),
        (
            (_resp(_check_run("lint", conclusion="FAILURE")),),
            1,
            "red on",
            "2",
        ),
        # No complete reading is unverified, not waited out.
        ((NULL_ROLLUP,), 2, "no complete check rollup", "1"),
        # A check that registers before the confirming read keeps it pending.
        (
            (_resp(_check_run("tests")), _resp(_check_run("tests"), MATRIX_RUNNING)),
            2,
            "matrix",
            "2",
        ),
    ],
)
def test_poll_without_the_wait_reads_once(
    env: dict[str, str],
    responses: tuple[str, ...],
    code: int,
    named: str,
    reads: str,
) -> None:
    _serve(env, *responses)

    result = _poll_args(env, "7", HEAD_SHA, "--no-wait")

    assert result.returncode == code, result.stdout + result.stderr
    assert named in result.stdout
    assert Path(env["GRAPHQL_CALLS"]).read_text().strip() == reads


def test_red_names_the_failing_check_with_its_url(env: dict[str, str]) -> None:
    _serve(env, _resp(_check_run("tests"), _check_run("lint", conclusion="FAILURE")))

    result = _poll(env)

    assert result.returncode == 1
    assert "lint https://github.com/o/r/actions/runs/100/job/1" in result.stdout


@pytest.mark.parametrize(
    "conclusion", ["STARTUP_FAILURE", "ACTION_REQUIRED", "TIMED_OUT"]
)
def test_terminal_non_success_conclusions_count_red(
    env: dict[str, str], conclusion: str
) -> None:
    """A job that never started (STARTUP_FAILURE) or needs action is terminal
    and red — outside RED_CONCLUSIONS it would read as unverified, withholding
    a verdict the check did reach."""
    _serve(env, _resp(_check_run("build", conclusion=conclusion)))

    result = _poll(env)

    assert result.returncode == 1, f"{conclusion} did not read as red"


@pytest.mark.parametrize("conclusion", ["CANCELLED", "STALE"])
def test_cancelled_is_not_a_verdict(env: dict[str, str], conclusion: str) -> None:
    """A check killed before it concluded never ran, so it is neither red nor
    green. Folded into green it reports a gating check as having passed when
    a concurrent push cancelled it mid-run."""
    _serve(env, _resp(_check_run("tests"), _check_run("bench", conclusion=conclusion)))

    result = _poll(env)

    assert result.returncode == 2, result.stdout
    assert "UNVERIFIED" in result.stdout
    assert "bench https://github.com/o/r/actions/runs/100/job/1" in result.stdout


def test_cancelled_beside_a_real_failure_still_reads_red(env: dict[str, str]) -> None:
    """A failure is the stronger verdict, but the cancelled check is named too
    so the reader knows the picture is partial."""
    _serve(
        env,
        _resp(
            _check_run("lint", conclusion="FAILURE", run_id=100),
            _check_run("bench", conclusion="CANCELLED"),
        ),
    )

    result = _poll(env)

    assert result.returncode == 1, result.stdout
    assert "lint https://github.com/o/r/actions/runs/100/job/1" in result.stdout
    assert "bench https://github.com/o/r/actions/runs/100/job/1" in result.stdout


def test_cancelled_replaced_at_the_same_sha_is_green(env: dict[str, str]) -> None:
    """Supersession still decides the group: a rerun that concluded green at the
    same SHA leaves nothing unverified."""
    _serve(
        env,
        _resp(
            _check_run(
                "bench",
                conclusion="CANCELLED",
                run_id=111,
                started="2026-01-01T00:00:00Z",
            ),
            _check_run(
                "bench",
                conclusion="SUCCESS",
                run_id=222,
                started="2026-01-01T00:10:00Z",
            ),
        ),
    )

    assert _poll(env).returncode == 0, "a superseded cancellation still gated"


@pytest.mark.parametrize(
    "placeholder", ["full-tests", "release-target (${{ matrix.target }})"]
)
@pytest.mark.parametrize("replacement_status", ["COMPLETED", "QUEUED"])
def test_cancelled_matrix_placeholder_yields_to_later_run(
    env: dict[str, str], replacement_status: str, placeholder: str
) -> None:
    old = _check_run(placeholder, conclusion="CANCELLED", run_id=111)
    replacement = _check_run(
        "full-tests (linux)",
        run_id=222,
        status=replacement_status,
        started=None if replacement_status == "QUEUED" else "2026-01-01T00:10:00Z",
    )
    _serve(
        env,
        _resp(old, replacement),
        _resp(old, _check_run("full-tests (linux)", run_id=222)),
    )

    rollup = poll_pr_checks.reduce_rollup([old, replacement], run_id="", workflow="")
    assert rollup == {
        "pending": ["full-tests (linux)"] if replacement_status == "QUEUED" else [],
        "failed": [],
        "external_failed": [],
        "unverified": [],
    }
    result = _poll(env)

    assert result.returncode == 0, result.stdout
    assert "UNVERIFIED" not in result.stdout


@pytest.mark.parametrize(
    "boundary",
    [
        "same-run",
        "older-run",
        "other-workflow",
        "same-name-other-file",
        "other-event",
        "missing-run",
        "missing-created",
        "missing-workflow-id",
        "missing-event",
    ],
)
def test_cancelled_placeholder_without_later_workflow_run_stays_unverified(
    env: dict[str, str], boundary: str
) -> None:
    old = _check_run("full-tests", conclusion="CANCELLED", run_id=222)
    other = _check_run(
        "full-tests (linux)",
        run_id=222
        if boundary == "same-run"
        else 111
        if boundary == "older-run"
        else 333,
        workflow="other" if boundary == "other-workflow" else "ci",
        workflow_id=2 if boundary == "same-name-other-file" else None,
        event="push" if boundary == "other-event" else "pull_request",
        started="2026-01-01T00:10:00Z",
    )
    if boundary == "missing-run":
        other["checkSuite"]["workflowRun"].pop("databaseId")
    if boundary == "missing-created":
        other["checkSuite"]["workflowRun"].pop("createdAt")
    if boundary == "missing-workflow-id":
        other["checkSuite"]["workflowRun"]["workflow"].pop("databaseId")
    if boundary == "missing-event":
        other["checkSuite"]["workflowRun"].pop("event")
    _serve(env, _resp(old, other))

    assert _poll(env).returncode == 2


@pytest.mark.parametrize(
    "other", [{"workflow_id": 2}, {"event": "push"}], ids=["other-file", "other-event"]
)
def test_same_job_name_in_another_workflow_identity_does_not_hide_a_failure(
    env: dict[str, str], other: dict
) -> None:
    _serve(
        env,
        _resp(
            _check_run("test", conclusion="FAILURE", run_id=111),
            _check_run("test", run_id=222, started="2026-01-01T00:10:00Z", **other),
        ),
    )

    assert _poll(env).returncode == 1


def test_run_creation_orders_replacements_even_when_old_job_started_later(
    env: dict[str, str],
) -> None:
    old = _check_run(
        "full-tests", conclusion="CANCELLED", run_id=111, started="2026-01-01T00:20:00Z"
    )
    new = _check_run("full-tests (linux)", run_id=222, started="2026-01-01T00:10:00Z")
    new["checkSuite"]["workflowRun"]["createdAt"] = "2026-01-01T00:05:00Z"
    _serve(env, _resp(old, new))

    assert _poll(env).returncode == 0


def test_later_workflow_run_does_not_hide_an_earlier_failure(
    env: dict[str, str],
) -> None:
    _serve(
        env,
        _resp(
            _check_run("old-job", conclusion="FAILURE", run_id=111),
            _check_run("new-job", run_id=222),
        ),
    )

    assert _poll(env).returncode == 1


def test_approval_names_a_cancelled_check_it_approves_over(
    env: dict[str, str],
) -> None:
    """Approving over a check that never ran is the existing policy; doing so
    without saying which check is the defect."""
    _serve(env, _resp(_check_run("tests"), _check_run("bench", conclusion="CANCELLED")))

    result = _approval(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("approve:")
    assert "unverified" in result.stdout
    assert "bench" in result.stdout


@pytest.mark.parametrize("conclusion", ["", "SOME_LATER_CONCLUSION"])
def test_a_conclusion_in_neither_set_is_not_green(
    env: dict[str, str], conclusion: str
) -> None:
    """Green is what the enum says passes, not whatever the red and unverified
    sets happen to leave over. A conclusion GitHub adds later, or a COMPLETED
    check carrying none, is a result this poll never read."""
    _serve(env, _resp(_check_run("tests"), _check_run("bench", conclusion=conclusion)))

    result = _poll(env)

    assert result.returncode == 2, result.stdout
    assert "bench https://github.com/o/r/actions/runs/100/job/1" in result.stdout


@pytest.mark.parametrize("conclusion", ["NEUTRAL", "SKIPPED"])
def test_non_blocking_conclusions_still_read_green(
    env: dict[str, str], conclusion: str
) -> None:
    """A check that concluded without failing gates nothing, and naming green
    explicitly must not start gating on it."""
    _serve(env, _resp(_check_run("tests"), _check_run("bench", conclusion=conclusion)))

    assert _poll(env).returncode == 0, f"{conclusion} gated"


def test_superseded_failure_yields_to_its_replacement(env: dict[str, str]) -> None:
    """A concurrency-cancelled run's FAILURE stays on the commit forever; only
    the latest check run per (name, workflow) counts. A same-named FAILURE
    from a *different* workflow is not superseded and survives."""
    _serve(
        env,
        _resp(
            _check_run(
                "omnibus",
                conclusion="FAILURE",
                run_id=111,
                started="2026-01-01T00:00:00Z",
            ),
            _check_run(
                "omnibus",
                conclusion="SUCCESS",
                run_id=222,
                started="2026-01-01T00:10:00Z",
            ),
        ),
    )

    assert _poll(env).returncode == 0, "the superseded FAILURE still read as red"

    _serve(
        env,
        _resp(
            _check_run("omnibus", conclusion="SUCCESS", workflow="ci"),
            _check_run("omnibus", conclusion="FAILURE", workflow="nightly", run_id=333),
        ),
    )

    assert _poll(env).returncode == 1, (
        "a same-named FAILURE from a different workflow was wrongly superseded"
    )


def test_queued_replacement_without_startedat_stays_pending(
    env: dict[str, str],
) -> None:
    """A settled FAILURE whose replacement is still QUEUED is unsettled, not
    red. CheckRun.startedAt is nullable and a queued run may not carry one, so
    the group must read pending on any non-terminal entry rather than trusting
    a timestamp race the stale entry would win."""
    _serve(
        env,
        _resp(
            _check_run(
                "tests",
                conclusion="FAILURE",
                run_id=111,
                started="2026-01-01T00:00:00Z",
            ),
            _check_run("tests", status="QUEUED", run_id=222, started=None),
        ),
        _resp(
            _check_run(
                "tests",
                conclusion="FAILURE",
                run_id=111,
                started="2026-01-01T00:00:00Z",
            ),
            _check_run("tests", run_id=222, started="2026-01-01T01:00:00Z"),
        ),
    )

    result = _poll(env)

    assert result.returncode == 0, "an unsettled FAILURE was reported as a verdict"


def test_own_run_and_same_workflow_are_filtered(env: dict[str, str]) -> None:
    """The current run's own check is pending for the whole loop, and a
    sibling run of the same workflow queues behind this run's concurrency
    group — waiting on either deadlocks until the cap.

    The sibling's workflow is deliberately not `tend-review`: that exemption
    would drop the entry on its own, leaving this filter unobserved."""
    env = env | {"GITHUB_WORKFLOW": "tend-nightly"}
    _serve(
        env,
        _resp(
            _check_run("tests"),
            _check_run("review", status="IN_PROGRESS", run_id=555, workflow="x"),
            _check_run("handle", status="QUEUED", workflow="tend-nightly", run_id=777),
        ),
    )

    result = _poll(env)

    assert result.returncode == 0, result.stdout


def test_tend_review_does_not_gate(env: dict[str, str]) -> None:
    """`tend-review` fires on the very push this poll is verifying, so its
    agent job is created seconds after the loop starts and can outlive the
    whole wait — a session that pushes to a PR would report UNVERIFIED with
    every repo check already green, waiting on a job that is no verdict on
    the code.

    Both checks are deliberately named `review`: the exemption keys on the
    workflow, so a repo's own same-named job must survive it."""
    env = env | {"GITHUB_WORKFLOW": "tend-nightly"}
    _serve(
        env,
        _resp(
            _check_run("review"),
            _check_run("review", status="IN_PROGRESS", workflow="tend-review"),
        ),
    )

    result = _poll(env)

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_skipped_check_does_not_gate(env: dict[str, str]) -> None:
    """A repo can leave a check out of the gate, so a slow advisory job that
    is still running doesn't hold a green verdict."""
    _serve(
        env,
        _resp(
            _check_run("tests"),
            _check_run("macos (advisory)", status="IN_PROGRESS"),
        ),
    )
    result = _poll_args(env, "7", HEAD_SHA, "--skip", "macos (advisory)")

    assert result.returncode == 0, result.stdout


def test_a_skipped_red_does_not_withhold(env: dict[str, str]) -> None:
    """The approval honors the same skips as the poll, so a check the repo
    leaves out of the gate can't withhold an approval the poll calls green."""
    _serve(
        env,
        _resp(
            _check_run("tests"),
            _check_run("macos (advisory)", conclusion="FAILURE"),
        ),
    )
    result = _invoke(
        poll_pr_checks,
        env,
        ["approval", "7", HEAD_SHA, "--skip", "macos (advisory)"],
    )

    assert result.returncode == 0, result.stdout


def test_filtering_to_empty_never_reads_green(env: dict[str, str]) -> None:
    """A rollup holding only exempt entries answers nothing about the commit,
    which is the null-rollup state reached by another route — and this
    exemption makes it routine, since `tend-review` registers within seconds of
    the push while the repo's own checks may not have. Reducing it to
    `{pending: [], failed: []}` would be byte-identical to settled green."""
    _serve(
        env,
        _resp(_check_run("review", status="IN_PROGRESS", workflow="tend-review")),
    )

    result = _poll(env | {"GITHUB_WORKFLOW": "tend-nightly"})

    assert result.returncode == 2, result.stdout + result.stderr
    assert "UNVERIFIED, not green" in result.stdout


def test_pending_status_context_gates(env: dict[str, str]) -> None:
    _serve(
        env,
        _resp(_check_run("tests"), _status_ctx("codecov/patch", "PENDING")),
        _resp(_check_run("tests"), _status_ctx("codecov/patch", "FAILURE")),
    )

    result = _poll(env)

    assert result.returncode == 1
    assert "codecov/patch" in result.stdout


def test_error_status_context_is_red(env: dict[str, str]) -> None:
    _serve(env, _resp(_status_ctx("ci/legacy", "ERROR")))

    assert _poll(env).returncode == 1


def test_null_rollup_never_reads_green(env: dict[str, str]) -> None:
    """A real commit can have no rollup, which is byte-identical to settled
    green if reduced naively. It must route to UNVERIFIED."""
    _serve(env, NULL_ROLLUP)

    result = _poll(env)

    assert result.returncode == 2
    assert "UNVERIFIED, not green" in result.stdout


def test_unresolvable_oid_is_rejected_before_polling(env: dict[str, str]) -> None:
    env["COMMIT_EXISTS"] = "false"

    result = _poll(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert f"could not resolve {HEAD_SHA} as a commit in owner/repo" in result.stdout
    assert not Path(env["GRAPHQL_CALLS"]).exists()
    calls = Path(env["GH_CALLS"]).read_text()
    assert calls.count(f"api repos/owner/repo/commits/{HEAD_SHA}") == 2


def test_paginates_past_the_first_page(env: dict[str, str]) -> None:
    """A full matrix registers more than the query's 100-node page — routine
    on a dependency bump, which opens every path filter. The failing check can
    sit on any page, so every page has to survive the walk: a red on the first
    is dropped by an accumulator that lets the last page win, and a red on the
    last is invisible to a query that never follows the cursor."""
    _serve(
        env,
        _resp(
            _check_run("tests"),
            _check_run("build", conclusion="FAILURE", run_id=101),
            has_next=True,
            end_cursor="Y3Vyc29yOjE",
        ),
    )
    _serve_page(env, "Y3Vyc29yOjE", _resp(_check_run("lint", conclusion="FAILURE")))

    result = _poll(env)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "lint https://github.com/o/r/actions/runs/100/job/1" in result.stdout
    assert "build https://github.com/o/r/actions/runs/101/job/1" in result.stdout


def test_truncated_pagination_never_reads_green(env: dict[str, str]) -> None:
    """`hasNextPage` with no cursor to follow leaves the rollup incomplete —
    `gh` stops there, and trusting the pages it read could hide a failure on
    one it never did."""
    _serve(env, _resp(_check_run("tests"), has_next=True, end_cursor=None))

    result = _poll(env)

    assert result.returncode == 2
    assert "UNVERIFIED, not green" in result.stdout


def test_a_late_api_blip_does_not_end_the_wait(env: dict[str, str]) -> None:
    """A read that fails after a complete one is a blip, not a commit with no
    checks: the wait goes on to the checks' result."""
    _serve(
        env,
        _resp(_check_run("slow-matrix", status="IN_PROGRESS")),
        NULL_ROLLUP,
        _resp(_check_run("slow-matrix")),
    )

    result = _poll(env)

    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("kind", ["status", "app"])
@pytest.mark.parametrize("command", ["poll", "approval"])
def test_external_failure_returns_while_actions_still_run(
    env: dict[str, str], kind: str, command: str
) -> None:
    external = _status_ctx("codecov/patch", "FAILURE")
    if kind == "app":
        external = _check_run("codecov/patch", conclusion="FAILURE", workflow="")
        external["checkSuite"] = {"app": {"slug": "codecov"}, "workflowRun": None}
    _serve(env, _resp(external, _check_run("hung-job", status="IN_PROGRESS")))

    result = _invoke(poll_pr_checks, env, [command, "7", HEAD_SHA])

    assert result.returncode == 1
    assert "codecov/patch" in result.stdout
    assert "hung-job" in result.stdout
    assert int(Path(env["GRAPHQL_CALLS"]).read_text()) >= 2


@pytest.mark.parametrize("second_state", ["SUCCESS", "PENDING"])
def test_external_failure_must_survive_confirmation(
    env: dict[str, str], second_state: str
) -> None:
    running = _check_run("tests", status="IN_PROGRESS")
    _serve(
        env,
        _resp(_status_ctx("coverage", "FAILURE"), running),
        _resp(_status_ctx("coverage", second_state), running),
        _resp(_status_ctx("coverage", "SUCCESS"), _check_run("tests")),
    )

    result = _poll(env)

    assert result.returncode == 0, result.stdout
    assert int(Path(env["GRAPHQL_CALLS"]).read_text()) == 4


@pytest.mark.parametrize("provider", [None, "github-actions"])
def test_missing_workflow_does_not_establish_an_external_check(
    env: dict[str, str], provider: str | None
) -> None:
    red = _check_run("gate", conclusion="FAILURE", workflow="")
    red["checkSuite"] = {"app": {"slug": provider}, "workflowRun": None}
    _serve(env, _resp(red, _check_run("tests", status="IN_PROGRESS")))

    with pytest.raises(WaitNeverEnded):
        _poll(env)


def test_a_status_posted_by_actions_does_not_end_the_wait(
    env: dict[str, str],
) -> None:
    gate = _status_ctx("ci/gate", "FAILURE")
    gate["targetUrl"] = "https://github.com/o/r/actions/runs/99"
    _serve(env, _resp(gate, _check_run("replacement", status="IN_PROGRESS")))

    with pytest.raises(WaitNeverEnded):
        _poll(env)


def test_early_external_red_does_not_report_unconfirmed_actions_failure(
    env: dict[str, str],
) -> None:
    _serve(
        env,
        _resp(
            _status_ctx("coverage", "FAILURE"),
            _check_run("cancelled-run-gate", conclusion="FAILURE"),
            _check_run("replacement", status="IN_PROGRESS"),
        ),
    )

    result = _poll(env)

    assert result.returncode == 1
    assert "coverage" in result.stdout
    assert "replacement" in result.stdout
    assert "cancelled-run-gate" not in result.stdout


def test_skipped_external_red_does_not_end_the_wait(env: dict[str, str]) -> None:
    _serve(
        env,
        _resp(
            _status_ctx("coverage", "FAILURE"),
            _check_run("tests", status="IN_PROGRESS"),
        ),
        _resp(_status_ctx("coverage", "FAILURE"), _check_run("tests")),
    )

    result = _poll_args(env, "7", HEAD_SHA, "--skip", "coverage")

    assert result.returncode == 0, result.stdout


HarnessDeadline = Callable[[int], str]


@pytest.fixture(params=["claude", "codex"])
def harness_deadline(request: pytest.FixtureRequest, tmp_path: Path) -> HarnessDeadline:
    """``TEND_DEADLINE`` as each harness's own launch exports it for a bound.

    Drives the harness's entry point with the supervised launch faked, so the
    deadline tests below cover what the poll reads under Claude and Codex.
    """
    from tend.runtime.claude import run_claude
    from tend.runtime.codex import runner as codex_runner
    from tend.runtime.shared import supervise

    def export(timeout_sec: int) -> str:
        launched: list[dict[str, str]] = []

        def fake(_argv: list[str], **kwargs: object) -> supervise.Supervised:
            env_arg = kwargs["env"]
            assert isinstance(env_arg, dict)
            launched.append(env_arg)
            return supervise.Supervised(0, 0)

        run_dir = tmp_path / "harness-run"
        workspace = tmp_path / "harness-workspace"
        (workspace / ".git").mkdir(parents=True, exist_ok=True)
        run_dir.mkdir(exist_ok=True)
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setattr(supervise, "supervise", fake)
            for name, value in {
                "AGENT_HOME": "/home/tend-sandbox",
                "TEND_INSIDE_SANDBOX": "1",
                "TEND_RUN_DIR": str(run_dir),
                "TEND_TIMEOUT_SEC": str(timeout_sec),
                "GITHUB_WORKSPACE": str(workspace),
                "BOT_NAME": "tend-bot",
                "BOT_ID": "42",
                # Claude's launch inputs.
                "TEND_MODEL": "opus",
                "TEND_ALLOWED_TOOLS": "Bash",
                "TEND_SYSTEM_PROMPT": "tend directives",
                "TEND_PROMPT": "review the PR",
                "TEND_AUTO_MEMORY_SETTINGS": "",
                "SHOW_FULL_OUTPUT": "false",
                "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "0",
                # Codex's.
                "CODEX_BIN": "/opt/codex/bin/codex",
                "AUTH_MODE": "subscription",
                "PROMPT": "review the PR",
                "TEND_AUTO_MEMORY_DIRECTORY": "",
            }.items():
                monkeypatch.setenv(name, value)
            if request.param == "claude":
                run_claude.main()
            else:
                codex_runner.run_codex()
        [child_env] = launched
        return child_env["TEND_DEADLINE"]

    return export


def test_a_check_that_never_finishes_holds_the_wait(
    env: dict[str, str], harness_deadline: HarnessDeadline
) -> None:
    """The wait has no fixed time bound — a slow suite is waited out however
    long it runs, while the session's end is still distant."""
    env["TEND_DEADLINE"] = harness_deadline(6 * 3600)
    _serve(env, _resp(_check_run("slow-matrix", status="IN_PROGRESS")))

    with pytest.raises(WaitNeverEnded):
        _poll(env)


def _near_deadline(env: dict[str, str], harness_deadline: HarnessDeadline) -> None:
    """End the session just inside the poll's margin."""
    margin = poll_pr_checks.DEADLINE_MARGIN_SEC
    env["TEND_DEADLINE"] = harness_deadline(margin - 60)


def test_a_check_pending_at_the_session_end_is_unverified(
    env: dict[str, str],
    harness_deadline: HarnessDeadline,
) -> None:
    """A check that never concludes — an abandoned app check — hands back
    before the session is killed, naming what still pends."""
    _near_deadline(env, harness_deadline)
    _serve(
        env,
        _resp(_check_run("tests"), _check_run("codecov/patch", status="IN_PROGRESS")),
    )

    result = _poll(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "session ends soon — UNVERIFIED, not green" in result.stdout
    assert "codecov/patch" in result.stdout


@pytest.mark.parametrize("command", ["poll", "approval"])
def test_unreadable_rollups_at_the_session_end_hand_back_unverified(
    env: dict[str, str],
    command: str,
    harness_deadline: HarnessDeadline,
) -> None:
    """Reads that keep failing after a complete one still end the wait near
    the session's end, rather than waiting until the session is killed."""
    _near_deadline(env, harness_deadline)
    responses = [_resp(_check_run("tests")), NULL_ROLLUP]
    if command == "approval":
        # Approval waits only on a red beside pending checks.
        red = _resp(OMNIBUS_RED, _check_run("full-tests", status="IN_PROGRESS"))
        responses.insert(0, red)
    _serve(env, *responses)

    result = _poll(env) if command == "poll" else _approval(env)

    assert result.returncode == 2, result.stdout + result.stderr
    if command == "poll":
        assert "rollup unreadable on" in result.stdout
        assert "still pending" not in result.stdout
    else:
        assert "rollup unreadable on" in result.stderr
        assert "checks pending" not in result.stderr


def test_failed_confirmations_at_the_session_end_hand_back_unverified(
    env: dict[str, str],
    harness_deadline: HarnessDeadline,
) -> None:
    """A complete read whose confirming read fails ends the wait near the
    session's end, even when the next read succeeds again."""
    _near_deadline(env, harness_deadline)
    green = _resp(_check_run("tests"))
    _serve(env, *[green, NULL_ROLLUP] * 4, green)

    result = _poll(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "rollup unreadable on" in result.stdout
    assert Path(env["GRAPHQL_CALLS"]).read_text().strip() == "2"


def test_a_red_read_whose_confirmations_fail_at_the_session_end_is_red(
    env: dict[str, str],
    harness_deadline: HarnessDeadline,
) -> None:
    """A settled red stays red when its confirming reads fail near the end,
    without claiming checks still run."""
    _near_deadline(env, harness_deadline)
    _serve(env, _resp(_check_run("tests", conclusion="FAILURE")), NULL_ROLLUP)

    result = _poll(env)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "red on" in result.stdout
    assert "still running" not in result.stdout


def test_a_red_beside_a_hung_job_at_the_session_end_is_red(
    env: dict[str, str],
    harness_deadline: HarnessDeadline,
) -> None:
    """A red already standing is reported when a hung job outlasts the session,
    so a review can still act on it after approving."""
    _near_deadline(env, harness_deadline)
    _serve(
        env,
        _resp(
            _check_run("codecov/patch", conclusion="FAILURE", run_id=200),
            _check_run("full-tests", status="IN_PROGRESS"),
        ),
    )

    result = _poll(env)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "codecov/patch" in result.stdout
    assert "still running, not waited for:\nfull-tests" in result.stdout


def test_approval_withholds_a_red_still_pending_at_the_session_end(
    env: dict[str, str],
    harness_deadline: HarnessDeadline,
) -> None:
    """The pre-approval wait stays fail-closed when the session's end cuts it."""
    _near_deadline(env, harness_deadline)
    _serve(env, _resp(OMNIBUS_RED, _check_run("full-tests", status="IN_PROGRESS")))

    result = _approval(env)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "withhold" in result.stdout


def test_approval_is_undecided_when_the_red_clears_but_checks_still_pend_at_the_session_end(
    env: dict[str, str],
    harness_deadline: HarnessDeadline,
) -> None:
    """A red that clears during the wait doesn't approve a head whose checks
    are still pending when the session's end cuts the wait short."""
    _near_deadline(env, harness_deadline)
    _serve(
        env,
        _resp(OMNIBUS_RED, _check_run("full-tests", status="IN_PROGRESS")),
        _resp(
            _check_run("check-ok-to-merge"),
            _check_run("full-tests", status="IN_PROGRESS"),
        ),
    )

    result = _approval(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "undecided" in result.stdout
    assert "full-tests" in result.stderr


def test_a_job_awaiting_environment_approval_is_unverified(
    env: dict[str, str],
) -> None:
    """A deployment job parked on an environment's required reviewers never
    moves without a person, so the poll reports it rather than waiting."""
    _serve(env, _resp(_check_run("tests"), _check_run("deploy", status="WAITING")))

    result = _poll(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "UNVERIFIED, not green" in result.stdout
    assert "deploy" in result.stdout


def test_approval_names_a_job_awaiting_approval_beside_a_red(
    env: dict[str, str],
) -> None:
    """A red beside a waiting job doesn't wait for it: the red stands."""
    _serve(env, _resp(OMNIBUS_RED, _check_run("deploy", status="WAITING")))

    result = _approval(env)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "check-ok-to-merge" in result.stdout


def test_a_waiting_rerun_is_not_read_as_its_earlier_success(
    env: dict[str, str],
) -> None:
    """GitHub may report no startedAt for the waiting attempt; the earlier
    green attempt of the same check must not stand in for it."""
    _serve(
        env,
        _resp(
            _check_run("deploy", run_id=100),
            _check_run("deploy", status="WAITING", run_id=101, started=None),
        ),
    )

    result = _poll(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "runs/101/" in result.stdout


def _held_ci(env: dict[str, str], *runs: dict) -> None:
    """Serve *runs* as the commit's `pull_request` workflow runs."""
    Path(env["RUNS_JSON"]).write_text(json.dumps({"workflow_runs": list(runs)}))


def _run(
    run_id: int,
    conclusion: str | None,
    *,
    name: str = "ci",
    workflow_id: int = 9,
    prs: tuple[int, ...] = (),
    head_repo: str = "contributor/repo",
    head_branch: str = "feature",
) -> dict:
    """A `pull_request` run; by default a fork run of PR #7, whose
    `pull_requests` GitHub leaves empty."""
    return {
        "id": run_id,
        "name": name,
        "workflow_id": workflow_id,
        "event": "pull_request",
        "conclusion": conclusion,
        "html_url": f"https://github.com/o/r/actions/runs/{run_id}",
        "pull_requests": [{"number": n} for n in prs],
        "head_repository": {"full_name": head_repo},
        "head_branch": head_branch,
    }


def test_approval_names_ci_held_for_fork_approval(env: dict[str, str]) -> None:
    """A fork PR's run awaiting a maintainer's approval creates no check run,
    so the rollup holds only tend-review's own check. The approval must name
    the held run rather than read as a green one."""
    _serve(env, _resp(_check_run("review", workflow="tend-review")))
    _held_ci(env, _run(300, "action_required"))

    result = _approval(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("approve: no failing check on"), result.stdout
    assert "unverified:" in result.stdout
    assert "ci (awaiting maintainer approval to run)" in result.stdout
    assert "runs/300" in result.stdout


def test_a_held_run_keeps_a_green_rollup_unverified(env: dict[str, str]) -> None:
    """An external check can pass while the repo's own CI waits for approval."""
    _serve(env, _resp(_status_ctx("codecov/patch", "SUCCESS")))
    _held_ci(env, _run(300, "action_required"))

    result = _poll(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "UNVERIFIED, not green" in result.stdout
    assert "ci (awaiting maintainer approval to run)" in result.stdout


def test_an_approved_rerun_supersedes_the_held_run(env: dict[str, str]) -> None:
    _serve(env, _resp(_check_run("tests")))
    _held_ci(
        env,
        _run(300, "action_required", prs=(7,)),
        _run(301, "success", prs=(7,)),
    )

    assert _poll(env).returncode == 0
    approval = _approval(env)
    assert approval.returncode == 0
    assert "unverified" not in approval.stdout


@pytest.mark.parametrize(
    "other",
    [
        pytest.param({"prs": (8,)}, id="same-repo-pr"),
        pytest.param({"head_repo": "someone/repo"}, id="other-fork"),
        pytest.param({"head_branch": "elsewhere"}, id="other-fork-branch"),
    ],
)
def test_another_prs_newer_run_on_the_same_commit_does_not_hide_a_held_run(
    env: dict[str, str], other: dict
) -> None:
    """Two PRs can share a head commit while targeting different bases, and
    the runs listing covers both: a newer successful run of the same workflow
    from the other PR must not supersede this PR's held one."""
    _serve(env, _resp(_check_run("review", workflow="tend-review")))
    _held_ci(env, _run(300, "action_required"), _run(301, "success", **other))

    approval = _approval(env)
    assert approval.returncode == 0, approval.stdout + approval.stderr
    assert "ci (awaiting maintainer approval to run)" in approval.stdout
    assert "runs/300" in approval.stdout
    assert _poll(env).returncode == 2


def test_a_newer_run_from_the_same_fork_branch_does_not_hide_a_held_run(
    env: dict[str, str],
) -> None:
    """Two PRs from one fork branch against different bases share the head
    repository, branch and commit, and GitHub links neither's runs to a PR.
    The other PR's newer success can't be told from this PR's, so the held run
    stays unverified."""
    _serve(env, _resp(_check_run("review", workflow="tend-review")))
    _held_ci(env, _run(300, "action_required"), _run(301, "success"))

    approval = _approval(env)
    assert approval.returncode == 0, approval.stdout + approval.stderr
    assert "ci (awaiting maintainer approval to run)" in approval.stdout
    assert "runs/300" in approval.stdout
    assert _poll(env).returncode == 2


def test_another_prs_held_run_does_not_gate(env: dict[str, str]) -> None:
    _serve(env, _resp(_check_run("tests")))
    _held_ci(
        env, _run(301, "success", prs=(7,)), _run(302, "action_required", prs=(8,))
    )

    assert _poll(env).returncode == 0
    approval = _approval(env)
    assert approval.returncode == 0
    assert "unverified" not in approval.stdout


def test_a_held_run_is_unattributed_when_the_fork_is_gone(
    env: dict[str, str],
) -> None:
    """A deleted fork leaves no head repository to match a run against, so
    every run GitHub links to no PR counts."""
    Path(env["HEAD_JSON"]).write_text(
        json.dumps(PR_HEAD | {"headRepository": None, "headRepositoryOwner": None})
    )
    _serve(env, _resp(_check_run("tests")))
    _held_ci(env, _run(300, "action_required", head_repo="gone/repo"))

    assert _poll(env).returncode == 2


def test_a_skipped_held_run_does_not_gate(env: dict[str, str]) -> None:
    _serve(env, _resp(_check_run("tests")))
    _held_ci(env, _run(300, "action_required", name="advisory"))

    result = _poll_args(env, "7", HEAD_SHA, "--skip", "advisory")

    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("command", ["poll", "approval"])
@pytest.mark.parametrize("unreadable", ["RUNS_READABLE", "PR_READABLE"])
def test_unreadable_workflow_runs_never_read_clean(
    env: dict[str, str], command: str, unreadable: str
) -> None:
    """Held runs are attributed through the PR's head branch, so an unreadable
    PR leaves them as unknown as an unreadable runs listing does."""
    _serve(env, _resp(_check_run("tests")))
    _held_ci(env, _run(300, "action_required"))
    env = env | {unreadable: "false"}

    result = _poll(env) if command == "poll" else _approval(env)

    assert result.returncode == 2, result.stdout + result.stderr


def test_an_unreadable_rollup_never_approves(env: dict[str, str]) -> None:
    _serve(env, _resp(_check_run("tests")))
    env = env | {"GRAPHQL_READABLE": "false"}

    result = _approval(env)

    assert result.returncode == 2, result.stdout + result.stderr
    assert not result.stdout.startswith("approve:"), result.stdout


def test_a_commit_with_no_checks_is_unverified(env: dict[str, str]) -> None:
    """No check registered and none ever coming look the same, so a commit
    that shows none for the registration margin reads as having none."""
    _serve(env, NULL_ROLLUP)
    slept: list[float] = []

    result = _poll_args(env, "7", HEAD_SHA, sleep=slept.append)

    assert result.returncode == 2, result.stdout
    assert "no check registered" in result.stdout
    assert sum(slept) == poll_pr_checks.REGISTRATION_SEC


def test_waits_out_pending_then_reports_green(env: dict[str, str]) -> None:
    _serve(
        env,
        _resp(_check_run("tests", status="IN_PROGRESS")),
        _resp(_check_run("tests")),
    )

    result = _poll(env)

    assert result.returncode == 0
    # One poll saw pending, the settle needed the 30s grace re-check: 3 calls.
    assert Path(env["GRAPHQL_CALLS"]).read_text().strip() == "3"


def test_abbreviated_sha_is_rejected_at_entry(env: dict[str, str]) -> None:
    """GraphQL's `GitObjectID!` rejects an abbreviated OID at coercion time, and
    rollup() cannot tell that from a transient failure — so the loop would sleep
    through its whole budget before reporting a caller bug, and head_note's
    string compare would then claim the branch advanced to the very commit that
    was passed in. Reject the argument before any API call."""
    _serve(env, _resp(_check_run("tests")))

    result = _poll_args(env, "7", HEAD_SHA[:7])
    out = result.stdout + result.stderr

    assert result.returncode == 2, out
    assert "UNVERIFIED, not green" in out
    assert HEAD_SHA[:7] in out
    assert "branch advanced" not in out, "head_note fired on the rejected argument"
    assert not Path(env["GH_CALLS"]).exists(), "the bad argument reached the API"


def test_uppercase_sha_is_rejected_at_entry(env: dict[str, str]) -> None:
    """GraphQL coerces an uppercase OID happily, but head_note compares it
    against `headRefOid`, which comes back lowercase — so an uppercase argument
    would poll its own commit successfully and then trail every verdict with a
    spurious "branch advanced" note pointing at that same commit."""
    _serve(env, _resp(_check_run("tests")))

    result = _poll_args(env, "7", HEAD_SHA.upper())
    out = result.stdout + result.stderr

    assert result.returncode == 2, out
    assert "UNVERIFIED, not green" in out
    assert "branch advanced" not in out, "head_note fired on the rejected argument"
    assert not Path(env["GH_CALLS"]).exists(), "the bad argument reached the API"


def test_omitted_sha_is_rejected_not_reported_red(env: dict[str, str]) -> None:
    """Omitting <sha> is the likelier arity mistake. It has to land on the same
    UNVERIFIED path (exit 2) as any other unusable argument, not on exit 1 —
    the code this file documents as red, which sends the caller off to
    diagnose a CI failure that never happened."""
    _serve(env, _resp(_check_run("tests")))

    result = _poll_args(env, "7")
    out = result.stdout + result.stderr

    assert result.returncode == 2, out
    assert "Missing argument 'SHA'" in out
    assert not Path(env["GH_CALLS"]).exists(), "the short call reached the API"


def test_moved_head_is_reported_not_absorbed(env: dict[str, str]) -> None:
    """Another actor pushing while we poll must not retarget the verdict: the
    result stays the pinned SHA's, with the move called out."""
    Path(env["HEAD_JSON"]).write_text(json.dumps(PR_HEAD | {"headRefOid": "b" * 40}))
    _serve(env, _resp(_check_run("tests")))

    result = _poll(env)

    assert result.returncode == 0
    assert "branch advanced to " + "b" * 40 in result.stdout
    assert HEAD_SHA in result.stdout
    assert "pr view 7 --repo owner/repo" in Path(env["GH_CALLS"]).read_text(), (
        "the head re-read must name the repo explicitly"
    )


def test_a_head_moved_while_checks_pend_ends_the_wait(env: dict[str, str]) -> None:
    """The wait holds the session's concurrency group, and a review of the
    new head queues behind it — so once the pinned commit can no longer be
    merged or approved, waiting out its checks only delays that review."""
    Path(env["HEAD_JSON"]).write_text(json.dumps(PR_HEAD | {"headRefOid": "b" * 40}))
    _serve(env, _resp(_check_run("tests", status="IN_PROGRESS")))

    result = _poll(env)

    assert result.returncode == 3, result.stdout
    assert Path(env["GRAPHQL_CALLS"]).read_text().strip() == "1"
    assert "tests" in result.stdout
    assert result.stdout.splitlines()[-1] == (
        f"verdict: still pending when the PR head moved — UNVERIFIED, not green "
        f"on {HEAD_SHA} (exit 3)"
    )


def test_verdict_survives_a_piped_tail(env: dict[str, str]) -> None:
    """Sessions pipe the poll through `tail -N`, which keeps only the end of a
    long check list — so the last line has to carry the verdict on its own."""
    Path(env["HEAD_JSON"]).write_text(json.dumps(PR_HEAD | {"headRefOid": "b" * 40}))
    _serve(
        env,
        _resp(
            _check_run("lint", conclusion="FAILURE", run_id=101),
            *(_check_run(f"job{i}", conclusion="CANCELLED") for i in range(40)),
        ),
    )

    poll = _poll(env)
    approval = _approval(env)

    assert poll.returncode == 1, poll.stdout
    assert poll.stdout.splitlines()[-1] == f"verdict: RED on {HEAD_SHA} (exit 1)"
    assert approval.returncode == 1, approval.stdout
    assert approval.stdout.splitlines()[-1] == (
        f"verdict: withhold on {HEAD_SHA} (exit 1)"
    )


# --- rerun_failed_jobs.py ---------------------------------------------------


def _rerun(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _invoke(rerun_failed_jobs, env, ["9000"])


def _attempts(env: dict[str, str], *values: int) -> None:
    Path(env["ATTEMPTS"]).write_text("".join(f"{v}\n" for v in values))


def _jobs_list(env: dict[str, str], *jobs: tuple[int, str, int]) -> None:
    Path(env["JOBS_JSON"]).write_text(
        json.dumps(
            {"jobs": [{"id": i, "status": s, "run_attempt": a} for i, s, a in jobs]}
        )
    )


def _jobs_second_page(env: dict[str, str], *jobs: tuple[int, str, int]) -> None:
    """Serve *jobs* as the page after `JOBS_JSON`, reachable only via `--paginate`."""
    Path(env["JOBS_JSON"] + ".2").write_text(
        json.dumps(
            {"jobs": [{"id": i, "status": s, "run_attempt": a} for i, s, a in jobs]}
        )
    )


def _job(
    env: dict[str, str], job_id: int, status: str, conclusion: str, name: str
) -> None:
    (Path(env["JOB_DIR"]) / f"{job_id}.json").write_text(
        json.dumps({"status": status, "conclusion": conclusion, "name": name})
    )


def test_rerun_reports_each_new_attempt_jobs_conclusion(env: dict[str, str]) -> None:
    """`completed` is not `success`: the output names each conclusion, since a
    rerun that failed again is the case the follow-up turns on. Jobs still on
    the prior attempt were not re-run and stay out of the report."""
    _attempts(env, 1, 2)
    _jobs_list(env, (11, "queued", 2), (12, "queued", 2), (13, "completed", 1))
    _job(env, 11, "completed", "success", "lint")
    _job(env, 12, "completed", "failure", "tests")

    result = _rerun(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "success\tlint" in result.stdout
    assert "failure\ttests" in result.stdout
    calls = Path(env["GH_CALLS"]).read_text()
    assert "run rerun 9000 --failed --repo owner/repo" in calls, (
        "the rerun must name the repo explicitly, not lean on cwd remote detection"
    )
    assert "jobs/13" not in calls, "polled a job the rerun never re-queued"


def test_rerun_includes_jobs_that_finished_during_the_wait(
    env: dict[str, str],
) -> None:
    """A fast rerun job can complete before discovery runs. Selecting by
    attempt number still finds it — a status-based scan would read the run as
    'nothing re-queued' and drop the fresh conclusion."""
    _attempts(env, 1, 2)
    _jobs_list(env, (11, "completed", 2))
    _job(env, 11, "completed", "success", "lint")

    result = _rerun(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "success\tlint" in result.stdout


def test_rerun_reads_jobs_past_the_first_page(env: dict[str, str]) -> None:
    """`filter=latest` lists every job in the run, not just the re-run ones,
    and the endpoint returns 30 per page by default. On a wide matrix a re-run
    job past the first page would drop out of the report while the script
    still exits 0 on the rest."""
    _attempts(env, 1, 2)
    _jobs_list(env, (11, "completed", 1), (12, "queued", 2))
    _jobs_second_page(env, (13, "queued", 2))
    _job(env, 12, "completed", "success", "lint")
    _job(env, 13, "completed", "failure", "tests (ubuntu, 3.13)")

    result = _rerun(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "success\tlint" in result.stdout
    assert "failure\ttests (ubuntu, 3.13)" in result.stdout
    calls = Path(env["GH_CALLS"]).read_text()
    assert "per_page=100" in calls


def test_rerun_fails_when_no_attempt_surfaces(env: dict[str, str]) -> None:
    """If `run_attempt` never advances, the rerun did not take; polling the
    old attempt's jobs would report stale conclusions as fresh."""
    _attempts(env, 1)

    result = _rerun(env)

    assert result.returncode == 1
    assert "did not take" in result.stdout


def _open_pr(env: dict[str, str], owner: str, number: int, head: str) -> None:
    """Serve PR *number* as the open PR whose head is *owner*'s run branch."""
    env["RUN_HEAD_OWNER"] = owner
    (Path(env["PULLS_DIR"]) / f"{owner}.json").write_text(
        json.dumps([{"number": number, "head": {"sha": head}}])
    )


@pytest.mark.parametrize("owner", ["owner", "contributor"])
def test_rerun_refuses_a_run_whose_pr_head_moved(
    env: dict[str, str], owner: str
) -> None:
    """Rerunning a superseded head joins the PR's concurrency group, where a
    `cancel-in-progress` workflow cancels the current head's run. The check
    runs at the rerun itself, since the head can move while a session waits.
    A fork's head (`contributor`) is found too, though GitHub lists no
    `pull_requests` on its runs."""
    _open_pr(env, owner, 7, "b" * 40)

    result = _rerun(env)

    assert result.returncode == 3, result.stdout + result.stderr
    assert "superseded" in result.stdout
    assert "#7" in result.stdout
    calls = Path(env["GH_CALLS"]).read_text()
    assert "run rerun" not in calls


@pytest.mark.parametrize("event", ["workflow_dispatch", "push"])
def test_rerun_proceeds_for_a_branch_run_beside_a_moved_pr(
    env: dict[str, str], event: str
) -> None:
    """A run not triggered by its PR sits outside the PR's concurrency group,
    so it reruns even when an open PR on its branch has since advanced."""
    env["RUN_EVENT"] = event
    _open_pr(env, "owner", 7, "b" * 40)
    _attempts(env, 1, 2)
    _jobs_list(env, (11, "completed", 2))
    _job(env, 11, "completed", "success", "lint")

    result = _rerun(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "success\tlint" in result.stdout


def test_rerun_proceeds_when_the_pr_head_is_the_run(env: dict[str, str]) -> None:
    """A run on its open PR's current head still reruns."""
    _open_pr(env, "owner", 7, HEAD_SHA)
    _attempts(env, 1, 2)
    _jobs_list(env, (11, "completed", 2))
    _job(env, 11, "completed", "success", "lint")

    result = _rerun(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "success\tlint" in result.stdout


def test_rerun_waits_out_jobs_still_running(env: dict[str, str]) -> None:
    """No time bound: a re-run job that outlasts any fixed wait still reports."""
    _attempts(env, 1, 2)
    _jobs_list(env, (11, "queued", 2))
    _job(env, 11, "in_progress", "", "tests")
    polls: list[float] = []

    def sleep(seconds: float) -> None:
        if seconds == 60:
            polls.append(seconds)
            if len(polls) == 45:
                _job(env, 11, "completed", "failure", "tests")

    result = _invoke(rerun_failed_jobs, env, ["9000"], sleep=sleep)

    assert result.returncode == 0, result.stdout
    assert "failure\ttests" in result.stdout


def test_skills_leave_the_wait_to_the_scripts() -> None:
    """A command timeout a skill names cuts the wait short, and under Claude
    the harness then moves the command to the background, where a headless run
    doesn't reliably act on its result — the merge or dismissal it gated never
    happens. The scripts end their own waits."""
    skills = REPO_ROOT / "plugins" / "tend-ci-runner" / "skills"
    named = [
        f"{path.relative_to(skills)}: {match}"
        for path in skills.rglob("*.md")
        for match in re.findall(r"`timeout: \d+`", path.read_text())
    ]

    assert named == []
