"""Refuse to run unless the default branch matches Tend's merge policy.

Shared verbatim by both harness actions (``claude/``, ``codex/``), where the
step is ``id: security`` and a non-zero exit is what the "Report failure" step
reads off ``steps.security.outcome``.

The step runs with the bot's own token, so ``current_user_can_bypass`` is
GitHub's direct answer. Restricted mode requires a non-bypassable update rule.
Yolo requires the exact middle state: the bot may bypass an update rule only
through a pull request, and a separate rule requires fresh CODEOWNER approval
that the bot cannot bypass. Required reviews alone do not restrict a
write-access bot from approving another author's pull request.

Decisions this encodes:

- A ruleset whose ``current_user_can_bypass`` cannot be read proves nothing
  either way. Restricted mode may fall through to the branch-protected floor
  only when GitHub's ruleset read is inconclusive; yolo fails closed because
  it needs the exact pull-request-only state.
- Any readable value other than ``never`` counts as bypassable, JSON ``null``
  included — an answer that isn't "never" is not a restriction.
- A failed read is tried again before it counts as unread, so a single
  GitHub blip never reaches the decision. A yolo read that still fails is
  reported as a failed read rather than as a setting to fix.
- In restricted mode, a rules listing that cannot be read, or that comes back
  as anything but an array of pages, falls through to the ``.protected`` floor
  too, so a GitHub outage doesn't take the gate down with it. Yolo fails
  closed here for the same reason as above. A listing that reads cleanly is an
  answer, even when no entry in it is a usable update rule.

Inputs (env): ``GITHUB_REPOSITORY``, ``TEND_MERGE``, plus the bot's
``GITHUB_TOKEN``, which reaches ``gh`` through the environment.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from tend.runtime.shared import _common, bot_identity
from tend.workflows import CODEOWNERS_BEGIN, control_plane_block

BYPASS_ERROR = (
    "The bot can bypass every restrict-updates ruleset on '{branch}' "
    "(current_user_can_bypass != never), so the merge restriction does not "
    "restrict the bot. Remove the bot — or any team, role, or user exemption "
    "covering it — from the rulesets' bypass actors. See docs/security-model.md "
    "in the Tend repo."
)

NO_RULESET_ERROR = (
    "No restrict-updates ruleset covers '{branch}', so nothing confirms the bot "
    "can't merge PRs into it. Branch protection that only requires reviews "
    "doesn't count: the bot holds write, so its own approval counts on a PR "
    "someone else opened. Run `tend check --fix` as a repo admin to create the "
    "ruleset. See docs/security-model.md in the Tend repo."
)

UNPROTECTED_ERROR = (
    "Default branch '{branch}' is NOT protected. Without branch protection, "
    "the bot can merge PRs without review. Run `tend check --fix` as a repo "
    "admin to create a restrict-updates ruleset. See docs/security-model.md in "
    "the Tend repo."
)

YOLO_BYPASS_ERROR = (
    "Yolo merge mode requires the bot's effective update bypass on '{branch}' to "
    "be pull_requests_only; GitHub reported {actual}. Run `tend check --fix`."
)
YOLO_UNREADABLE_ERROR = (
    "Yolo merge mode could not read {what} for '{branch}' from GitHub after "
    "{attempts} attempts, so the run is refused rather than trusting a setting "
    "it could not confirm. This is a failed read, not a wrong setting; if it "
    "persists, check that the bot's token can read the repository's rulesets."
)
YOLO_LIFECYCLE_ERROR = (
    "Yolo merge mode requires creation and deletion of '{branch}' to remain "
    "blocked; GitHub reported {actual}. Run `tend check --fix`."
)

CONTROL_PLANE_ERROR = (
    "Yolo merge mode requires a pull-request rule on '{branch}' with fresh "
    "CODEOWNER approval that this bot cannot bypass. Run `tend check --fix` "
    "after the control-plane CODEOWNERS block is merged."
)
#: Tries per GitHub read, with a linear backoff of ``READ_BACKOFF_SECONDS``.
READ_ATTEMPTS = 3
READ_BACKOFF_SECONDS = 1


def _retrying(read: Callable[[], Any]) -> Any:
    """``read()``, tried again on a failed GitHub read before raising it."""
    for attempt in range(1, READ_ATTEMPTS + 1):
        try:
            return read()
        except _common.GH_READ_FAILED:
            if attempt == READ_ATTEMPTS:
                raise
            time.sleep(READ_BACKOFF_SECONDS * attempt)
    raise AssertionError("unreachable")


def _gh_json(*args: str) -> Any:
    return _retrying(lambda: _common.gh_json(*args))


# GitHub's CODEOWNERS search order, by the query alias each directory reads as.
CODEOWNERS_DIRECTORIES = {"github": ".github", "root": "", "docs": "docs"}
CODEOWNERS_QUERY = """
query($owner: String!, $name: String!,
      $githubTree: String!, $github: String!,
      $rootTree: String!, $root: String!,
      $docsTree: String!, $docs: String!) {
  repository(owner: $owner, name: $name) {
    githubTree: object(expression: $githubTree) { ...entries }
    github: object(expression: $github) { ...blob }
    rootTree: object(expression: $rootTree) { ...entries }
    root: object(expression: $root) { ...blob }
    docsTree: object(expression: $docsTree) { ...entries }
    docs: object(expression: $docs) { ...blob }
  }
}
fragment entries on Tree { entries { name mode } }
fragment blob on Blob { text isTruncated }
"""


def ruleset_ids(rules: Any, rule_type: str) -> list[int]:
    """The rulesets contributing ``rule_type`` to the branch, deduped."""
    if not isinstance(rules, list):
        return []
    return sorted(
        {
            rule["ruleset_id"]
            for rule in rules
            if isinstance(rule, dict)
            and rule.get("type") == rule_type
            and isinstance(rule.get("ruleset_id"), int)
        }
    )


def effective_update_bypass(rulesets: list[dict[str, Any] | None]) -> str | None:
    """Combine applying update rulesets from most to least restrictive."""
    bypasses = [
        ruleset.get("current_user_can_bypass")
        for ruleset in rulesets
        if isinstance(ruleset, dict)
    ]
    if "never" in bypasses:
        return "never"
    if any(ruleset is None for ruleset in rulesets):
        return None
    if "pull_requests_only" in bypasses:
        return "pull_requests_only"
    return "always"


def has_control_plane_review(rulesets: list[dict[str, Any] | None]) -> bool:
    """Whether one applying ruleset enforces the yolo control-plane review."""
    for ruleset in rulesets:
        if not isinstance(ruleset, dict):
            continue
        if ruleset.get("current_user_can_bypass") != "never":
            continue
        for rule in ruleset.get("rules", []):
            parameters = rule.get("parameters", {})
            if (
                rule.get("type") == "pull_request"
                and parameters.get("require_code_owner_review") is True
                and parameters.get("dismiss_stale_reviews_on_push") is True
            ):
                return True
    return False


def codeowners_text(repo: str, branch: str) -> str | None:
    """The CODEOWNERS file GitHub reads on *branch*, if it is a readable one.

    GitHub uses the first of ``.github/``, the root, and ``docs/`` holding a
    CODEOWNERS, so the first directory with that entry decides, and a bad
    entry there fails rather than falling through to the next. One query reads
    each directory's entry modes, so a symlink (``120000``) is refused where the
    Contents API would have followed it, and each candidate blob's text, which
    GitHub leaves null for binary content and flags when truncated.
    """
    owner, name = repo.split("/", 1)
    fields = [f"query={CODEOWNERS_QUERY}", f"owner={owner}", f"name={name}"]
    for alias, directory in CODEOWNERS_DIRECTORIES.items():
        path = f"{directory}/CODEOWNERS" if directory else "CODEOWNERS"
        fields += [f"{alias}Tree={branch}:{directory}", f"{alias}={branch}:{path}"]
    argv = [arg for field in fields for arg in ("-f", field)]
    # A failed read is left to raise rather than read as a missing file: a
    # rate-limited query would otherwise send the maintainer to fix a rule
    # that is in place.
    response = _gh_json("api", "graphql", *argv)
    try:
        repository = response["data"]["repository"]
        for alias in CODEOWNERS_DIRECTORIES:
            entries = (repository[f"{alias}Tree"] or {}).get("entries", [])
            modes = [
                entry["mode"] for entry in entries if entry["name"] == "CODEOWNERS"
            ]
            if not modes:
                continue
            blob = repository[alias] or {}
            text = blob.get("text")
            if (
                modes[0] not in {0o100644, 0o100755}
                or blob.get("isTruncated") is not False
                or not isinstance(text, str)
            ):
                return None
            return text
    except (KeyError, TypeError, AttributeError):
        return None
    return None


def has_valid_control_plane_codeowners(repo: str, branch: str, bot_name: str) -> bool:
    """Whether GitHub accepts Tend's final managed CODEOWNERS block."""
    content = codeowners_text(repo, branch)
    if content is None:
        return False

    block_lines = control_plane_block(content, bot_name)
    if block_lines is None:
        return False

    response = _gh_json(
        "api", f"repos/{repo}/codeowners/errors?ref={quote(branch, safe='')}"
    )
    if not isinstance(response, dict) or not isinstance(response.get("errors"), list):
        return False
    begin_line = content.splitlines().index(CODEOWNERS_BEGIN) + 1
    managed_lines = range(begin_line, begin_line + len(block_lines))
    return not any(
        not isinstance(error, dict)
        or error.get("line") is None
        or error.get("line") in managed_lines
        for error in response["errors"]
    )


