"""Shared machinery for the issues the actions file about their own runs.

``tend-outage`` (``report_failure.py``) and ``tend-rate-limit``
(``creation_limit.py``) both name the run and the trigger it stranded in
one table format, and both race with sibling jobs failing or tripping at the
same instant.

Each issue covers one incident: an outage, or a spell of creation refusals.
Both callers comment on the open issue and file a fresh one once it closes, so
no thread grows for all time. Each handles its own read and write failures,
because the two differ in what a failure must not lose.

Inputs (env, from Actions): ``GITHUB_SERVER_URL``, ``GITHUB_REPOSITORY``,
``GITHUB_RUN_ID``, ``GITHUB_EVENT_NAME``, ``GITHUB_EVENT_PATH``.
"""

from __future__ import annotations

import os
import subprocess
from typing import Any

from tend.runtime.shared import _common, bot_identity

# How far below its own number a leg probes for a racing sibling. Issue numbers
# are monotonic, so any sibling sits just below ours.
PROBE_WINDOW = 10

_ROW_HEADER = "| When | Run | Trigger |\n|------|-----|---------|"


def ref() -> str:
    """A one-line reference to the triggering context, for the Trigger column.

    This is the only pointer back to the work a refused or failed run
    stranded, so every trigger that carries one names it. Empty for events
    with no thread of their own (``schedule``, ``workflow_dispatch``); the
    caller renders that as ``N/A``.
    """
    if os.environ["GITHUB_EVENT_NAME"] == "workflow_run":
        # Link the finished run that started this one: without its id there
        # is no way back to what the session was started for.
        run_id = _common.dig(_common.event_payload(), "workflow_run", "id")
        if not run_id:
            return "Finished workflow run"
        return f"Finished [run {run_id}]({_run_url(run_id)})"
    number = _common.subject_number()
    return f"#{number}" if number else ""


def _repo() -> str:
    """The repository every call names explicitly.

    ``gh`` otherwise infers it from the working directory's git remote, and
    ``report-failure`` runs after a ``setup-runtime`` failure, before the job's
    checkout exists, where that inference fails.
    """
    return os.environ["GITHUB_REPOSITORY"]


def _run_url(run_id: Any) -> str:
    env = os.environ
    return (
        f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/{run_id}"
    )


def anchor() -> str:
    """The Run cell's link to this run, as it appears in a row.

    One definition, because two things have to agree on it exactly: the row
    :func:`row` writes, and the dedup that recognises a row already recorded
    for this run. A whole anchor rather than the bare URL, so a human comment
    merely mentioning the run can't be mistaken for a generated row, and a
    longer run id carrying this one as a prefix can't match it.
    """
    return f"[workflow run]({_run_url(os.environ['GITHUB_RUN_ID'])})"


def row() -> str:
    """One row per incident, in the same table format wherever it lands.

    Whether it seeds an issue body (the first one) or is appended as a comment
    (every later one), both render identically. Stamps the time when called —
    capture it once per run.
    """
    when = _common.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{_ROW_HEADER}\n| {when} | {anchor()} | {ref() or 'N/A'} |"


def matching(label: str, title: str) -> list[int]:
    """Every open issue this bot filed under *title* carrying *label*, lowest first.

    A failed, malformed, or truncated listing cannot establish that no tracker
    is open. Let it fail before a caller creates a duplicate.
    """
    issues = _common.gh_json(
        "issue",
        "list",
        "--repo",
        _repo(),
        "--author",
        "@me",
        "--label",
        label,
        "--state",
        "open",
        "--limit",
        "100",
        "--json",
        "number,title",
    )
    if not isinstance(issues, list):
        raise _common.UnexpectedShape("tracker issue listing is not an array")
    if len(issues) >= 100:
        raise _common.UnexpectedShape(
            "tracker issue listing reached its 100-item limit"
        )
    numbers = []
    for issue in issues:
        if (
            not isinstance(issue, dict)
            or not isinstance(issue.get("title"), str)
            or type(issue.get("number")) is not int
            or issue["number"] <= 0
        ):
            raise _common.UnexpectedShape("invalid tracker issue")
        if issue["title"] == title:
            numbers.append(issue["number"])
    return sorted(numbers)


def canonical(label: str, title: str) -> int | None:
    """The write destination: the lowest-numbered open record, ``None`` when
    none is open.

    Lowest rather than newest, because a race can leave a duplicate the
    reconcile then closes and the lowest is the one every leg computes alike.

    Raises ``CalledProcessError`` when the list read itself fails. "The read
    failed" and "there is none" are different facts, and a caller that
    conflates them files a fresh record while one is already open.
    """
    numbers = matching(label, title)
    return numbers[0] if numbers else None


