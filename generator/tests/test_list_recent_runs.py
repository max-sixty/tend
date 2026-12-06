"""Tests for tend.runtime.ci.list_recent_runs.py.

The window logic is the behaviour under test: the completion window resumes
at the previous successful run's start, clamps at the cap with a stderr
WARNING, and falls back to a plain 1h window outside Actions. A re-run row
draws its own WARNING, because its conclusion is the latest attempt's. The
anchor is the newest start across reads at several `--limit`s, since GitHub can
serve one listing URL from a stale cached snapshot. The fake `gh` serves API fixtures, while an injected clock keeps the window edges
deterministic.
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
from tend.runtime.ci import list_recent_runs
from tend.runtime.shared import _common

from tests import GH_PREAMBLE, fake_bin, tool_path

# The fixed clock: 2023-11-14T22:13:20Z.
NOW = 1700000000


def test_shared_json_output_preserves_unicode(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _common.dump({"name": "café"})

    assert '"café"' in capsys.readouterr().out


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


FAKE_GH = (
    GH_PREAMBLE
    + r"""case "$1 $2" in
  "workflow list")
    if [ -n "${FAIL_WORKFLOW_LIST:-}" ]; then exit 1; fi
    emit "$(cat "$WF_JSON")"
    ;;
  "run list")
    # The anchor query is the only `gh run list` carrying --status success.
    case "$*" in
      *"--status success"*)
        if [ -n "${FAIL_ANCHOR:-}" ]; then exit 1; fi
        # A staged `anchor-limit-<n>.json` is a durable cache entry: every
        # read at that `--limit` gets it, whatever the other limits answer.
        args="$*"
        limit="${args##*--limit }"
        limit="${limit%% *}"
        cached="${ANCHOR_JSON%.json}-limit-$limit.json"
        if [ -f "$cached" ]; then emit "$(cat "$cached")"; else emit "$(cat "$ANCHOR_JSON")"; fi
        ;;
      *)
        if [ -n "${FAIL_RUNS:-}" ]; then exit 1; fi
        emit "$(cat "$RUNS_JSON")"
        ;;
    esac
    ;;
  *)
    exit 1
    ;;