def main() -> int:
    env = _common.require_env("GITHUB_REPOSITORY", "TEND_MERGE")
    repo = env["GITHUB_REPOSITORY"]
    merge = env["TEND_MERGE"]
    if merge not in {"restricted", "yolo"}:
        return _common.fail(f"Unknown Tend merge mode: {merge}")

    # The reads the gate cannot proceed without are left to raise. A red
    # gate is the safe direction, and gh's own explanation — "Bad credentials",
    # "Not Found" — is already on stderr from `_common.gh`.
    default_branch = _gh_json("api", f"repos/{repo}")["default_branch"]

    def unreadable(what: str) -> int:
        return _common.fail(
            YOLO_UNREADABLE_ERROR.format(
                what=what, branch=default_branch, attempts=READ_ATTEMPTS
            )
        )

    # A GitHub blip can answer this with an HTML page under a 200, so the parse
    # fails rather than the call: catching only the non-zero exit would abort
    # the gate on an outage, and "Report failure" keys on this step's outcome,
    # so the outage would go unrecorded as well.
    try:
        rules = _retrying(
            lambda: _common.gh_paginated(
                f"repos/{repo}/rules/branches/{default_branch}"
            )
        )
    except _common.GH_READ_FAILED:
        if merge == "yolo":
            return unreadable("the branch's rules")
        rules = None
    update_ids = ruleset_ids(rules or [], "update")
    if rules is not None and not update_ids:
        return _common.fail(NO_RULESET_ERROR.format(branch=default_branch))

    details: dict[int, dict[str, Any] | None] = {}

    def fetch(ruleset_id: int) -> dict[str, Any] | None:
        if ruleset_id in details:
            return details[ruleset_id]

        def read() -> dict[str, Any]:
            ruleset = _common.gh_json("api", f"repos/{repo}/rulesets/{ruleset_id}")
            if (
                not isinstance(ruleset, dict)
                or "current_user_can_bypass" not in ruleset
            ):
                raise _common.UnexpectedShape(
                    f"ruleset {ruleset_id}: no bypass verdict"
                )
            return ruleset

        try:
            details[ruleset_id] = _retrying(read)
        except _common.GH_READ_FAILED:
            details[ruleset_id] = None
        return details[ruleset_id]

    update_rulesets = [fetch(ruleset_id) for ruleset_id in update_ids]
    bypass = effective_update_bypass(update_rulesets) if update_ids else "always"

    if merge == "yolo":
        try:
            login, _ = _retrying(bot_identity.read)
        except _common.GH_READ_FAILED:
            return unreadable("the bot's own identity")
        if not has_valid_control_plane_codeowners(repo, default_branch, login):
            return _common.fail(CONTROL_PLANE_ERROR.format(branch=default_branch))
        if bypass is None:
            return unreadable("an update ruleset")
        if bypass != "pull_requests_only":
            return _common.fail(
                YOLO_BYPASS_ERROR.format(branch=default_branch, actual=bypass)
            )
        lifecycle = {
            rule_type: effective_update_bypass(
                [fetch(ruleset_id) for ruleset_id in ruleset_ids(rules, rule_type)]
            )
            if ruleset_ids(rules, rule_type)
            else "always"
            for rule_type in ("creation", "deletion")
        }
        if None in lifecycle.values():
            return unreadable("a creation or deletion ruleset")
        unsafe_lifecycle = {
            rule_type: actual
            for rule_type, actual in lifecycle.items()
            if actual not in {"never", "pull_requests_only"}
        }
        if unsafe_lifecycle:
            actual = ", ".join(
                f"{rule_type}={level}" for rule_type, level in unsafe_lifecycle.items()
            )
            return _common.fail(
                YOLO_LIFECYCLE_ERROR.format(branch=default_branch, actual=actual)
            )
        pull_request_rulesets = [
            fetch(ruleset_id) for ruleset_id in ruleset_ids(rules, "pull_request")
        ]
        if not has_control_plane_review(pull_request_rulesets):
            if None in pull_request_rulesets:
                return unreadable("a pull-request ruleset")
            return _common.fail(CONTROL_PLANE_ERROR.format(branch=default_branch))
        print(
            "Security preflight passed: yolo may merge pull requests, direct "
            f"pushes to '{default_branch}' are blocked, and control-plane "
            "changes require maintainer approval",
            flush=True,
        )
        return 0

    if bypass == "never":
        print(
            "Security preflight passed: bot cannot bypass the restrict-updates "
            f"ruleset on '{default_branch}'",
            flush=True,
        )
        return 0
    if any(
        isinstance(ruleset, dict) and ruleset.get("current_user_can_bypass") != "never"
        for ruleset in update_rulesets
    ):
        return _common.fail(BYPASS_ERROR.format(branch=default_branch))

    # The listing, or every update ruleset in it, could not be read: fall back
    # to requiring that the branch is protected at all.
    branch = _gh_json("api", f"repos/{repo}/branches/{default_branch}")
    if branch.get("protected") is not True:
        return _common.fail(UNPROTECTED_ERROR.format(branch=default_branch))
    print(
        f"Security preflight passed: default branch '{default_branch}' is protected",
        flush=True,
    )
    return 0