def ensure_label(label: str, description: str, color: str) -> None:
    """Best-effort: the label exists on every repo after the first incident.

    Its only idempotent form, ``--force``, overwrites the color and description
    a maintainer may have set, so an existing label fails the create instead.
    """
    try:
        _common.gh(
            "label",
            "create",
            label,
            "--repo",
            _repo(),
            "--description",
            description,
            "--color",
            color,
        )
    except subprocess.CalledProcessError:
        pass


def comment(number: int, body: str) -> None:
    """Post *body* on issue *number*; raises when the post fails."""
    _common.gh(
        "issue",
        "comment",
        str(number),
        "--repo",
        _repo(),
        "-F",
        "-",
        input=body if body.endswith("\n") else body + "\n",
    )


def recorded_text(number: int) -> str:
    """The issue's body and every comment body, joined — what a dedup reads.

    A failed read returns the empty string, which reads as "not recorded" and
    falls through to posting: a duplicate row is the cheaper loss.
    """
    try:
        issue = _common.gh_json(
            "issue", "view", str(number), "--repo", _repo(), "--json", "body,comments"
        )
    except _common.GH_READ_FAILED:
        return ""
    bodies = [issue.get("body") or ""]
    bodies += [c.get("body") or "" for c in issue.get("comments") or []]
    return "\n".join(bodies)


def is_ours(issue: dict[str, Any], *, title: str, label: str, login: str) -> bool:
    """Whether *issue* is an open record this bot filed under *title*/*label*.

    The same three constraints :func:`matching` applies — author, title, label
    — checked one issue at a time. Two predicates rather than one because the
    call shapes differ: ``matching`` scopes a listing server-side, this reads a
    single issue object. Nothing holds them in step, so a change to either
    belongs in both. Author above all: the bot holds ``issues: write``, so
    without it a label put on somebody else's issue could be adopted as the
    keeper, and on the rate-limit record a close is read as an approval.
    """
    return (
        "pull_request" not in issue
        and issue.get("state") == "open"
        and issue.get("title") == title
        and (issue.get("user") or {}).get("login") == login
        and any(entry.get("name") == label for entry in issue.get("labels") or [])
    )


def create_and_reconcile(label: str, title: str, row: str, body: str) -> int | None:
    """Create the issue, stand down to a racing sibling, return the keeper.

    Raises ``CalledProcessError`` when the create itself fails; returns
    ``None`` in the one case where the issue was filed but its number could
    not be read off the URL, so the caller can say "the open ``<label>``
    issue" rather than name a number that does not exist.

    *row* is this run's row, and it is required rather than optional: when
    this leg stands down it carries that row onto the keeper first, so an
    incident it recorded is not stranded in the body of a closed duplicate. A
    caller that omitted it would strand the very record this exists to
    preserve.

    Callers sleep a jittered interval before their check-then-act, which
    narrows but cannot close the race between reading and creating. Probe
    lower issue numbers directly for racing siblings; every leg defers to the
    lowest match it can see, and only higher-numbered legs stand down.

    Self-close-only is a deliberate narrowing: closing every higher duplicate
    a leg could see only ever worked when the lagging list happened to be
    current, which is the very thing that failed in production. This fails
    toward an extra open record rather than scattered rows.
    """
    url = _common.gh(
        "issue",
        "create",
        "--repo",
        _repo(),
        "--title",
        title,
        "--label",
        label,
        "-F",
        "-",
        input=body,
    ).strip()
    _common.log(label, f"filed {url}")

    tail = url.rsplit("/", 1)[-1]
    if not tail.isdigit():
        return None
    mine = int(tail)

    # Failing to read our own identity leaves the pair open rather than
    # deferring to an issue we cannot vouch for.
    try:
        me, _ = bot_identity.read()
    except _common.GH_READ_FAILED:
        return mine

    repo = _repo()
    keep: int | None = None
    for number in range(mine - 1, max(mine - PROBE_WINDOW - 1, 0), -1):
        try:
            candidate = _common.gh_json("api", f"repos/{repo}/issues/{number}")
        except _common.GH_READ_FAILED:
            continue
        if is_ours(candidate, title=title, label=label, login=me):
            keep = number
    if keep is None:
        return mine

    # Carry the row over only when the keeper does not already cite this run.
    # Matrix legs share one GITHUB_RUN_ID, so when the racing legs belong to
    # the same matrix the keeper's seed row already points at this run and a
    # carried row would just duplicate it, differing only in its timestamp.
    # The cross-workflow race has distinct run ids, so it still carries over.
    if anchor() not in recorded_text(keep):
        try:
            comment(keep, row)
        except subprocess.CalledProcessError:
            pass
    try:
        _common.gh(
            "issue",
            "close",
            str(mine),
            "--repo",
            repo,
            "--comment",
            f"Duplicate of #{keep} (concurrent run); consolidating tracking there.",
        )
    except subprocess.CalledProcessError:
        pass
    return keep
