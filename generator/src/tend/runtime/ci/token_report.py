"""Report token use and spend across recent Tend workflow runs."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from functools import reduce
from operator import add
from pathlib import PurePosixPath
from typing import Any

from tend.runtime.ci.list_recent_runs import (
    CREATION_CUSHION,
    RUN_LIMIT,
    parse_time,
    stamp,
    tend_workflows,
)
from tend.runtime.shared import _common

# The most a page of the repository's artifact listing holds.
ARTIFACT_PAGE = 100

Row = dict[str, Any]
TOKENS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


def _number(value: float) -> float:
    """Write whole computed amounts as JSON integers."""
    return int(value) if int(value) == value else value


def _usage(rows: list[Row]) -> Row:
    # Keep a lone upload's JSON number. Add matrix costs in upload order
    # because the per-run JSON exposes their unrounded sum.
    def total(key: str) -> float:
        values = [row[key] for row in rows if row.get(key) is not None]
        return values[0] if len(values) == 1 else _number(reduce(add, values, 0))

    return {key: total(key) for key in (*TOKENS, "turns", "cost_usd")}


def _run(run: Row, jobs: list[Row]) -> Row:
    # Codex includes cache reads in input. Give both harnesses Claude's columns.
    for job in jobs:
        if job["harness"] == "codex":
            cached = job.get("cached_input_tokens") or 0
            job["cache_read_input_tokens"] = cached
            job["input_tokens"] = (job.get("input_tokens") or 0) - cached
    context = {
        key: next((job[key] for job in jobs if job.get(key) is not None), None)
        for key in ("repo", "event", "number", "head_sha")
    }
    usage = _usage(jobs)
    if all(job["harness"] == "codex" for job in jobs):
        usage["cost_usd"] = None
    partial = any(job.get("partial") for job in jobs)
    return dict(
        run_id=int(run["databaseId"]),
        workflow=run["workflowName"],
        created_at=run["createdAt"],
        **context,
        **usage,
        partial=partial,
        unpriced=partial or any(job["harness"] == "codex" for job in jobs),
        subject=f"#{context['number']}"
        if context["number"] is not None
        else context["head_sha"] or "?",
    )


def _groups(runs: list[Row], field: str) -> list[Row]:
    groups: dict[str, list[Row]] = {}
    for run in runs:
        groups.setdefault(run[field], []).append(run)
    return [
        dict(
            key=key,
            n=len(rows),
            **_usage(rows),
            unpriced=any(row["unpriced"] for row in rows),
            workflows=",".join(sorted({row["workflow"] for row in rows})),
        )
        for key, rows in groups.items()
    ]


def _fmt(n: int) -> str:
    if n >= 1_000_000:
        return f"{n // 100_000 / 10:.1f}".removesuffix(".0") + "M"
    if n >= 1_000:
        return f"{n // 100 / 10:.1f}".removesuffix(".0") + "K"
    return str(n)


def _money(value: float) -> float:
    return math.floor((value + 1e-12) * 100 + 0.5) / 100


def _cost(row: Row) -> str:
    if row["unpriced"] and not row["cost_usd"]:
        return "n/a"
    return f"${_money(row['cost_usd']):.2f}" + ("+" if row["unpriced"] else "")


def _table(header: str, rows: list[list[Any]]) -> str:
    cells = [header.split(), *(list(map(str, row)) for row in rows)]
    widths = [max(map(len, column)) for column in zip(*cells, strict=True)]
    line = "  ".join(f"{{:<{width}}}" for width in widths)
    return "\n".join(line.format(*row).rstrip(" ") for row in cells) + "\n"


def _summary(runs: list[Row], totals: Row, since: str) -> str:
    def by_cost(row: Row) -> tuple[float, int, str]:
        return row["cost_usd"], row["cache_read_input_tokens"], row["key"]

    def counts(row: Row) -> list[str]:
        return [_fmt(row[key]) for key in TOKENS]

    unknown = totals["unpriced_runs"]
    cost = f"${totals['cost_usd']:.2f}"
    if unknown:
        cost = "n/a" if unknown == len(runs) and not totals["cost_usd"] else cost + "+"
        cost += f" ({unknown} of {len(runs)} runs cost-unknown)"
    i, o, cc, cr = counts(totals)
    workflows = sorted(_groups(runs, "workflow"), key=by_cost, reverse=True)
    subjects = sorted(_groups(runs, "subject"), key=by_cost, reverse=True)
    lines = [
        f"\n{len(runs)} runs since {since}",
        f"Total cost: {cost}",
        f"Tokens: {i} in, {o} out, {cc} cache-create, {cr} cache-read\n",
    ]
    rows = [[r["key"], r["n"], _cost(r), *counts(r)] for r in workflows]
    lines.append(
        _table("WORKFLOW RUNS COST INPUT OUTPUT CACHE-CREATE CACHE-READ", rows)
    )

    rows = []
    for r in subjects[:20]:
        cached = _fmt(r["cache_read_input_tokens"])
        rows.append([r["key"][:12], r["n"], _cost(r), r["workflows"], cached])
    lines.append(_table("SUBJECT RUNS COST WORKFLOWS CACHE-READ", rows))

    if unknown:
        unpriced = _groups([r for r in runs if r["unpriced"]], "subject")
        unpriced.sort(
            key=lambda r: (r["cache_read_input_tokens"], r["key"]), reverse=True
        )
        rows = []
        for r in unpriced:
            cached, output = (
                _fmt(r["cache_read_input_tokens"]),
                _fmt(r["output_tokens"]),
            )
            rows.append([r["key"][:12], r["n"], cached, output, r["workflows"]])
        lines.append(_table("COST-UNKNOWN RUNS CACHE-READ OUTPUT WORKFLOWS", rows))

    rows = []
    for r in runs:
        identity = [r["run_id"], r["workflow"], r["subject"][:12]]
        rows.append([*identity, _cost(r), *counts(r), r["created_at"][:16]])
    lines.append(
        _table(
            "RUN WORKFLOW SUBJECT COST INPUT OUTPUT CACHE-CREATE CACHE-READ TIME", rows
        )
    )
    if len(subjects) > 20:
        lines.append(
            f"Subjects: showing 20 of {len(subjects)}, ordered by reported cost then cached input; the JSON on stdout has them all."
        )
    if unknown:
        lines.append(
            "COST-UNKNOWN lists Codex runs (whose cost is not reported) and incomplete Claude runs (whose cost is not recoverable). Their tokens are counted. A '+' marks a cost floor; 'n/a' means no priced runs contributed."
        )
    if skipped := totals["skipped_runs"]:
        lines.append(
            f"{skipped} run(s) have no readable session-logs artifact and are absent entirely. Omitted runs can include workflows that never started an agent session and workflows whose session logs were missing or unreadable."
        )
    lines.append(
        "Claude cost is at API list prices; Codex cost is not reported. Codex cached input is counted as cache-read, not input."
    )
    return "\n".join(lines) + "\n"


def _report(runs: list[Row], *, skipped: int, since: str) -> tuple[Row, str]:
    runs.sort(key=lambda run: run["created_at"], reverse=True)
    totals = _usage(runs)
    totals.update(
        cost_usd=_number(_money(totals["cost_usd"])),
        partial_runs=sum(r["partial"] for r in runs),
        unpriced_runs=sum(r["unpriced"] for r in runs),
        skipped_runs=skipped,
    )
    return {"runs": runs, "totals": totals}, _summary(runs, totals, since)


def _json_documents(text: str) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    documents: list[dict[str, Any]] = []
    position = 0
    while position < len(text):
        while position < len(text) and text[position].isspace():
            position += 1
        if position == len(text):
            break
        value, position = decoder.raw_decode(text, position)
        if not isinstance(value, dict):
            raise TypeError("token-usage.json holds a non-object JSON value")
        documents.append(value)
    return documents


def _is_session_log(artifact: dict[str, Any]) -> bool:
    return "-session-logs" in artifact["name"]


def _artifacts(path: str) -> list[dict[str, Any]]:
    """The ``artifacts`` array of one listing page, or raise a read failure."""
    body = _common.gh_json("api", path, quiet=True)
    if not isinstance(body, dict) or not isinstance(body.get("artifacts"), list):
        raise _common.UnexpectedShape(f"{path}: no artifacts array")
    return body["artifacts"]


def _session_logs(
    repo: str, created_after: datetime
) -> tuple[list[dict[str, Any]], bool]:
    """The session-log artifacts the repository holds for runs created since
    *created_after*, read from its artifact listing, and whether the listing
    was read to that bound.

    Each artifact names its run, so a run that uploaded no session log costs
    nothing, and most runs in a window uploaded none: a landing check, a relay,
    a mention that was not for the bot. The listing runs newest first, out of
    order by minutes at most, and no artifact predates its run, so the read
    ends at the first page that reaches one created before *created_after*, a
    day before the window opens. A page that fails ends the read early, with
    the pages before it kept.
    """
    found: dict[int, dict[str, Any]] = {}
    page = 1
    while True:
        try:
            artifacts = _artifacts(
                f"repos/{repo}/actions/artifacts?per_page={ARTIFACT_PAGE}&page={page}"
            )
        except _common.GH_READ_FAILED as error:
            stderr = getattr(error, "stderr", None) or str(error)
            print(
                f"WARNING: the artifact listing failed at page {page} "
                f"({stderr.strip()}); asking each run it had not reached for "
                "its own artifacts.",
                file=sys.stderr,
            )
            return list(found.values()), False
        # Keyed by id: an upload during the read shifts the listing a place,
        # repeating an artifact at the head of the next page.
        found.update(
            (artifact["id"], artifact)
            for artifact in artifacts
            if _is_session_log(artifact)
        )
        if len(artifacts) < ARTIFACT_PAGE or any(
            parse_time(artifact["created_at"]) < created_after for artifact in artifacts
        ):
            return list(found.values()), True
        page += 1


def _run_session_logs(repo: str, run_id: int) -> list[dict[str, Any]]:
    """The session-log artifacts of one run, read across every page of its
    artifact listing."""
    found: list[dict[str, Any]] = []
    page = 1
    while True:
        artifacts = _artifacts(
            f"repos/{repo}/actions/runs/{run_id}/artifacts"
            f"?per_page={ARTIFACT_PAGE}&page={page}"
        )
        found.extend(a for a in artifacts if _is_session_log(a))
        if len(artifacts) < ARTIFACT_PAGE:
            return found
        page += 1


def _usage_records(repo: str, artifact: dict[str, Any]) -> list[dict[str, Any]]:
    """The token-usage records in one session-log artifact, with its harness."""
    harness = "codex" if artifact["name"].startswith("codex-") else "claude"
    with tempfile.TemporaryFile() as archive:
        _common.gh(
            "api",
            f"repos/{repo}/actions/artifacts/{artifact['id']}/zip",
            stdout=archive,
            quiet=True,
        )
        with zipfile.ZipFile(archive) as files:
            return [
                {**record, "harness": harness}
                for name in files.namelist()
                if PurePosixPath(name).name == "token-usage.json"
                for record in _json_documents(files.read(name).decode())
            ]


def main(completed_after: datetime, extra_prefixes: tuple[str, ...] = ()) -> int:
    since = stamp(completed_after)
    created_after = completed_after - CREATION_CUSHION
    repo = os.environ.get("TARGET_REPO") or _common.repository()
    repo_args = ["-R", repo]

    workflows = tend_workflows(repo_args, extra_prefixes)

    runs_by_id: dict[int, dict[str, Any]] = {}
    for workflow in workflows:
        try:
            rows = _common.gh_json(
                "run",
                "list",
                *repo_args,
                "--workflow",
                workflow,
                "--created",
                f">={stamp(created_after)}",
                "--status",
                "completed",
                "--json",
                "databaseId,conclusion,createdAt,updatedAt,workflowName",
                "--limit",
                str(RUN_LIMIT),
                quiet=True,
            )
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            print(
                f"WARNING: 'gh run list' for '{workflow}' failed — its runs are "
                "absent from the totals below.",
                file=sys.stderr,
            )
            rows = []
        if len(rows) >= RUN_LIMIT:
            print(
                f"WARNING: '{workflow}' returned {RUN_LIMIT} runs, the Actions "
                "API's pagination ceiling — older runs in the window are "
                "unreachable and the totals below under-report it. Narrow the "
                "window to bring it under the ceiling; raising RUN_LIMIT cannot help.",
                file=sys.stderr,
            )
        for row in rows:
            # A run whose `if:` skipped every job ran no session, so it has no
            # upload to miss.
            if row.get("conclusion") == "skipped":
                continue
            if parse_time(row["updatedAt"]) >= completed_after:
                runs_by_id[int(row["databaseId"])] = row

    logs_by_run: dict[int, list[dict[str, Any]]] = {}
    listed, complete = _session_logs(repo, created_after)
    for artifact in listed:
        run_id = (artifact["workflow_run"] or {}).get("id")
        if run_id in runs_by_id:
            logs_by_run.setdefault(run_id, []).append(artifact)
    if not complete:
        # A run the partial listing never reached may still have uploaded one;
        # a failed read here costs that run alone, counted as skipped below.
        for run_id in runs_by_id.keys() - logs_by_run.keys():
            try:
                logs = _run_session_logs(repo, run_id)
            except _common.GH_READ_FAILED:
                continue
            if logs:
                logs_by_run[run_id] = logs

    print(
        f"Downloading {sum(map(len, logs_by_run.values()))} session logs for "
        f"{len(logs_by_run)} of {len(runs_by_id)} runs...",
        file=sys.stderr,
    )
    runs: list[Row] = []
    for run_id, run in runs_by_id.items():
        if run_id not in logs_by_run:
            continue
        try:
            run_jobs = [
                record
                for artifact in logs_by_run[run_id]
                for record in _usage_records(repo, artifact)
            ]
            if not run_jobs:
                raise ValueError("no token usage records")
        except (
            subprocess.CalledProcessError,
            OSError,
            TypeError,
            ValueError,
            zipfile.BadZipFile,
        ) as error:
            if not isinstance(error, subprocess.CalledProcessError):
                print(f"{run_id}: unreadable token usage: {error}", file=sys.stderr)
            continue
        runs.append(_run(run, run_jobs))

    report, summary = _report(runs, skipped=len(runs_by_id) - len(runs), since=since)
    _common.dump(report)
    sys.stderr.write(summary)
    return 0