esac
"""
)


def _run_entry(
    run_id: int, *, updated: int, conclusion: str = "success", attempt: int = 1
) -> dict:
    return {
        "attempt": attempt,
        "databaseId": run_id,
        "conclusion": conclusion,
        "createdAt": _iso(updated - 300),
        "updatedAt": _iso(updated),
    }


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """Fake gh on PATH plus the Actions env the script reads."""
    bindir = fake_bin(tmp_path, gh=FAKE_GH)

    (tmp_path / "wf.json").write_text(json.dumps([{"name": "tend-review"}]))
    (tmp_path / "anchor.json").write_text("[]")
    (tmp_path / "runs.json").write_text("[]")
    return {
        "PATH": tool_path(bindir),
        "GH_CALLS": str(tmp_path / "gh-calls.log"),
        "WF_JSON": str(tmp_path / "wf.json"),
        "ANCHOR_JSON": str(tmp_path / "anchor.json"),
        "RUNS_JSON": str(tmp_path / "runs.json"),
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_WORKFLOW": "review-reviewers",
        "GITHUB_RUN_ID": "999",
    }


def _anchor(env: dict[str, str], *entries: tuple[int, int]) -> None:
    """Write anchor candidates as ``(databaseId, createdAt epoch)`` pairs."""
    Path(env["ANCHOR_JSON"]).write_text(
        json.dumps(
            [{"databaseId": i, "createdAt": _iso(start)} for i, start in entries]
        )
    )


def _cached_anchor(env: dict[str, str], limit: int, *entries: tuple[int, int]) -> None:
    """Stage the durable answer every anchor read at *limit* receives."""
    path = Path(env["ANCHOR_JSON"].removesuffix(".json") + f"-limit-{limit}.json")
    path.write_text(
        json.dumps(
            [{"databaseId": i, "createdAt": _iso(start)} for i, start in entries]
        )
    )


def _runs(env: dict[str, str], *entries: dict) -> None:
    Path(env["RUNS_JSON"]).write_text(json.dumps(list(entries)))


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(os, "environ", env.copy())
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                returncode = list_recent_runs.main(
                    "review-reviewers",
                    tuple(args),
                    now=datetime.fromtimestamp(NOW, tz=UTC),
                )
            except subprocess.CalledProcessError as error:
                returncode = error.returncode
    return subprocess.CompletedProcess(
        list(args), returncode, stdout.getvalue(), stderr.getvalue()
    )


def _ids(result: subprocess.CompletedProcess[str]) -> list[int]:
    return [r["databaseId"] for r in json.loads(result.stdout)]


def test_window_floors_at_the_anchors_start(env: dict[str, str]) -> None:
    """The floor is the previous successful run's start: completions after it
    are in, completions before it and still-running runs are out."""
    _anchor(env, (555, NOW - 5400))
    _runs(
        env,
        _run_entry(1, updated=NOW - 3600),
        _run_entry(2, updated=NOW - 7200),
        _run_entry(3, updated=NOW - 600, conclusion=""),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1]
    assert "WARNING" not in result.stderr
    anchor_calls = [
        line
        for line in Path(env["GH_CALLS"]).read_text().splitlines()
        if "--status success" in line
    ]
    assert anchor_calls and all("--repo owner/repo" in c for c in anchor_calls), (
        "the anchor query must name the workflow's own repo explicitly, not "
        "lean on cwd remote detection"
    )


def test_anchor_query_excludes_the_current_run(env: dict[str, str]) -> None:
    """A re-run attempt of the current run can already read as a completed
    success; anchoring on it would collapse the window to zero. The newest
    non-self success anchors instead."""
    _anchor(env, (999, NOW - 60), (555, NOW - 5400))
    _runs(env, _run_entry(1, updated=NOW - 3600))

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1], (
        "the window was anchored on the current run itself, collapsing it"
    )


def test_no_anchor_floors_at_the_default_window_and_warns(
    env: dict[str, str],
) -> None:
    """With no successful run at all, the window reaches back a day and the
    stderr WARNING tells the caller to record a coverage gap."""
    _runs(
        env,
        _run_entry(1, updated=NOW - 20 * 3600),
        _run_entry(2, updated=NOW - 26 * 3600),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1]
    assert "WARNING: no successful" in result.stderr


def test_stale_anchor_clamps_to_the_cap_and_warns(env: dict[str, str]) -> None:
    """An anchor older than the cap (a sustained outage) clamps the floor
    rather than growing the window unboundedly, and warns of the coverage gap.
    A daily cron's own previous run sits ~24h back, well inside the cap, so
    this is the outage case rather than the ordinary one."""
    _anchor(env, (555, NOW - 72 * 3600))
    _runs(
        env,
        _run_entry(1, updated=NOW - 40 * 3600),
        _run_entry(2, updated=NOW - 60 * 3600),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1]
    assert "more than 49h back" in result.stderr


def test_a_cached_anchor_page_cannot_widen_the_window(env: dict[str, str]) -> None:
    """GitHub can answer one `gh run list` URL from a snapshot weeks old, so a
    single anchor read lands past the cap and widens the window to 49h with a
    false coverage-gap warning. Reads at another `--limit` miss that entry, and
    the newest start across them anchors."""
    _anchor(env, (555, NOW - 26 * 3600))
    _cached_anchor(env, 5, (111, NOW - 21 * 24 * 3600))
    _runs(
        env,
        _run_entry(1, updated=NOW - 20 * 3600),
        _run_entry(2, updated=NOW - 40 * 3600),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1]
    assert "WARNING" not in result.stderr


def test_the_cap_warning_rereads_before_it_fires(env: dict[str, str]) -> None:
    """The warning is the visible symptom of a stale read, so a past-cap anchor
    is re-read at further limits before the window widens."""
    _anchor(env, (555, NOW - 26 * 3600))
    for limit in (4, 5):
        _cached_anchor(env, limit, (111, NOW - 21 * 24 * 3600))
    _runs(
        env,
        _run_entry(1, updated=NOW - 20 * 3600),
        _run_entry(2, updated=NOW - 40 * 3600),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1]
    assert "WARNING" not in result.stderr


def test_outside_actions_uses_a_1h_window(env: dict[str, str]) -> None:
    """An ad-hoc invocation (no GITHUB_WORKFLOW) covers the past hour and
    never queries for an anchor."""
    del env["GITHUB_WORKFLOW"]
    _runs(
        env,
        _run_entry(1, updated=NOW - 1800),
        _run_entry(2, updated=NOW - 5400),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1]
    calls = Path(env["GH_CALLS"]).read_text()
    assert "--status success" not in calls, "ad-hoc invocation queried an anchor"


def test_fetch_limit_cap_warns(env: dict[str, str]) -> None:
    """Exactly the fetch limit means the list may be truncated at its old end;
    the rows are still returned, with a WARNING against reading an all-clear.
    The limit is the Actions API's own ceiling, so there is nothing left to
    raise and the caller has to narrow the window instead."""
    _anchor(env, (555, NOW - 5400))
    _runs(
        env,
        *(_run_entry(i, updated=NOW - 600) for i in range(list_recent_runs.RUN_LIMIT)),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert len(_ids(result)) == list_recent_runs.RUN_LIMIT
    assert "pagination ceiling" in result.stderr


def test_run_fetches_ask_for_the_whole_ceiling(env: dict[str, str]) -> None:
    """A busy repo puts more runs than any lower limit in the fetch's span, and
    truncation drops the window's oldest runs silently — the census reads as an
    all-clear for a span it never looked at. The fetch has to ask for the
    ceiling, so the limit binds only where the API itself does."""
    _anchor(env, (555, NOW - 5400))
    _runs(env, _run_entry(1, updated=NOW - 600))

    result = _run(env)

    assert result.returncode == 0, result.stderr
    fetches = [
        line
        for line in Path(env["GH_CALLS"]).read_text().splitlines()
        if line.startswith("run list") and "--status success" not in line
    ]
    assert fetches and all("--limit 1000" in line for line in fetches), fetches


@pytest.mark.parametrize("failure", ["FAIL_WORKFLOW_LIST", "FAIL_ANCHOR", "FAIL_RUNS"])
def test_api_failure_fails_loudly(env: dict[str, str], failure: str) -> None:
    """A transient API failure must fail the script, not report an empty list
    that reads as an all-clear. A later tick retries the window."""
    _anchor(env, (555, NOW - 5400))
    _runs(env, _run_entry(1, updated=NOW - 3600))
    env[failure] = "1"

    result = _run(env)

    assert result.returncode != 0, (
        f"{failure}: an API failure produced exit 0 with: {result.stdout!r}"
    )


def test_workflow_fetch_limit_warns(env: dict[str, str]) -> None:
    """`gh workflow list` fetches 50 without a limit and says nothing when it
    truncates, so a Tend workflow past the edge would be missing from the list
    outright rather than merely missing runs."""
    Path(env["WF_JSON"]).write_text(
        json.dumps([{"name": f"tend-{i}"} for i in range(200)])
    )
    _anchor(env, (555, NOW - 5400))
    _runs(env, _run_entry(1, updated=NOW - 600))

    result = _run(env)

    assert result.returncode == 0, result.stderr
    # Scoped to the listing's own call, which is the one under test: the run
    # fetches below it carry a `--limit` of their own.
    listings = [
        line
        for line in Path(env["GH_CALLS"]).read_text().splitlines()
        if line.startswith("workflow list")
    ]
    assert listings and all("--limit 200" in line for line in listings), listings
    assert "at least 200 workflows" in result.stderr


def test_a_rerun_is_flagged_because_its_row_carries_only_the_latest_attempt(
    env: dict[str, str],
) -> None:
    """`gh run list` reports the current attempt's conclusion, so a re-run that
    went green reads as `success` and the failure that prompted it leaves no row.
    The census has to fetch `attempt` and say so, or the window reads as an
    all-clear it is not."""
    _anchor(env, (555, NOW - 5400))
    _runs(
        env,
        _run_entry(1, updated=NOW - 600),
        _run_entry(2, updated=NOW - 600, attempt=2),
    )

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1, 2]
    fetches = [
        line
        for line in Path(env["GH_CALLS"]).read_text().splitlines()
        if line.startswith("run list") and "--status success" not in line
    ]
    assert fetches and all("attempt,databaseId" in line for line in fetches), fetches
    assert "1 run(s) in this list were re-run — 2." in result.stderr
    # The floor separates an attempt this window has to count from one the
    # previous sweep already did.
    assert _iso(NOW - 5400) in result.stderr


def test_first_attempt_rows_draw_no_rerun_warning(env: dict[str, str]) -> None:
    """The warning has to stay quiet on an ordinary window, or it reads as noise
    and the one window that carries a re-run is missed with it."""
    _anchor(env, (555, NOW - 5400))
    _runs(env, _run_entry(1, updated=NOW - 600), _run_entry(2, updated=NOW - 600))

    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert "re-run" not in result.stderr


def test_workflows_filtered_by_prefix(env: dict[str, str]) -> None:
    """Only workflows matching the prefixes are fetched (default: tend-)."""
    Path(env["WF_JSON"]).write_text(
        json.dumps([{"name": "tend-review"}, {"name": "tend-mention"}, {"name": "ci"}])
    )
    _anchor(env, (555, NOW - 5400))

    result = _run(env)

    assert result.returncode == 0, result.stderr
    fetches = [
        line
        for line in Path(env["GH_CALLS"]).read_text().splitlines()
        if line.startswith("run list") and "--status success" not in line
    ]
    assert len(fetches) == 2
    assert not any(" ci " in f for f in fetches)


def test_extra_prefixes_add_to_tend_workflows(env: dict[str, str]) -> None:
    """An extra prefix widens the `tend-*` set rather than replacing it, the
    same as `token-report`, so both reports cover one fleet."""
    Path(env["WF_JSON"]).write_text(
        json.dumps(
            [{"name": "tend-review"}, {"name": "review-reviewers"}, {"name": "ci"}]
        )
    )
    _anchor(env, (555, NOW - 5400))

    result = _run(env, "review-")

    assert result.returncode == 0, result.stderr
    fetched = {
        line.split("--workflow ")[1].split(" --")[0]
        for line in Path(env["GH_CALLS"]).read_text().splitlines()
        if line.startswith("run list") and "--status success" not in line
    }
    assert fetched == {"tend-review", "review-reviewers"}


def test_overlapping_prefixes_do_not_double_count(env: dict[str, str]) -> None:
    """A workflow matched by two prefixes is fetched twice; its runs must
    still appear once, or the caller reports a doubled census."""
    _anchor(env, (555, NOW - 5400))
    _runs(env, _run_entry(1, updated=NOW - 3600))

    result = _run(env, "tend-", "tend-rev")

    assert result.returncode == 0, result.stderr
    assert _ids(result) == [1], "one workflow's runs were counted once per prefix"


def test_review_runs_profile_persists_its_wider_completion_window(
    env: dict[str, str], tmp_path: Path
) -> None:
    since_file = tmp_path / "since"
    env["REVIEW_RUNS_SINCE_FILE"] = str(since_file)
    _anchor(env, (555, NOW - 28 * 3600))
    _runs(env, _run_entry(1, updated=NOW - 26 * 3600))

    stdout, stderr = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(os, "environ", env.copy())
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = list_recent_runs.main(
                "review-runs", now=datetime.fromtimestamp(NOW, tz=UTC)
            )

    assert result == 0, stderr.getvalue()
    assert [row["databaseId"] for row in json.loads(stdout.getvalue())] == [1]
    assert since_file.read_text() == f"{_iso(NOW - 28 * 3600)}\n"
