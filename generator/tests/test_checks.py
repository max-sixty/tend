"""Tests for security checks module."""

from __future__ import annotations

import base64
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

import pytest
from click.testing import CliRunner
from tend.checks import (
    ROLE_ID_ADMIN,
    ROLE_ID_MAINTAIN,
    ROLE_ID_WRITE,
    CheckResult,
    OwnerLookupError,
    _control_plane_ruleset,
    _list_org_secrets,
    _restrict_updates_ruleset,
    apply_accepted,
    check_actions_event_policy,
    check_bot_permission,
    check_branch_protection,
    check_control_plane_codeowners,
    check_control_plane_ruleset,
    check_credential_environments,
    check_environment,
    check_environment_deployments,
    check_immutable_releases,
    check_memory_gist_repository,
    check_repo_secret_allowlist,
    check_secrets,
    check_tag_protection,
    check_yolo_workflows,
    detect_canonical_owner,
    detect_repo,
    fix_actions_event_policy,
    fix_branch_protection,
    fix_environment,
    fix_immutable_releases,
    fix_tag_protection,
    operational_refs,
    run_all_checks,
    update_ruleset_bypass,
)
from tend.cli import main
from tend.config import (
    ANTHROPIC_API_KEY_SECRET,
    BOT_TOKEN_SECRET,
    CLAUDE_TOKEN_SECRET,
    CODEX_AUTH_SECRET,
    CODEX_REFRESH_AUTH_SECRET,
    CODEX_REFRESH_ENVIRONMENT,
    CODEX_REFRESH_PAT_SECRET,
    MEMORY_GIST_SECRET,
    OPENAI_KEY_SECRET,
    STANDARD_WORKFLOWS,
    CodexConfig,
    Config,
    WorkflowConfig,
)
from tend.workflows import CONTROL_PLANE_PATHS, TEND_ENVIRONMENT, generate_all

from tests import GH_PREAMBLE, fake_bin, tool_path


def _config(
    *,
    bot_name: str = "bot",
    default_branch: str = "main",
    protected_branches: list[str] | None = None,
    harness: str = "claude",
    model: str = "opus",
    memory_gist: bool = False,
    merge: str = "restricted",
    workflows: dict[str, WorkflowConfig] | None = None,
    codex: CodexConfig | None = None,
) -> Config:
    """Build a Config for tests without hand-listing every positional arg."""
    return Config(
        bot_name=bot_name,
        default_branch=default_branch,
        protected_branches=protected_branches or [],
        harness=harness,
        model=model,
        effort="",
        setup=[],
        workflows=workflows or {},
        codex=codex or CodexConfig(),
        memory_gist=memory_gist,
        merge=merge,
    )


def _make_completed(
    stdout: str = "", stderr: str = "", returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _url(args: tuple[str, ...]) -> str:
    """The API path in a `_gh` call, wherever flags put it.

    A `graphql` call carries no path, so it answers with its subcommand.
    """
    return next((a for a in args if a.startswith(("repos/", "orgs/"))), args[1])


def _secret_names(*names: str) -> str:
    """A secrets listing in the shape every caller reads: one name per line,
    which is what `--jq` under `--paginate` emits."""
    return "".join(f"{n}\n" for n in names)


def _environment_listing(*environments: str | dict) -> str:
    """An environment listing as `--jq '.environments[]'` prints it: one full
    environment object per line. A bare string is an environment of that name
    with nothing else set."""
    return "".join(
        json.dumps({"name": env} if isinstance(env, str) else env) + "\n"
        for env in environments
    )


def _ruleset_listing(*rulesets: tuple) -> str:
    """A ruleset listing as `--jq '.[]'` prints it: one summary per line, from
    `(id, name)` or `(id, name, target)`, each an active repository ruleset
    (target `branch` unless given)."""
    return "".join(
        json.dumps(
            {
                "id": ruleset[0],
                "name": ruleset[1],
                "target": ruleset[2] if len(ruleset) > 2 else "branch",
                "enforcement": "active",
                "source_type": "Repository",
                "source": "owner/repo",
            }
        )
        + "\n"
        for ruleset in rulesets
    )


def _write_config(tmp_path: Path, content: str = "bot_name: test-bot") -> Path:
    cfg = tmp_path / ".config" / "tend.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(content)
    return cfg


def _make_branch_rules(
    *rule_types: str,
    ruleset_id: int | None = 1,
    source_type: str = "Repository",
    source: str = "owner/repo",
) -> str:
    """Build a branch-rules listing as `gh api --paginate --slurp` returns
    /rules/branches/{branch}: an array of pages, here one."""
    rule: dict[str, object]
    rules = []
    for t in rule_types:
        rule = {"type": t, "ruleset_source_type": source_type, "ruleset_source": source}
        if ruleset_id is not None:
            rule["ruleset_id"] = ruleset_id
        rules.append(rule)
    return json.dumps([rules])


def _workflow_tree(workflows: dict[str, str | None]) -> str:
    """The GraphQL response `_fetch_workflow_files` reads.

    A None value is a blob GitHub served without text, which the check reports
    as unread rather than empty.
    """
    entries = [
        {"name": name, "type": "blob", "object": {} if text is None else {"text": text}}
        for name, text in workflows.items()
    ]
    return json.dumps({"data": {"repository": {"object": {"entries": entries}}}})


def _login_response(login: str | None) -> subprocess.CompletedProcess[str]:
    """What the `user` endpoint answers: `login`, or returncode=1 if None."""
    if login is None:
        return _make_completed(returncode=1)
    return _make_completed(f"{login}\n")


def _org_secret_gh(*names: str):
    """The repo's already-filtered org-secret names, as gh's --jq emits them."""

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        url = _url(args)
        if url == "repos/acme/widget":
            return _make_completed("Organization\n")
        if url == "repos/acme/widget/actions/organization-secrets":
            return _make_completed(_secret_names(*names))
        if url in {
            "repos/acme/widget/actions/secrets",
            "repos/acme/widget/environments/tend/secrets",
        }:
            return _make_completed("")
        raise AssertionError(f"Unexpected endpoint: {url}")

    return fake


def _role_actor(actor_id: int) -> dict[str, object]:
    """A `bypass_actors` entry granting a base repository role."""
    return {
        "actor_id": actor_id,
        "actor_type": "RepositoryRole",
        "bypass_mode": "exempt",
    }


def _gh_ruleset(
    rules: str,
    bypass_actors: list[dict[str, object]] | None,
    user_id: int | None = None,
    ruleset_json: str | None = None,
    login: str | None = None,
) -> object:
    """Build a `_gh` fake serving the calls `update_ruleset_bypass` makes:
    `/rules/branches/<branch>` returns `rules`; `/rulesets/<id>` returns a ruleset
    with `bypass_actors` (or `ruleset_json` verbatim if given, or returncode=1 if
    both are None); `users/<login>` returns `user_id`; `user` returns `login`
    (each returncode=1 if None)."""

    def fake(*args: str, **kwargs: object) -> subprocess.CompletedProcess[str] | None:
        if args[1] == "user":
            return _login_response(login)
        if "/rules/branches/" in _url(args):
            return _make_completed(rules)
        if args[1].startswith("users/"):
            if user_id is None:
                return _make_completed(returncode=1)
            return _make_completed(f"{user_id}\n")
        if ruleset_json is not None:
            return _make_completed(ruleset_json)
        if bypass_actors is None:
            return _make_completed(returncode=1)
        # Real responses always carry `current_user_can_bypass`; these
        # fixtures imply an admin caller reading the full list, whose own
        # verdict is "always" — exercised so the identity gate is what keeps
        # the inference path governing when the login isn't the bot's.
        return _make_completed(
            json.dumps(
                {"bypass_actors": bypass_actors, "current_user_can_bypass": "always"}
            )
        )

    return fake


# ---------------------------------------------------------------------------
# detect_repo
# ---------------------------------------------------------------------------


def test_detect_repo_success() -> None:
    with patch("tend.checks._gh", return_value=_make_completed("owner/repo\n")):
        assert detect_repo() == "owner/repo"


def test_detect_repo_failure() -> None:
    with patch("tend.checks._gh", return_value=_make_completed(returncode=1)):
        assert detect_repo() is None


def test_detect_repo_no_gh() -> None:
    with patch("tend.checks._gh", return_value=None):
        assert detect_repo() is None


# ---------------------------------------------------------------------------
# detect_canonical_owner
# ---------------------------------------------------------------------------


def _gh_for(repo: str, api_body: dict | None) -> object:
    """Build a `_gh` fake: `gh repo view` returns `repo`; `gh api repos/<repo>`
    returns `api_body` as JSON (or returncode=1 if None)."""

    def fake(*args: str, **kwargs: object) -> subprocess.CompletedProcess[str] | None:
        if args[0] == "repo" and args[1] == "view":
            return _make_completed(f"{repo}\n")
        if args[0] == "api" and args[1].startswith("repos/"):
            if api_body is None:
                return _make_completed(returncode=1)
            return _make_completed(json.dumps(api_body) + "\n")
        return _make_completed(returncode=1)

    return fake


def test_detect_canonical_owner_non_fork() -> None:
    """Non-fork repo: API returns fork=false; use .owner.login."""
    body = {"fork": False, "owner": {"login": "PRQL"}, "source": None}
    with patch("tend.checks._gh", side_effect=_gh_for("PRQL/prql", body)):
        assert detect_canonical_owner() == "PRQL"


def test_detect_canonical_owner_uses_explicit_repo() -> None:
    body = {"fork": False, "owner": {"login": "PRQL"}, "source": None}

    def fake(*args: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert args[:2] == ("api", "repos/PRQL/prql")
        return _make_completed(json.dumps(body))

    with patch("tend.checks._gh", side_effect=fake):
        assert detect_canonical_owner("PRQL/prql") == "PRQL"


def test_detect_canonical_owner_walks_to_source_for_fork() -> None:
    """Fork-of-canonical (cloned-fork-only setup): use .source.owner.login
    so the guard matches the canonical, not whoever is running `tend init`."""
    body = {
        "fork": True,
        "owner": {"login": "max-sixty"},
        "source": {"owner": {"login": "PRQL"}},
    }
    with patch("tend.checks._gh", side_effect=_gh_for("max-sixty/prql", body)):
        assert detect_canonical_owner() == "PRQL"


def test_detect_canonical_owner_chained_fork_uses_source_not_parent() -> None:
    """Chained forks (alice → bob → canonical): .source is the root, so
    one API call resolves correctly without walking parent links."""
    body = {
        "fork": True,
        "owner": {"login": "alice"},
        "source": {"owner": {"login": "canonical-org"}},
    }
    with patch("tend.checks._gh", side_effect=_gh_for("alice/repo", body)):
        assert detect_canonical_owner() == "canonical-org"


def test_detect_canonical_owner_no_gh() -> None:
    """When `gh` isn't installed, both calls return None — degrade to None
    so cli.init warns rather than shipping an empty/wrong owner string."""
    with patch("tend.checks._gh", return_value=None):
        assert detect_canonical_owner() is None


def test_detect_canonical_owner_api_failure_raises() -> None:
    """If `gh repo view` works but the API call fails (rate limit, auth,
    network), raise rather than answer. The view's possibly-fork owner would
    make the guard a silent no-op on canonical, and None would make `init`
    drop a guard the committed workflows carry."""
    with (
        patch("tend.checks._gh", side_effect=_gh_for("max-sixty/prql", None)),
        pytest.raises(OwnerLookupError, match="repos/max-sixty/prql"),
    ):
        detect_canonical_owner()


# ---------------------------------------------------------------------------
# check_branch_protection
# ---------------------------------------------------------------------------


def test_branch_protected() -> None:
    """Protected via a restrict-updates ruleset the bot can't bypass."""
    branch_rules = _make_branch_rules("creation", "update", "deletion")
    ruleset = json.dumps({"bypass_actors": [_role_actor(ROLE_ID_ADMIN)]})

    def fake_gh(*args, **kwargs):
        url = _url(args)
        if "rules/branches" in url:
            return _make_completed(branch_rules)
        if "/rulesets/" in url:
            return _make_completed(ruleset)
        return _make_completed("true\n")

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_branch_protection("owner/repo", "main", "my-bot")
    assert result.passed is True
    assert "cannot update" in result.message


def test_branch_not_protected() -> None:
    with patch("tend.checks._gh", return_value=_make_completed("false\n")):
        result = check_branch_protection("owner/repo", "main", "my-bot")
    assert result.passed is False
    assert "NOT protected" in result.message


@pytest.mark.parametrize("missing", ["creation", "deletion"])
def test_branch_protection_requires_complete_lifecycle(missing: str) -> None:
    def fake(*args, **kwargs):
        url = _url(args)
        if "rules/branches" in url:
            return _make_completed(
                _make_branch_rules(
                    *(t for t in ("creation", "update", "deletion") if t != missing)
                )
            )
        if "/rulesets/" in url:
            return _make_completed(
                json.dumps({"bypass_actors": [_role_actor(ROLE_ID_ADMIN)]})
            )
        return _make_completed("true\n")

    with patch("tend.checks._gh", side_effect=fake):
        result = check_branch_protection("owner/repo", "main", "my-bot")
    assert result.passed is False
    assert missing in result.message


def test_branch_protection_api_error() -> None:
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(returncode=1, stderr="Not Found"),
    ):
        result = check_branch_protection("owner/repo", "main", "my-bot")
    assert result.passed is None
    assert "API error" in result.message


def test_branch_protection_no_gh() -> None:
    with patch("tend.checks._gh", return_value=None):
        result = check_branch_protection("owner/repo", "main", "my-bot")
    assert result.passed is None


def test_branch_protected_ruleset_inconclusive_skips() -> None:
    """Branch is protected, ruleset check inconclusive → SKIP not FAIL."""

    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url == "repos/owner/repo/branches/main" and ".protected" in args:
            return _make_completed("true\n")
        if "rules/branches" in url:
            return _make_completed(returncode=1, stderr="HTTP 403")
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_branch_protection("owner/repo", "main", "my-bot")
    assert result.passed is None
    assert "could not verify that the bot cannot bypass" in result.message


def test_branch_protected_without_an_update_rule_fails() -> None:
    """A branch protected by required reviews alone carries no update rule, and
    reviews don't restrict the bot: its own approval counts on a PR someone
    else opened, and it holds write, so it can then merge that PR."""

    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url == "repos/owner/repo/branches/main" and ".protected" in args:
            return _make_completed("true\n")
        if "rules/branches" in url:
            return _make_completed(_make_branch_rules("pull_request"))
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_branch_protection("owner/repo", "main", "my-bot")
    assert result.passed is False
    assert "bot can still merge" in result.message


# `gh` stand-in for the one test that runs `_gh` for real rather than patching
# it. Colorizes only the bodies real `gh` paints — it pretty-prints a JSON
# object or array and leaves a scalar `--jq` result alone — so a fake body that
# survives is one the guard actually had to clear.
FAKE_GH_PROTECTION = (
    GH_PREAMBLE
    + r"""
case "$*" in
  *"rules/branches/main"*)
    emit '[{"type":"creation","ruleset_id":1},{"type":"update","ruleset_id":1},{"type":"deletion","ruleset_id":1}]'
    ;;
  *"rulesets/1"*)
    emit '{"bypass_actors":[{"actor_id":5,"actor_type":"RepositoryRole","bypass_mode":"exempt"}]}'
    ;;
  *"branches/main"*".protected"*)
    printf 'true\n'
    ;;
  *)
    exit 1
    ;;
esac
"""
)


def test_branch_protection_survives_a_colour_forcing_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`gh` ranks a forced colour setting above `NO_COLOR` and paints a piped
    body, so without the guard in `_gh` every JSON read here fails to decode,
    and the audit could not verify the repo's primary security boundary."""
    bindir = fake_bin(tmp_path, gh=FAKE_GH_PROTECTION)
    monkeypatch.setenv("PATH", tool_path(bindir))
    monkeypatch.setenv("GH_CALLS", str(tmp_path / "gh-calls.log"))
    monkeypatch.setenv("CLICOLOR_FORCE", "1")

    result = check_branch_protection("owner/repo", "main", "my-bot")

    assert result.passed is True
    assert "cannot update" in result.message


def test_branch_protection_result_name_includes_branch() -> None:
    """Each branch gets a distinct check name for identification."""
    with patch("tend.checks._gh", return_value=_make_completed("false\n")):
        main_result = check_branch_protection("owner/repo", "main", "my-bot")
        v1_result = check_branch_protection("owner/repo", "v1", "my-bot")
    assert main_result.name == "branch-protection:main"
    assert v1_result.name == "branch-protection:v1"


def test_yolo_branch_requires_pull_request_only_bypass() -> None:
    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url.endswith("branches/main") and ".protected" in args:
            return _make_completed("true\n")
        if "/rules/branches/" in url:
            return _make_completed(_make_branch_rules("creation", "update", "deletion"))
        if "/rulesets/" in url:
            return _make_completed(
                json.dumps({"current_user_can_bypass": "pull_requests_only"})
            )
        if url == "user":
            return _make_completed("my-bot\n")
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_branch_protection(
            "owner/repo",
            "main",
            "my-bot",
            expected_bypass="pull_requests_only",
        )

    assert result.passed is True
    assert "cannot push directly" in result.message


def test_yolo_branch_rejects_direct_push_bypass() -> None:
    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url.endswith("branches/main") and ".protected" in args:
            return _make_completed("true\n")
        if "/rules/branches/" in url:
            return _make_completed(_make_branch_rules("update"))
        if "/rulesets/" in url:
            return _make_completed(json.dumps({"current_user_can_bypass": "always"}))
        if url == "user":
            return _make_completed("my-bot\n")
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_branch_protection(
            "owner/repo",
            "main",
            "my-bot",
            expected_bypass="pull_requests_only",
        )

    assert result.passed is False
    assert "push directly" in result.message


def test_restricted_branch_rejects_remaining_yolo_bypass_without_classic_protection() -> (
    None
):
    """A yolo→restricted transition must not accept `.protected` and leave the
    bot's pull-request-only ruleset bypass installed."""

    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url.endswith("branches/main") and ".protected" in args:
            return _make_completed("true\n")
        if "/rules/branches/" in url:
            return _make_completed(_make_branch_rules("creation", "update", "deletion"))
        if "/rulesets/" in url:
            return _make_completed(
                json.dumps({"current_user_can_bypass": "pull_requests_only"})
            )
        if url == "user":
            return _make_completed("my-bot\n")
        if url.endswith("branches/main/protection"):
            return _make_completed(returncode=1, stderr="HTTP 404")
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_branch_protection("owner/repo", "main", "my-bot")

    assert result.passed is False
    assert "still gives the bot a ruleset bypass" in result.message


def test_protected_branch_requires_creation_and_deletion_rules() -> None:
    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url.endswith("branches/release") and ".protected" in args:
            return _make_completed("true\n")
        if "/rules/branches/" in url:
            return _make_completed(_make_branch_rules("update"))
        if "/rulesets/" in url:
            return _make_completed(json.dumps({"current_user_can_bypass": "never"}))
        if url == "user":
            return _make_completed("my-bot\n")
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_branch_protection("owner/repo", "release", "my-bot")

    assert result.passed is False
    assert "lets the bot create or delete the ref" in result.message


@pytest.mark.parametrize("mode, passed", [(0o100644, True), (0o120000, False)])
def test_control_plane_codeowners_requires_regular_file(
    mode: int, passed: bool
) -> None:
    content = (
        "* @maintainers\n\n"
        "# BEGIN tend control plane\n"
        "/.github/** @octocat\n"
        "/.config/tend.yaml @octocat\n"
        "/CODEOWNERS @octocat\n"
        "/docs/CODEOWNERS @octocat\n"
        "**/CLAUDE.md @octocat\n"
        "**/CLAUDE.local.md @octocat\n"
        "**/AGENTS.md @octocat\n"
        "**/AGENTS.override.md @octocat\n"
        "**/.claude @octocat\n"
        "**/.claude/** @octocat\n"
        "**/.agents @octocat\n"
        "**/.agents/** @octocat\n"
        "# END tend control plane\n"
    )
    content = content.replace("@octocat\n", "@octocat @bob\n")

    def fake_gh(*args, **kwargs):
        if _url(args) == "graphql":
            return _make_completed(
                json.dumps(
                    {
                        "data": {
                            "repository": {
                                "object": {
                                    "entries": [{"name": "CODEOWNERS", "mode": mode}]
                                }
                            }
                        }
                    }
                )
            )
        if "/codeowners/errors" in _url(args):
            return _make_completed('{"errors": []}')
        if ".github/CODEOWNERS" in _url(args):
            encoded = base64.b64encode(content.encode()).decode()
            return _make_completed(json.dumps({"content": encoded}))
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_control_plane_codeowners("owner/repo", "main", "my-bot")

    assert result.passed is passed


def test_control_plane_codeowners_does_not_skip_an_unreadable_higher_priority_file() -> (
    None
):
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(returncode=1, stderr="HTTP 500"),
    ):
        result = check_control_plane_codeowners("owner/repo", "main", "my-bot")

    assert result.passed is None
    assert ".github/CODEOWNERS" in result.message


def test_control_plane_codeowners_falls_through_an_absent_higher_priority_file() -> (
    None
):
    content = (
        "# BEGIN tend control plane\n"
        + "".join(f"{path} @octocat\n" for path in CONTROL_PLANE_PATHS)
        + "# END tend control plane\n"
    )

    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url == "graphql":
            return _make_completed(
                json.dumps(
                    {
                        "data": {
                            "repository": {
                                "object": {
                                    "entries": [
                                        {"name": "CODEOWNERS", "mode": 0o100644}
                                    ]
                                }
                            }
                        }
                    }
                )
            )
        if url.endswith("contents/.github/CODEOWNERS?ref=main"):
            return _make_completed(returncode=1, stderr="gh: Not Found (HTTP 404)")
        if url.endswith("contents/CODEOWNERS?ref=main"):
            encoded = base64.b64encode(content.encode()).decode()
            return _make_completed(json.dumps({"content": encoded}))
        if url.endswith("codeowners/errors?ref=main"):
            return _make_completed('{"errors": []}')
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = check_control_plane_codeowners("owner/repo", "main", "my-bot")

    assert result.passed is True
    assert result.message.startswith("CODEOWNERS gives")


def test_control_plane_codeowners_rejects_the_bot_as_owner() -> None:
    from tend.workflows import control_plane_block

    content = (
        "# BEGIN tend control plane\n"
        + "".join(f"{path} @octocat @my-bot\n" for path in CONTROL_PLANE_PATHS)
        + "# END tend control plane\n"
    )
    assert control_plane_block(content, "my-bot") is None


def test_control_plane_ruleset_must_not_be_bypassable_by_bot() -> None:
    branch_rules = _make_branch_rules("pull_request", ruleset_id=8)
    detail = json.dumps(
        {
            "current_user_can_bypass": "pull_requests_only",
            "rules": [
                {
                    "type": "pull_request",
                    "parameters": {
                        "require_code_owner_review": True,
                        "dismiss_stale_reviews_on_push": True,
                    },
                }
            ],
        }
    )
    fake = _gh_ruleset(branch_rules, None, ruleset_json=detail, login="my-bot")

    with patch("tend.checks._gh", side_effect=fake):
        result = check_control_plane_ruleset("owner/repo", "main", "my-bot")

    assert result.passed is False


# ---------------------------------------------------------------------------
# update_ruleset_bypass
# ---------------------------------------------------------------------------


def test_no_rules_for_branch() -> None:
    """No rules at all for this branch → absent."""
    with patch("tend.checks._gh", return_value=_make_completed("[]\n")):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "absent"


def test_update_rule_present() -> None:
    """Update rule whose ruleset only admins bypass → never."""
    fake = _gh_ruleset(_make_branch_rules("update"), [_role_actor(ROLE_ID_ADMIN)])
    with patch("tend.checks._gh", side_effect=fake) as gh:
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"
    assert any(c.args[-1] == "repos/owner/repo/rulesets/1" for c in gh.call_args_list)


def test_org_ruleset_read_via_repo_endpoint() -> None:
    """The repo-scoped endpoint serves org-sourced rulesets too."""
    fake = _gh_ruleset(
        _make_branch_rules("update", source_type="Organization", source="owner"),
        [_role_actor(ROLE_ID_ADMIN)],
    )
    with patch("tend.checks._gh", side_effect=fake) as gh:
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"
    assert any(c.args[-1] == "repos/owner/repo/rulesets/1" for c in gh.call_args_list)


def test_ruleset_bypass_list_not_visible() -> None:
    """GitHub omits `bypass_actors` below ruleset-admin → unverifiable, not empty.

    Reading the missing key as an empty list would report "nobody bypasses" —
    a false pass for exactly the caller who can't see the danger. And
    `current_user_can_bypass` is evaluated against the caller, so when the
    caller is not the bot, its "never" proves nothing about the bot.
    """
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        None,
        ruleset_json=json.dumps({"current_user_can_bypass": "never"}),
        login="a-maintainer",
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_ruleset_bypass_withheld_but_caller_is_bot() -> None:
    """Running as the bot, GitHub's own bypass evaluation answers what the
    withheld list cannot: "never" is the ruleset keeping the caller — the
    bot — out. The login matches casefolded, like every identity test here —
    GitHub logins are case-insensitive."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        None,
        ruleset_json=json.dumps({"current_user_can_bypass": "never"}),
        login="My-Bot",
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"


def test_ruleset_bot_that_can_bypass_is_not_blocked() -> None:
    """The bot's own "always" outranks a bypass list naming only roles above
    write: a bot holding admin (the integration fixture's shape) walks
    through a ruleset the actor-list inference would credit."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        None,
        ruleset_json=json.dumps(
            {
                "current_user_can_bypass": "always",
                "bypass_actors": [_role_actor(ROLE_ID_ADMIN)],
            }
        ),
        login="my-bot",
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "always"


def test_only_non_update_rules() -> None:
    """Branch has rules but none are update → absent."""
    data = _make_branch_rules("deletion", "required_linear_history")
    with patch("tend.checks._gh", return_value=_make_completed(data)):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "absent"


def test_update_rule_among_others() -> None:
    """Update rule mixed with other rules → never."""
    fake = _gh_ruleset(
        _make_branch_rules("deletion", "update", "required_signatures"),
        [_role_actor(ROLE_ID_ADMIN)],
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"


def test_update_rule_bypassed_by_write() -> None:
    """A write-role bypass defeats the update rule — the bot holds write.

    This is the hole the check missed: the rule is present and the branch looks
    protected, but the bot can merge anyway.
    """
    fake = _gh_ruleset(_make_branch_rules("update"), [_role_actor(ROLE_ID_WRITE)])
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "always"


def test_update_rule_maintain_bypass_ok() -> None:
    """Maintain outranks the bot's write, so a maintain bypass still protects."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        [_role_actor(ROLE_ID_ADMIN), _role_actor(ROLE_ID_MAINTAIN)],
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"


def test_update_rule_org_admin_bypass_ok() -> None:
    """OrganizationAdmin isn't a repository role but still outranks the bot."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        [{"actor_type": "OrganizationAdmin", "actor_id": None}],
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"


def test_update_rule_bot_user_bypass() -> None:
    """A user exemption naming the bot is an explicit grant of the merge.

    Without resolving the bot's login to its id this reads as unverifiable, and
    an unverifiable check exits 0 — so the misconfiguration would pass.
    """
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        [{"actor_type": "User", "actor_id": 999, "bypass_mode": "exempt"}],
        user_id=999,
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "always"


def test_update_rule_other_user_bypass_ok() -> None:
    """A user exemption naming someone else doesn't let the bot through."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        [{"actor_type": "User", "actor_id": 12345}],
        user_id=999,
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"


def test_update_rule_user_bypass_unresolvable_login() -> None:
    """If the bot's login won't resolve, a user exemption stays unverifiable."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        [{"actor_type": "User", "actor_id": 999}],
        user_id=None,
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_update_rule_team_bypass_unresolved() -> None:
    """A team bypass could contain the bot; membership isn't visible → None."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        [{"actor_type": "Team", "actor_id": 42}],
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_update_rule_write_bypass_beats_unresolved() -> None:
    """A definite write bypass outweighs an unresolvable actor in the same list."""
    fake = _gh_ruleset(
        _make_branch_rules("update"),
        [{"actor_type": "Team", "actor_id": 42}, _role_actor(ROLE_ID_WRITE)],
    )
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "always"


def test_update_rule_no_bypass_actors() -> None:
    """An empty bypass list means nobody bypasses → protected."""
    fake = _gh_ruleset(_make_branch_rules("update"), [])
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"


def test_update_rule_ruleset_unreadable() -> None:
    """Update rule present but its ruleset can't be read → None, not a pass."""
    fake = _gh_ruleset(_make_branch_rules("update"), None)
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_update_rule_without_ruleset_id() -> None:
    """An update rule we can't trace to a ruleset is unverified, not absent."""
    fake = _gh_ruleset(_make_branch_rules("update", ruleset_id=None), None)
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_branch_rules_api_error() -> None:
    """API error → None (inconclusive)."""
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(returncode=1, stderr="Not Found"),
    ):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_branch_rules_no_gh() -> None:
    """gh CLI not found → None (can't check either endpoint)."""
    with patch("tend.checks._gh", return_value=None):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_branch_rules_non_list_response() -> None:
    """API returns a JSON object instead of an array → None."""
    with patch(
        "tend.checks._gh",
        return_value=_make_completed('{"message": "Not Found"}'),
    ):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_branch_rules_page_that_is_not_a_list() -> None:
    """One page answered with an error object leaves the listing unread → None,
    rather than a listing that happens to lack the update rule."""
    pages = json.dumps([[{"type": "deletion", "ruleset_id": 2}], {"message": "502"}])
    with patch("tend.checks._gh", return_value=_make_completed(pages)):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") is None


def test_update_rule_on_a_later_page() -> None:
    """The listing serves 30 rules a page; an update rule past the first page
    still protects the branch."""
    first = [{"type": "required_signatures", "ruleset_id": 2}] * 30
    pages = json.dumps([first, [{"type": "update", "ruleset_id": 1}]])
    fake = _gh_ruleset(pages, [_role_actor(ROLE_ID_ADMIN)])
    with patch("tend.checks._gh", side_effect=fake):
        assert update_ruleset_bypass("owner/repo", "main", "my-bot") == "never"


# ---------------------------------------------------------------------------
# _restrict_updates_ruleset
# ---------------------------------------------------------------------------


def test_ruleset_default_branch_only() -> None:
    """No extra branches — ruleset targets only ~DEFAULT_BRANCH."""
    body = json.loads(_restrict_updates_ruleset([]))
    assert body["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]


def test_ruleset_with_extra_branches() -> None:
    """Extra branches are added as refs/heads/<name> patterns."""
    body = json.loads(_restrict_updates_ruleset(["release", "staging"]))
    assert body["conditions"]["ref_name"]["include"] == [
        "~DEFAULT_BRANCH",
        "refs/heads/release",
        "refs/heads/staging",
    ]


def test_yolo_merge_ruleset_grants_bot_pull_request_bypass_only() -> None:
    body = json.loads(
        _restrict_updates_ruleset([], bot_id=99, bot_bypass_mode="pull_request")
    )
    assert body["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]
    assert body["bypass_actors"][-1] == {
        "actor_id": 99,
        "actor_type": "User",
        "bypass_mode": "pull_request",
    }
    assert [rule["type"] for rule in body["rules"]] == [
        "creation",
        "update",
        "deletion",
    ]


def test_control_plane_ruleset_requires_fresh_codeowner_review() -> None:
    body = json.loads(_control_plane_ruleset())
    rule = body["rules"][0]
    assert rule["parameters"]["required_approving_review_count"] == 0
    assert rule["parameters"]["require_code_owner_review"] is True
    assert rule["parameters"]["dismiss_stale_reviews_on_push"] is True
    assert body["bypass_actors"] == [_role_actor(ROLE_ID_ADMIN)]


# ---------------------------------------------------------------------------
# check_bot_permission
# ---------------------------------------------------------------------------


def _permission_response(
    role_name: str, *, admin: bool = False, maintain: bool = False
) -> str:
    """The /collaborators/{user}/permission response, trimmed to what's read."""
    return json.dumps(
        {
            "permission": "admin" if admin else "write",
            "role_name": role_name,
            "user": {
                "permissions": {"admin": admin, "maintain": maintain, "push": True}
            },
        }
    )


def test_bot_write_permission() -> None:
    resp = _permission_response("write")
    with patch("tend.checks._gh", return_value=_make_completed(resp)):
        result = check_bot_permission("owner/repo", "my-bot")
    assert result.passed is True
    assert "write" in result.message


def test_bot_admin_permission() -> None:
    resp = _permission_response("admin", admin=True, maintain=True)
    with patch("tend.checks._gh", return_value=_make_completed(resp)):
        result = check_bot_permission("owner/repo", "my-bot")
    assert result.passed is False
    assert "admin" in result.message
    assert "bypass" in result.message


def test_bot_maintain_permission() -> None:
    """Maintain bypasses the merge restriction, so the bot must not hold it.

    The legacy `.permission` field reports a maintain collaborator as "write",
    which is why the check reads the `permissions` booleans instead.
    """
    resp = _permission_response("maintain", maintain=True)
    with patch("tend.checks._gh", return_value=_make_completed(resp)):
        result = check_bot_permission("owner/repo", "my-bot")
    assert result.passed is False
    assert "maintain" in result.message
    assert "bypass" in result.message


def test_bot_custom_role_with_maintain_fails() -> None:
    """A custom role is judged by its capabilities, not its name.

    Its `role_name` matches no base role, so only the `permissions` booleans
    reveal that it can bypass.
    """
    resp = _permission_response("release-manager", maintain=True)
    with patch("tend.checks._gh", return_value=_make_completed(resp)):
        result = check_bot_permission("owner/repo", "my-bot")
    assert result.passed is False
    assert "release-manager" in result.message


def test_bot_permission_403() -> None:
    with patch(
        "tend.checks._gh", return_value=_make_completed(returncode=1, stderr="HTTP 403")
    ):
        result = check_bot_permission("owner/repo", "my-bot")
    assert result.passed is None
    assert "admin access" in result.message


def test_bot_permission_404_wrong_username() -> None:
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(returncode=1, stderr="HTTP 404 Not Found"),
    ):
        result = check_bot_permission("owner/repo", "typo-bot")
    assert result.passed is None
    assert "not found" in result.message.lower()
    assert "typo-bot" in result.message


# ---------------------------------------------------------------------------
# check_secrets
# ---------------------------------------------------------------------------


def test_secrets_present() -> None:
    with patch(
        "tend.checks._gh",
        return_value=_make_completed("TEND_BOT_TOKEN\nCLAUDE_CODE_OAUTH_TOKEN\n"),
    ):
        result = check_secrets(
            "owner/repo", ["TEND_BOT_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"]
        )
    assert result.passed is True


def test_secrets_missing() -> None:
    with patch("tend.checks._gh", return_value=_make_completed("TEND_BOT_TOKEN\n")):
        result = check_secrets(
            "owner/repo", ["TEND_BOT_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"]
        )
    assert result.passed is False
    assert "CLAUDE_CODE_OAUTH_TOKEN" in result.message


def test_secrets_missing_with_org_403_hint() -> None:
    """When org secrets return 403 and secrets are missing, include the hint."""
    with (
        patch("tend.checks._gh", return_value=_make_completed("TEND_BOT_TOKEN\n")),
        patch("tend.checks._list_org_secrets", return_value=(None, True)),
    ):
        result = check_secrets(
            "owner/repo", ["TEND_BOT_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"]
        )
    assert result.passed is False
    assert "CLAUDE_CODE_OAUTH_TOKEN" in result.message
    assert "repo scope" in result.message
    assert "Secrets read permission" in result.message


def test_secrets_org_level_copy_fails() -> None:
    """An org-level copy must fail, not stand in for the environment: the
    environment cannot gate an org secret, so any workflow the bot pushes
    reads it — and every workflow keeps working, so the failure has to name
    the copy or the exposure stays invisible."""

    with patch(
        "tend.checks._gh",
        side_effect=_org_secret_gh("TEND_BOT_TOKEN"),
    ):
        result = check_secrets("acme/widget", ["TEND_BOT_TOKEN"])
    assert result.passed is False
    assert "org level" in result.message


def test_secrets_api_error() -> None:
    with patch(
        "tend.checks._gh", return_value=_make_completed(returncode=1, stderr="HTTP 403")
    ):
        result = check_secrets("owner/repo", ["TEND_BOT_TOKEN"])
    assert result.passed is None


def test_secrets_reads_every_page_of_the_environment() -> None:
    """An Actions secrets endpoint serves 30 per page. Reading only the first
    reports a secret that is present as missing, failing a correctly set up
    repo."""
    calls: list[tuple[str, ...]] = []

    def fake(*args: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        # What `gh api --paginate --jq '.secrets[].name'` emits across two
        # pages: one name per line, the pages simply concatenated.
        return _make_completed(f"{BOT_TOKEN_SECRET}\n{CLAUDE_TOKEN_SECRET}\n")

    with patch("tend.checks._gh", side_effect=fake):
        result = check_secrets("owner/repo", [BOT_TOKEN_SECRET, CLAUDE_TOKEN_SECRET])
    assert result.passed is True, result.message
    assert any("--paginate" in c for c in calls), (
        "the listing must be paginated, or page 2 is invisible whatever the parse does"
    )


def test_org_secrets_reads_repository_surface_on_every_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Serve raw repository-org-secret responses and run the real jq filters.

    The endpoint returns names and dates, without visibility or selected repo
    lists. Both consumers must read the shared surface, including later pages.
    """
    script = (
        GH_PREAMBLE
        + r"""
case "$*" in
  *"repos/acme/widget/actions/organization-secrets"*)
    emit '{"total_count":2,"secrets":[{"name":"NPM_TOKEN","created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}]}'
    case "$*" in
      *"--paginate"*)
        emit '{"total_count":2,"secrets":[{"name":"TEND_BOT_TOKEN","created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}]}'
        ;;
    esac
    ;;
  *"repos/acme/widget/actions/secrets"*|*"repos/acme/widget/environments/tend/secrets"*)
    emit '{"total_count":0,"secrets":[]}'
    ;;
  *"repos/acme/widget"*)
    emit '{"owner":{"type":"Organization"}}'
    ;;
  *) exit 1 ;;
esac
"""
    )
    calls_path = tmp_path / "gh-calls.log"
    bindir = fake_bin(tmp_path, gh=script)
    monkeypatch.setenv("PATH", tool_path(bindir))
    monkeypatch.setenv("GH_CALLS", str(calls_path))

    allowlist = check_repo_secret_allowlist("acme/widget", {"NPM_TOKEN"})
    assert allowlist.passed is False
    assert "org-level: TEND_BOT_TOKEN" in allowlist.message
    missing = check_secrets("acme/widget", ["TEND_BOT_TOKEN"])
    assert missing.passed is False
    assert "TEND_BOT_TOKEN exists at org level" in missing.message
    calls = calls_path.read_text().splitlines()
    assert not any("orgs/" in call for call in calls)


@pytest.mark.parametrize(
    ("owner_type", "listing", "expected"),
    [
        ("User", _make_completed(returncode=1, stderr="HTTP 403"), (set(), False)),
        ("Organization", _make_completed(""), (set(), False)),
        ("Organization", _make_completed("TOKEN\n"), ({"TOKEN"}, False)),
        (
            "Organization",
            _make_completed(returncode=1, stderr="HTTP 403"),
            (None, True),
        ),
        (
            "Organization",
            _make_completed(returncode=1, stderr="HTTP 404"),
            (None, False),
        ),
        ("Organization", None, (None, False)),
    ],
)
def test_org_secrets_owner_and_access(
    owner_type: str,
    listing: subprocess.CompletedProcess[str] | None,
    expected: tuple[set[str] | None, bool],
) -> None:
    """A user owner skips the org-only endpoint, even with a narrow token.

    Unread org secrets stay unknown; a permission refusal carries the hint.
    """
    calls = []

    def fake(*args, **kwargs):
        calls.append(args)
        if _url(args) == "repos/owner/repo":
            return _make_completed(owner_type + "\n")
        assert _url(args) == "repos/owner/repo/actions/organization-secrets"
        return listing

    with patch("tend.checks._gh", side_effect=fake):
        assert _list_org_secrets("owner/repo") == expected
    if owner_type == "User":
        assert len(calls) == 1


# ---------------------------------------------------------------------------
# check_repo_secret_allowlist
# ---------------------------------------------------------------------------


def test_repo_secret_allowlist_pass() -> None:
    """Only allowed secrets at repo level, no org secrets — passes."""
    with (
        patch(
            "tend.checks._gh",
            return_value=_make_completed("TEND_BOT_TOKEN\nCLAUDE_CODE_OAUTH_TOKEN\n"),
        ),
        patch("tend.checks._list_org_secrets", return_value=(set(), False)),
    ):
        result = check_repo_secret_allowlist(
            "owner/repo", {"TEND_BOT_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"}
        )
    assert result.passed is True
    assert "in allowlist" in result.message


def test_repo_secret_allowlist_unexpected_repo() -> None:
    """Unexpected secret at repo level — fails with repo-level annotation."""
    with (
        patch(
            "tend.checks._gh",
            return_value=_make_completed(
                "TEND_BOT_TOKEN\nCLAUDE_CODE_OAUTH_TOKEN\nPYPI_TOKEN\n"
            ),
        ),
        patch("tend.checks._list_org_secrets", return_value=(set(), False)),
    ):
        result = check_repo_secret_allowlist(
            "owner/repo", {"TEND_BOT_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"}
        )
    assert result.passed is False
    assert "PYPI_TOKEN" in result.message
    assert "repo-level" in result.message


def test_repo_secret_allowlist_unexpected_org() -> None:
    """Unexpected secret at org level — fails with org-level annotation."""
    with (
        patch(
            "tend.checks._gh",
            return_value=_make_completed("TEND_BOT_TOKEN\n"),
        ),
        patch(
            "tend.checks._list_org_secrets",
            return_value=({"TEND_BOT_TOKEN", "NPM_TOKEN"}, False),
        ),
    ):
        result = check_repo_secret_allowlist("owner/repo", {"TEND_BOT_TOKEN"})
    assert result.passed is False
    assert "NPM_TOKEN" in result.message
    assert "org-level" in result.message


def test_repo_secret_allowlist_unexpected_both() -> None:
    """Unexpected secrets at both levels — message includes both annotations."""
    with (
        patch(
            "tend.checks._gh",
            return_value=_make_completed("TEND_BOT_TOKEN\nPYPI_TOKEN\n"),
        ),
        patch(
            "tend.checks._list_org_secrets",
            return_value=({"NPM_TOKEN"}, False),
        ),
    ):
        result = check_repo_secret_allowlist("owner/repo", {"TEND_BOT_TOKEN"})
    assert result.passed is False
    assert "repo-level" in result.message
    assert "org-level" in result.message
    assert "PYPI_TOKEN" in result.message
    assert "NPM_TOKEN" in result.message


def test_repo_secret_allowlist_org_allowed() -> None:
    """Org-level secret in the allowlist — passes."""
    with (
        patch(
            "tend.checks._gh",
            return_value=_make_completed("TEND_BOT_TOKEN\n"),
        ),
        patch(
            "tend.checks._list_org_secrets",
            return_value=({"CODECOV_TOKEN"}, False),
        ),
    ):
        result = check_repo_secret_allowlist(
            "owner/repo", {"TEND_BOT_TOKEN", "CODECOV_TOKEN"}
        )
    assert result.passed is True


def test_repo_secret_allowlist_org_forbidden() -> None:
    """Org secrets return 403 — passes but notes the gap."""
    with (
        patch(
            "tend.checks._gh",
            return_value=_make_completed("TEND_BOT_TOKEN\n"),
        ),
        patch("tend.checks._list_org_secrets", return_value=(None, True)),
    ):
        result = check_repo_secret_allowlist("owner/repo", {"TEND_BOT_TOKEN"})
    assert result.passed is True
    assert "repo scope" in result.message
    assert "Secrets read permission" in result.message


def test_repo_secret_allowlist_owner_forbidden() -> None:
    """An unread owner cannot silently turn an incomplete org audit green."""

    def fake(*args, **kwargs):
        if _url(args) == "repos/owner/repo/actions/secrets":
            return _make_completed("")
        assert _url(args) == "repos/owner/repo"
        return _make_completed(returncode=1, stderr="HTTP 403")

    with patch("tend.checks._gh", side_effect=fake):
        result = check_repo_secret_allowlist("owner/repo", set())
    assert result.passed is True
    assert "could not check org-level" in result.message
    assert "HTTP 403" in result.message


def test_repo_secret_allowlist_with_extra_allowed() -> None:
    """Additional allowed secret (e.g. CODECOV_TOKEN) — passes."""
    with (
        patch(
            "tend.checks._gh",
            return_value=_make_completed(
                "TEND_BOT_TOKEN\nCLAUDE_CODE_OAUTH_TOKEN\nCODECOV_TOKEN\n"
            ),
        ),
        patch("tend.checks._list_org_secrets", return_value=(set(), False)),
    ):
        result = check_repo_secret_allowlist(
            "owner/repo", {"TEND_BOT_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CODECOV_TOKEN"}
        )
    assert result.passed is True


def test_repo_secret_allowlist_empty_repo() -> None:
    """No secrets at all — passes."""
    with (
        patch("tend.checks._gh", return_value=_make_completed("")),
        patch("tend.checks._list_org_secrets", return_value=(set(), False)),
    ):
        result = check_repo_secret_allowlist("owner/repo", {"TEND_BOT_TOKEN"})
    assert result.passed is True


def test_secrets_org_level_copy_not_shared_with_repo() -> None:
    """A copy omitted by the repository endpoint must not be named as usable."""
    with patch("tend.checks._gh", side_effect=_org_secret_gh()):
        result = check_secrets("acme/widget", ["TEND_BOT_TOKEN"])
    assert result.passed is False
    assert "org level" not in result.message


def test_repo_secret_allowlist_api_error() -> None:
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(returncode=1, stderr="HTTP 403"),
    ):
        result = check_repo_secret_allowlist("owner/repo", {"TEND_BOT_TOKEN"})
    assert result.passed is None


def test_repo_secret_allowlist_no_gh() -> None:
    with patch("tend.checks._gh", return_value=None):
        result = check_repo_secret_allowlist("owner/repo", {"TEND_BOT_TOKEN"})
    assert result.passed is None


def test_repo_secret_allowlist_reads_every_page() -> None:
    """The failure mode a missed page produces here is a silent pass: an
    ungated release secret sitting on page 2 reads as "no unexpected secret",
    so the check reports the repo clean while the exposure stands."""
    calls: list[tuple[str, ...]] = []

    def fake(*args: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return _make_completed(f"{BOT_TOKEN_SECRET}\nPYPI_TOKEN\n")

    with (
        patch("tend.checks._gh", side_effect=fake),
        patch("tend.checks._list_org_secrets", return_value=(set(), False)),
    ):
        result = check_repo_secret_allowlist("owner/repo", {BOT_TOKEN_SECRET})
    assert result.passed is False, result.message
    assert "PYPI_TOKEN" in result.message
    assert any("--paginate" in c for c in calls)


# ---------------------------------------------------------------------------
# run_all_checks
# ---------------------------------------------------------------------------


def test_run_all_checks_no_gh() -> None:
    with patch("shutil.which", return_value=None):
        results = run_all_checks(_config())
    assert len(results) == 1
    assert results[0].passed is None
    assert "gh CLI" in results[0].message


def test_run_all_checks_no_repo() -> None:
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks.detect_repo", return_value=None),
    ):
        results = run_all_checks(_config())
    assert len(results) == 1
    assert "detect" in results[0].message


_BRANCH_HAS_UPDATE_RULE = _make_branch_rules("creation", "update", "deletion")


@pytest.mark.parametrize(("enabled", "expected"), [(True, True), (False, False)])
def test_check_immutable_releases_reads_setting(enabled: bool, expected: bool) -> None:
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(json.dumps({"enabled": enabled})),
    ) as gh:
        result = check_immutable_releases("owner/repo")

    assert result.passed is expected
    assert gh.call_args.args == (
        "api",
        "-H",
        "X-GitHub-Api-Version: 2026-03-10",
        "repos/owner/repo/immutable-releases",
    )


_SETTING_404 = _make_completed(returncode=1, stderr="gh: Not Found (HTTP 404)")


def _release(tag: str, published_at: str, immutable: bool, draft: bool = False) -> dict:
    return {
        "tag_name": tag,
        "published_at": published_at,
        "immutable": immutable,
        "draft": draft,
    }


def _release_pages(*pages: list[dict]) -> subprocess.CompletedProcess[str]:
    """What `gh api --paginate --slurp` returns: one array holding each page."""
    return _make_completed(json.dumps(list(pages)))


@pytest.mark.parametrize(("immutable", "expected"), [(True, True), (False, False)])
def test_check_immutable_releases_falls_back_to_newest_release(
    immutable: bool, expected: bool
) -> None:
    """Admin reads the setting; the bot 404s on it and reads the release flag.

    Without the fallback this check skips in every scheduled run, and the
    nightly files nothing for a skip — so the setting could drift off unseen.
    """
    with patch(
        "tend.checks._gh",
        side_effect=[
            _SETTING_404,
            _release_pages([_release("v1.2.3", "2026-01-01T00:00:00Z", immutable)]),
        ],
    ) as gh:
        result = check_immutable_releases("owner/repo")

    assert result.passed is expected
    assert "v1.2.3" in result.message
    assert gh.call_args.args == (
        "api",
        "--paginate",
        "--slurp",
        "repos/owner/repo/releases",
    )


def test_check_immutable_releases_picks_the_latest_published_across_pages() -> None:
    """Neither the listing's order nor its first page is publication order.

    A release's `created_at` is its tag's commit date, so a repository
    publishing from several trains serves a backport published later further
    down — and past a page boundary when there are enough releases. Reading
    the first entry, or only the first page, would report the setting as it
    stood at an earlier publication and pass while a rewritable release
    exists.
    """
    with patch(
        "tend.checks._gh",
        side_effect=[
            _SETTING_404,
            _release_pages(
                [
                    _release("v13.2.2", "2026-09-15T12:21:32Z", True),
                    _release("v13.2.1", "2026-09-01T00:00:00Z", True),
                ],
                [_release("v13.0.9", "2026-09-15T12:43:46Z", False)],
            ),
        ],
    ):
        result = check_immutable_releases("owner/repo")

    assert result.passed is False
    assert "v13.0.9" in result.message


def test_check_immutable_releases_ignores_drafts() -> None:
    """A draft is unpublished, so nothing can consume or rewrite it yet."""
    with patch(
        "tend.checks._gh",
        side_effect=[
            _SETTING_404,
            _release_pages(
                [
                    _release("draft", "2026-09-16T00:00:00Z", False, draft=True),
                    _release("v1.0.0", "2026-09-15T00:00:00Z", True),
                ]
            ),
        ],
    ):
        result = check_immutable_releases("owner/repo")

    assert result.passed is True
    assert "v1.0.0" in result.message


def test_check_immutable_releases_404_with_no_releases_is_unverified() -> None:
    with patch("tend.checks._gh", side_effect=[_SETTING_404, _release_pages([])]):
        result = check_immutable_releases("owner/repo")

    assert result.passed is None
    assert "admin" in result.message


def test_check_immutable_releases_404_and_failed_release_read_is_unverified() -> None:
    with patch(
        "tend.checks._gh",
        side_effect=[_SETTING_404, _make_completed(returncode=1, stderr="HTTP 500")],
    ):
        result = check_immutable_releases("owner/repo")

    assert result.passed is None


def test_check_immutable_releases_other_api_error_is_unknown() -> None:
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(returncode=1, stderr="HTTP 403"),
    ):
        result = check_immutable_releases("owner/repo")

    assert result.passed is None


def test_fix_immutable_releases_uses_versioned_endpoint() -> None:
    with patch("tend.checks._gh", return_value=_make_completed()) as gh:
        result = fix_immutable_releases("owner/repo")

    assert result.passed is True
    assert gh.call_args.args == (
        "api",
        "-X",
        "PUT",
        "-H",
        "X-GitHub-Api-Version: 2026-03-10",
        "repos/owner/repo/immutable-releases",
    )


@pytest.mark.parametrize(
    ("verdict", "expected"), [(True, True), (False, False), (None, None)]
)
def test_check_tag_protection(verdict: bool | None, expected: bool | None) -> None:
    with patch("tend.checks._tags_admin_gated", return_value=verdict):
        result = check_tag_protection("owner/repo", "bot")

    assert result.passed is expected


def test_fix_tag_protection_creates_admin_gated_all_tags_ruleset() -> None:
    with patch("tend.checks._gh", return_value=_make_completed()) as gh:
        result = fix_tag_protection("owner/repo")

    assert result.passed is True
    body = json.loads(gh.call_args.kwargs["input"])
    assert body["target"] == "tag"
    assert body["conditions"]["ref_name"] == {"include": ["~ALL"], "exclude": []}
    assert {rule["type"] for rule in body["rules"]} == {"creation", "update"}
    assert body["bypass_actors"] == [_role_actor(ROLE_ID_ADMIN)]


@pytest.mark.parametrize(
    "conditions",
    [
        {"ref_name": {"include": ["~ALL"], "exclude": ["refs/tags/hosted/**"]}},
        {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}},
        {},
    ],
)
def test_fix_tag_protection_refuses_custom_selection(conditions: dict) -> None:
    current = {"target": "tag", "conditions": conditions}
    with (
        patch("tend.checks._repository_rulesets", return_value={"Tag operations": 7}),
        patch("tend.checks._fetch_ruleset", return_value=current),
        patch("tend.checks._reconcile_ruleset", return_value=None) as reconcile,
    ):
        result = fix_tag_protection("owner/repo")

    assert result.passed is False
    assert "No rulesets changed" in result.message
    assert "customized tag selection" in result.message
    reconcile.assert_not_called()


def test_fix_tag_protection_replaces_canonical_selection() -> None:
    current = {
        "target": "tag",
        "conditions": {"ref_name": {"include": ["~ALL"], "exclude": []}},
    }
    with (
        patch("tend.checks._repository_rulesets", return_value={"Tag operations": 7}),
        patch("tend.checks._fetch_ruleset", return_value=current),
        patch("tend.checks._reconcile_ruleset", return_value=None) as reconcile,
    ):
        result = fix_tag_protection("owner/repo")

    assert result.passed is True
    body = json.loads(reconcile.call_args.args[3])
    assert body["conditions"] == current["conditions"]
    assert {rule["type"] for rule in body["rules"]} == {"creation", "update"}
    assert body["bypass_actors"] == [_role_actor(ROLE_ID_ADMIN)]


def test_fix_tag_protection_unreadable_existing_ruleset_is_unknown() -> None:
    with (
        patch("tend.checks._repository_rulesets", return_value={"Tag operations": 7}),
        patch("tend.checks._fetch_ruleset", return_value=None),
        patch("tend.checks._reconcile_ruleset", return_value=None) as reconcile,
    ):
        result = fix_tag_protection("owner/repo")

    assert result.passed is None
    reconcile.assert_not_called()


def test_fix_branch_protection_splits_rulesets_and_enables_yolo_last() -> None:
    writes: list[tuple[str, str, dict]] = []

    def fake_gh(*args, input=None, **kwargs):
        url = _url(args)
        if url == "repos/owner/repo/rulesets" and "--paginate" in args:
            return _make_completed(_ruleset_listing((1, "Merge access")))
        if url == "repos/owner/repo/rulesets/1" and input is None:
            return _make_completed(_restrict_updates_ruleset(["release"]))
        if url == "users/my-bot":
            return _make_completed("99\n")
        if input is not None:
            method = args[args.index("--method") + 1]
            writes.append((url, method, json.loads(input)))
            return _make_completed("{}")
        return _make_completed(returncode=1)

    with (
        patch("tend.checks._gh", side_effect=fake_gh),
        patch(
            "tend.checks.check_control_plane_ruleset",
            return_value=CheckResult("control-plane-ruleset", True, ""),
        ),
    ):
        result = fix_branch_protection(
            "owner/repo", "main", "my-bot", "yolo", ["release"]
        )

    assert result.passed is True
    assert [body["name"] for _, _, body in writes] == [
        "Protected branch access",
        "Control-plane review",
        "Merge access",
    ]
    merge_url, merge_method, merge = writes[-1]
    assert merge_url == "repos/owner/repo/rulesets/1"
    assert merge_method == "PUT"
    assert merge["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]
    assert merge["bypass_actors"][-1]["bypass_mode"] == "pull_request"
    protected = writes[0][2]
    assert protected["conditions"]["ref_name"]["include"] == ["refs/heads/release"]


@pytest.mark.parametrize(
    ("ruleset_name", "old_include"),
    [
        ("Merge access", ["refs/heads/retired"]),
        ("Merge access", ["refs/heads/release/*"]),
        ("Merge access", None),
        ("Protected branch access", ["refs/heads/retired"]),
        ("Protected branch access", ["refs/heads/release/*"]),
        ("Protected branch access", None),
        ("Protected branch access", ["refs/heads/main"]),
        ("Protected branch access", ["~DEFAULT_BRANCH"]),
    ],
)
def test_fix_branch_protection_refuses_retiring_refs_before_any_write(
    ruleset_name: str, old_include: list[str] | None
) -> None:
    """A retired branch may still admit credentials until its gates are migrated."""
    writes = []

    def fake_gh(*args, input=None, **kwargs):
        if input is not None or "DELETE" in args:
            writes.append(args)
            return _make_completed("{}")
        if "--paginate" in args:
            return _make_completed(_ruleset_listing((1, ruleset_name)))
        if old_include is None:
            return _make_completed(returncode=1, stderr="HTTP 403")
        body = json.loads(_restrict_updates_ruleset([]))
        body["conditions"]["ref_name"]["include"] = old_include
        return _make_completed(json.dumps(body))

    with patch("tend.checks._gh", side_effect=fake_gh):
        result = fix_branch_protection(
            "owner/repo", "main", "my-bot", "yolo", ["release"]
        )

    assert result.passed is (None if old_include is None else False)
    assert (
        "unverified" if old_include is None else "credential environments"
    ) in result.message
    assert writes == []


def test_fix_branch_protection_reconciles_yolo_back_to_restricted() -> None:
    rulesets = {
        1: json.loads(
            _restrict_updates_ruleset([], bot_id=99, bot_bypass_mode="pull_request")
        ),
        2: json.loads(_control_plane_ruleset()),
        3: json.loads(
            _restrict_updates_ruleset(
                ["retired"], name="Protected branch access", include_default=False
            )
        ),
    }

    def fake_gh(*args, input=None, **kwargs):
        url = _url(args)
        if url.endswith("branches/main") and ".protected" in args:
            return _make_completed("true\n")
        if url.endswith("rules/branches/main"):
            rules = [
                {"type": rule["type"], "ruleset_id": ruleset_id}
                for ruleset_id, body in rulesets.items()
                if "~DEFAULT_BRANCH" in body["conditions"]["ref_name"]["include"]
                for rule in body["rules"]
            ]
            return _make_completed(json.dumps([rules]))
        if url == "repos/owner/repo/rulesets" and "--paginate" in args:
            return _make_completed(
                _ruleset_listing(
                    *(
                        (ruleset_id, body["name"], body["target"])
                        for ruleset_id, body in rulesets.items()
                    )
                )
            )
        if url.startswith("repos/owner/repo/rulesets/"):
            ruleset_id = int(url.rsplit("/", 1)[1])
            if "DELETE" in args:
                rulesets.pop(ruleset_id)
                return _make_completed("{}")
            if input is not None:
                rulesets[ruleset_id] = json.loads(input)
                return _make_completed("{}")
            return _make_completed(json.dumps(rulesets[ruleset_id]))
        if url == "users/my-bot":
            return _make_completed("99\n")
        if url == "user":
            return _make_completed("my-bot\n")
        if url.endswith("branches/main/protection"):
            return _make_completed(returncode=1, stderr="HTTP 404")
        return _make_completed(returncode=1)

    with patch("tend.checks._gh", side_effect=fake_gh):
        before = check_branch_protection("owner/repo", "main", "my-bot")
        fixed = fix_branch_protection("owner/repo", "main", "my-bot", "restricted")
        after = check_branch_protection("owner/repo", "main", "my-bot")

    assert before.passed is False
    assert fixed.passed is True
    assert after.passed is True
    assert rulesets[1]["bypass_actors"] == [_role_actor(ROLE_ID_ADMIN)]
    assert 2 not in rulesets
    assert rulesets[3]["conditions"]["ref_name"]["include"] == ["refs/heads/retired"]


@pytest.mark.parametrize(
    ("listed", "path", "method"),
    [
        (_ruleset_listing(), "repos/owner/repo/rulesets", "POST"),
        (
            _ruleset_listing((41, "Merge access")),
            "repos/owner/repo/rulesets/41",
            "PUT",
        ),
    ],
    ids=["absent", "present"],
)
def test_fix_branch_protection_restricted_reconciles_merge_access(
    listed: str, path: str, method: str
) -> None:
    """Repair creates an absent ruleset or replaces an edited one."""
    writes: list[tuple[str, str, dict]] = []

    def fake(*args, **kwargs):
        if "--paginate" in args:
            return _make_completed(listed)
        if "--method" in args:
            writes.append(
                (
                    _url(args),
                    args[args.index("--method") + 1],
                    json.loads(kwargs["input"]),
                )
            )
            return _make_completed()
        return _make_completed(_restrict_updates_ruleset(["release"]))

    with patch("tend.checks._gh", side_effect=fake):
        result = fix_branch_protection(
            "owner/repo", "main", "my-bot", "restricted", ["release"]
        )

    assert result.passed is True
    assert len(writes) == 1
    url, write_method, body = writes[0]
    assert (url, write_method) == (path, method)
    assert body["name"] == "Merge access"
    assert body["enforcement"] == "active"
    assert body["conditions"]["ref_name"]["include"] == [
        "~DEFAULT_BRANCH",
        "refs/heads/release",
    ]
    assert {rule["type"] for rule in body["rules"]} == {
        "creation",
        "update",
        "deletion",
    }
    assert body["bypass_actors"] == [_role_actor(ROLE_ID_ADMIN)]


def test_fix_branch_protection_restricted_preserves_existing_targets() -> None:
    """Restricted-mode repair keeps conditions, including future selectors."""
    current = json.loads(_restrict_updates_ruleset(["old-release", "release/*"]))
    current["conditions"]["ref_name"]["include"].append("~FUTURE_SELECTOR")
    current["conditions"]["ref_name"]["exclude"] = ["refs/heads/release/test"]
    current["conditions"]["future_condition"] = {"enabled": True}
    writes = []

    def fake(*args, **kwargs):
        if "--paginate" in args:
            return _make_completed(_ruleset_listing((41, "Merge access")))
        if "--method" in args:
            writes.append(json.loads(kwargs["input"]))
            return _make_completed()
        return _make_completed(json.dumps(current))

    with patch("tend.checks._gh", side_effect=fake):
        result = fix_branch_protection(
            "owner/repo", "main", "my-bot", "restricted", ["new-release"]
        )
    assert result.passed is True
    assert writes[0]["conditions"]["ref_name"] == {
        "include": [
            "~DEFAULT_BRANCH",
            "refs/heads/new-release",
            "refs/heads/old-release",
            "refs/heads/release/*",
            "~FUTURE_SELECTOR",
        ],
        "exclude": ["refs/heads/release/test"],
    }
    assert writes[0]["conditions"]["future_condition"] == {"enabled": True}
    assert {rule["type"] for rule in writes[0]["rules"]} == {
        "creation",
        "update",
        "deletion",
    }
    assert result.message == (
        "Replaced 'Merge access' ruleset — admin-only; include: ~DEFAULT_BRANCH, "
        "refs/heads/new-release, refs/heads/old-release, refs/heads/release/*, "
        "~FUTURE_SELECTOR; "
        "exclude: refs/heads/release/test."
    )


@pytest.mark.parametrize("include", [None, [42]])
def test_fix_branch_protection_cannot_inspect_existing_targets(include) -> None:
    def fake(*args, **kwargs):
        if "--paginate" in args:
            return _make_completed(_ruleset_listing((41, "Merge access")))
        assert "--method" not in args, "Must not change any ruleset"
        if include is None:
            return _make_completed("", returncode=1, stderr="HTTP 403")
        current = json.loads(_restrict_updates_ruleset([]))
        current["conditions"]["ref_name"]["include"] = include
        return _make_completed(json.dumps(current))

    with patch("tend.checks._gh", side_effect=fake):
        result = fix_branch_protection("owner/repo", "main", "my-bot", "restricted", [])
    assert result.passed is (None if include is None else False)
    assert (
        "Could not read" if include is None else "Cannot safely preserve"
    ) in result.message


def _gh_all_pass(
    *admitted: str,
    environment_secrets: tuple[str, ...] | None = None,
    refresh_secrets: tuple[str, ...] | None = None,
):
    """A gh CLI where every check passes, for a repo whose environment admits
    `admitted` (default `main`). The admitted set is a parameter because the
    environment check demands it match the config's protected refs exactly, so
    a fixed list would fail every config that protects more than one branch."""
    admitted = admitted or ("main",)

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        if "graphql" in args:
            return _make_completed(_workflow_tree({}))
        url = _url(args)
        if url == "repos/owner/repo" and ".private" in args:
            return _make_completed("false\n")
        if "/actions/policies?" in url:
            policy = _actions_policy()
            summary = _actions_policy_summary(policy)
            return _make_completed(
                json.dumps([{"total_count": 1, "policies": [summary]}])
            )
        if url == "repos/owner/repo/actions/policies/1":
            return _make_completed(json.dumps(_actions_policy()))
        # The common consumer shape: only the ref-gated environment exists.
        if url.endswith("/environments"):
            environments = [TEND_ENVIRONMENT]
            if refresh_secrets is not None:
                environments.append(CODEX_REFRESH_ENVIRONMENT)
            return _make_completed(_environment_listing(*environments))
        if url.endswith("/secrets") and "/environments/" in url:
            names = (
                list(
                    (BOT_TOKEN_SECRET, CLAUDE_TOKEN_SECRET)
                    if environment_secrets is None
                    else environment_secrets
                )
                if url.endswith(f"{TEND_ENVIRONMENT}/secrets")
                else list(refresh_secrets or ())
            )
            return _make_completed("".join(f"{n}\n" for n in names))
        if url == "repos/owner/repo" and "--jq" in args and ".default_branch" in args:
            return _make_completed("main\n")
        if url.endswith("/immutable-releases"):
            return _make_completed('{"enabled": true, "enforced_by_owner": false}\n')
        if url.endswith("/rulesets"):
            return _make_completed(_ruleset_listing((7, "Tag operations", "tag")))
        if url.endswith("/rulesets/7"):
            return _make_completed(
                json.dumps(
                    {
                        "conditions": {
                            "ref_name": {"include": ["~ALL"], "exclude": []}
                        },
                        "rules": [{"type": "creation"}, {"type": "update"}],
                        "bypass_actors": [_role_actor(ROLE_ID_ADMIN)],
                    }
                )
            )
        if "rules/branches" in url:
            return _make_completed(_BRANCH_HAS_UPDATE_RULE)
        if "/rulesets/" in url:
            return _make_completed(
                json.dumps({"bypass_actors": [_role_actor(ROLE_ID_ADMIN)]})
            )
        if "branches" in url:
            return _make_completed("true\n")
        if "collaborators" in url:
            return _make_completed(_permission_response("write"))
        if url.endswith("deployment-branch-policies"):
            # A correctly configured repo admits every ref it protects, so the
            # all-pass fake answers with the config's own set rather than a fixed
            # list — the check demands the two match exactly.
            return _make_completed(
                "\n".join(
                    json.dumps({"type": "branch", "name": b})
                    for b in (
                        ("main",) if CODEX_REFRESH_ENVIRONMENT in url else admitted
                    )
                )
                + "\n"
            )
        if url.endswith(
            ("environments/tend", f"environments/{CODEX_REFRESH_ENVIRONMENT}")
        ):
            return _make_completed(
                json.dumps(
                    {
                        "deployment_branch_policy": {
                            "protected_branches": False,
                            "custom_branch_policies": True,
                        }
                    }
                )
            )
        # Repo and org level answer bare — the environment-secrets branch above
        # is deliberately the only place the operational names appear, so a
        # check reading the wrong level cannot pass by accident.
        if "secrets" in url:
            return _make_completed("")
        return _make_completed(returncode=1)

    return fake


def test_run_all_checks_with_explicit_repo() -> None:
    """Explicit --repo skips auto-detection."""
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_gh_all_pass()),
    ):
        results = run_all_checks(_config(), repo="owner/repo")
    assert all(r.passed is True for r in results)


def _yolo_main_deploy_gh(main_bypass: str):
    """A yolo repo with a reviewer-less `deploy` environment admitting main.

    *main_bypass* is the bot's verdict on main's update ruleset:
    ``pull_requests_only`` once yolo is active, ``never`` before activation.
    """
    base = _gh_all_pass("main", "release")
    codeowners = (
        "# BEGIN tend control plane\n"
        "/.github/** @octocat\n"
        "/.config/tend.yaml @octocat\n"
        "/CODEOWNERS @octocat\n"
        "/docs/CODEOWNERS @octocat\n"
        "**/CLAUDE.md @octocat\n"
        "**/CLAUDE.local.md @octocat\n"
        "**/AGENTS.md @octocat\n"
        "**/AGENTS.override.md @octocat\n"
        "**/.claude @octocat\n"
        "**/.claude/** @octocat\n"
        "**/.agents @octocat\n"
        "**/.agents/** @octocat\n"
        "# END tend control plane\n"
    )

    def fake_gh(*args, **kwargs):
        url = _url(args)
        if url.endswith("/environments"):
            return _make_completed(
                _environment_listing("tend", {"name": "deploy", **_CUSTOM_POLICY})
            )
        if url.endswith("/environments/deploy/secrets"):
            return _make_completed("DEPLOY_TOKEN\n")
        if url.endswith("/environments/deploy/deployment-branch-policies"):
            return _make_completed('{"type": "branch", "name": "main"}\n')
        if url == "graphql" and any("entries { name mode }" in arg for arg in args):
            return _make_completed(
                json.dumps(
                    {
                        "data": {
                            "repository": {
                                "object": {
                                    "entries": [
                                        {"name": "CODEOWNERS", "mode": 0o100644}
                                    ]
                                }
                            }
                        }
                    }
                )
            )
        if url == "user":
            return _make_completed("bot\n")
        if url.endswith("contents/.github/CODEOWNERS?ref=main"):
            encoded = base64.b64encode(codeowners.encode()).decode()
            return _make_completed(json.dumps({"content": encoded}))
        if url.endswith("codeowners/errors?ref=main"):
            return _make_completed('{"errors": []}')
        if url.endswith("rules/branches/main"):
            return _make_completed(
                json.dumps(
                    [
                        [
                            {"type": "creation", "ruleset_id": 1},
                            {"type": "update", "ruleset_id": 1},
                            {"type": "deletion", "ruleset_id": 1},
                            {"type": "pull_request", "ruleset_id": 2},
                        ]
                    ]
                )
            )
        if url.endswith("rules/branches/release"):
            return _make_completed(
                _make_branch_rules("creation", "update", "deletion", ruleset_id=3)
            )
        if url.endswith("rulesets/1"):
            return _make_completed(json.dumps({"current_user_can_bypass": main_bypass}))
        if url.endswith("rulesets/2"):
            return _make_completed(
                json.dumps(
                    {
                        "current_user_can_bypass": "never",
                        "rules": [
                            {
                                "type": "pull_request",
                                "parameters": {
                                    "require_code_owner_review": True,
                                    "dismiss_stale_reviews_on_push": True,
                                },
                            }
                        ],
                    }
                )
            )
        if url.endswith("rulesets/3"):
            return _make_completed(json.dumps({"current_user_can_bypass": "never"}))
        return base(*args, **kwargs)

    return fake_gh


def _run_yolo_checks(fake_gh) -> list[CheckResult]:
    cfg = _config(
        merge="yolo",
        protected_branches=["release"],
    )
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=fake_gh),
        patch("tend.checks.detect_canonical_owner", return_value="owner"),
        patch(
            "tend.checks.check_yolo_workflows",
            return_value=CheckResult("yolo-workflows", True, ""),
        ),
    ):
        return run_all_checks(cfg, repo="owner/repo")


def test_run_all_checks_yolo_accepts_main_deploy_without_reviewer() -> None:
    results = _run_yolo_checks(_yolo_main_deploy_gh("pull_requests_only"))

    assert all(result.passed is True for result in results)


def test_run_all_checks_yolo_accepts_main_deploy_before_activation() -> None:
    """Before `--fix` grants yolo's bypass, main still carries restricted mode's.

    Its branch-protection check fails against the yolo expectation, which is
    what `--fix` repairs. The deploy environment admitting main must not fail
    with it: `credential-environments` is not fixable, so it would block the
    activation that makes main pass, and yolo could never be switched on.
    """
    results = {
        result.name: result
        for result in _run_yolo_checks(_yolo_main_deploy_gh("never"))
    }

    assert results["branch-protection:main"].passed is False
    assert results["credential-environments"].passed is True


def test_run_all_checks_requires_auth_for_each_effective_harness() -> None:
    cfg = _config(
        harness="codex",
        model="gpt-5.5",
        workflows={
            "nightly": WorkflowConfig(harness="claude", model="opus"),
        },
    )
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(
                environment_secrets=(BOT_TOKEN_SECRET, OPENAI_KEY_SECRET)
            ),
        ),
    ):
        results = run_all_checks(cfg, repo="owner/repo")

    auth = {result.name: result for result in results if result.name.endswith("-auth")}
    assert auth["codex-auth"].passed is True
    assert auth["claude-auth"].passed is False
    assert CLAUDE_TOKEN_SECRET in auth["claude-auth"].message


def test_run_all_checks_requires_configured_auth_when_all_workflows_are_disabled() -> (
    None
):
    cfg = _config(
        harness="codex",
        model="gpt-5.5",
        workflows={name: WorkflowConfig(enabled=False) for name in STANDARD_WORKFLOWS},
    )
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(environment_secrets=(BOT_TOKEN_SECRET,)),
        ),
    ):
        results = run_all_checks(cfg, repo="owner/repo")

    auth = [result for result in results if result.name.endswith("-auth")]
    assert len(auth) == 1
    assert auth[0].name == "codex-auth"
    assert auth[0].passed is False
    assert OPENAI_KEY_SECRET in auth[0].message


def test_memory_gist_requires_its_environment_secret() -> None:
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_gh_all_pass()),
    ):
        results = run_all_checks(_config(memory_gist=True), repo="owner/repo")

    secrets = next(result for result in results if result.name == "secrets")
    assert secrets.passed is False
    assert MEMORY_GIST_SECRET in secrets.message


@pytest.mark.parametrize(
    ("private", "passed"),
    [("false", True), ("true", False), ("malformed", None)],
)
def test_memory_gist_checks_repository_visibility(
    private: str, passed: bool | None
) -> None:
    with patch(
        "tend.checks._gh",
        return_value=_make_completed(private + "\n"),
    ):
        result = check_memory_gist_repository("owner/repo")

    assert result.passed is passed


def test_run_all_checks_flags_operational_secrets_left_at_repo_level() -> None:
    """A repo-level copy of an operational secret defeats the environment.

    Any workflow the bot can push reads a repo-level secret without naming the
    environment, so a leftover copy gives back exactly what the deployment
    branch policy denies — and it is invisible otherwise, because everything
    keeps working. The allowlist is what surfaces it: the operational names are
    deliberately not in the allowed set.
    """

    def gh_with_repo_level_copy(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        url = _url(args)
        if "environments/tend/secrets" not in url and url.endswith("actions/secrets"):
            return _make_completed(f"{BOT_TOKEN_SECRET}\n")
        return _gh_all_pass()(*args, **kwargs)

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=gh_with_repo_level_copy),
    ):
        results = run_all_checks(_config(), repo="owner/repo")
    allowlist = [r for r in results if r.name == "repo-secret-allowlist"]
    assert len(allowlist) == 1
    assert allowlist[0].passed is False, (
        "a repo-level copy of the bot token must be flagged — it is readable "
        "from any branch the bot can push"
    )
    assert BOT_TOKEN_SECRET in allowlist[0].message


def test_run_all_checks_allowlist_catches_unexpected() -> None:
    """Unexpected repo-level secret is flagged."""

    def fake_gh_with_extra_secret(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        url = _url(args)
        if url == "repos/owner/repo" and "--jq" in args and ".default_branch" in args:
            return _make_completed("main\n")
        if "rules/branches" in url:
            return _make_completed(_BRANCH_HAS_UPDATE_RULE)
        if "/rulesets/" in url:
            return _make_completed(
                json.dumps({"bypass_actors": [_role_actor(ROLE_ID_ADMIN)]})
            )
        if "branches" in url:
            return _make_completed("true\n")
        if "collaborators" in url:
            return _make_completed(_permission_response("write"))
        if "secrets" in url:
            return _make_completed("T1\nT2\nPYPI_TOKEN\n")
        return _make_completed(returncode=1)

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=fake_gh_with_extra_secret),
    ):
        results = run_all_checks(_config(), repo="owner/repo")
    allowlist_check = [r for r in results if r.name == "repo-secret-allowlist"]
    assert len(allowlist_check) == 1
    assert allowlist_check[0].passed is False
    assert "PYPI_TOKEN" in allowlist_check[0].message


def test_run_all_checks_with_protected_branches() -> None:
    """Protected branches produce additional branch-protection checks."""
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_gh_all_pass("main", "v1", "v2")),
    ):
        results = run_all_checks(
            _config(protected_branches=["v1", "v2"]),
            repo="owner/repo",
        )
    # default + v1 + v2 + actions-event-policy + bot-permission + environment
    # + environment-deployments + tag protection + immutable releases
    # + credential-environments + secrets + claude-auth + allowlist = 13
    assert len(results) == 13
    bp_results = [r for r in results if r.name.startswith("branch-protection:")]
    assert len(bp_results) == 3
    assert {r.name for r in bp_results} == {
        "branch-protection:main",
        "branch-protection:v1",
        "branch-protection:v2",
    }
    assert all(r.passed is True for r in results)


def test_codex_engine_passes_with_openai_key() -> None:
    """Engine=codex with OPENAI_API_KEY set passes the codex-auth check."""

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(
                environment_secrets=(BOT_TOKEN_SECRET, OPENAI_KEY_SECRET)
            ),
        ),
    ):
        results = run_all_checks(_config(harness="codex"), repo="owner/repo")
    codex_check = [r for r in results if r.name == "codex-auth"]
    assert len(codex_check) == 1
    assert codex_check[0].passed is True
    assert OPENAI_KEY_SECRET in codex_check[0].message
    assert not any(r.name == "codex-refresh-environment" for r in results)


def test_codex_api_key_rejects_orphan_refresh_secrets_and_checks_their_gate() -> None:
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(
                environment_secrets=(BOT_TOKEN_SECRET, OPENAI_KEY_SECRET),
                refresh_secrets=(CODEX_REFRESH_AUTH_SECRET, CODEX_REFRESH_PAT_SECRET),
            ),
        ),
    ):
        results = run_all_checks(_config(harness="codex"), repo="owner/repo")
    codex = next(r for r in results if r.name == "codex-auth")
    assert codex.passed is False
    assert "orphan refresh secrets" in codex.message
    assert next(r for r in results if r.name == "codex-refresh-environment").passed


def test_codex_engine_passes_with_complete_subscription_auth() -> None:
    subscription = (
        BOT_TOKEN_SECRET,
        CODEX_AUTH_SECRET,
    )
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(
                environment_secrets=subscription,
                refresh_secrets=(CODEX_REFRESH_AUTH_SECRET, CODEX_REFRESH_PAT_SECRET),
            ),
        ),
    ):
        results = run_all_checks(_config(harness="codex"), repo="owner/repo")

    codex = next(result for result in results if result.name == "codex-auth")
    assert codex.passed is True
    assert CODEX_REFRESH_ENVIRONMENT in codex.message


def test_codex_engine_rejects_partial_subscription_auth_even_with_api_key() -> None:
    partial = (BOT_TOKEN_SECRET, OPENAI_KEY_SECRET, CODEX_AUTH_SECRET)
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(environment_secrets=partial, refresh_secrets=()),
        ),
    ):
        results = run_all_checks(_config(harness="codex"), repo="owner/repo")

    codex = next(result for result in results if result.name == "codex-auth")
    assert codex.passed is False
    assert CODEX_REFRESH_AUTH_SECRET in codex.message
    assert CODEX_REFRESH_PAT_SECRET in codex.message


@pytest.mark.parametrize(
    "refresh_secrets", [(), (CODEX_REFRESH_AUTH_SECRET, CODEX_REFRESH_PAT_SECRET)]
)
def test_codex_external_refresh_requires_only_consumer_auth(refresh_secrets) -> None:
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(
                environment_secrets=(BOT_TOKEN_SECRET, CODEX_AUTH_SECRET),
                refresh_secrets=refresh_secrets,
            ),
        ),
    ):
        results = run_all_checks(
            _config(
                harness="codex",
                codex=CodexConfig(auth_refresh=False),
            ),
            repo="owner/repo",
        )
    codex = next(result for result in results if result.name == "codex-auth")
    assert codex.passed is (not refresh_secrets)
    if refresh_secrets:
        assert "remove unused secrets" in codex.message
        assert next(r for r in results if r.name == "codex-refresh-environment").passed
    else:
        assert "external refresher" in codex.message
        assert not any(r.name == "codex-refresh-environment" for r in results)


@pytest.mark.parametrize("refresh_enabled", [True, False])
def test_codex_rejects_refresh_secrets_in_consumer_environment(refresh_enabled) -> None:
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(
                environment_secrets=(
                    BOT_TOKEN_SECRET,
                    CODEX_AUTH_SECRET,
                    CODEX_REFRESH_AUTH_SECRET,
                    CODEX_REFRESH_PAT_SECRET,
                ),
                refresh_secrets=(CODEX_REFRESH_AUTH_SECRET, CODEX_REFRESH_PAT_SECRET),
            ),
        ),
    ):
        results = run_all_checks(
            _config(
                harness="codex",
                codex=CodexConfig(auth_refresh=refresh_enabled),
            ),
            repo="owner/repo",
        )
    codex = next(result for result in results if result.name == "codex-auth")
    assert codex.passed is False
    assert "agent jobs can read secrets" in codex.message
    if not refresh_enabled:
        assert "Remove" in codex.message
        assert CODEX_REFRESH_ENVIRONMENT not in codex.message


def test_codex_refresh_environment_requires_main_only() -> None:
    base = _gh_all_pass(
        environment_secrets=(BOT_TOKEN_SECRET, CODEX_AUTH_SECRET),
        refresh_secrets=(CODEX_REFRESH_AUTH_SECRET, CODEX_REFRESH_PAT_SECRET),
    )

    def fake(*args, **kwargs):
        url = _url(args)
        if CODEX_REFRESH_ENVIRONMENT in url and url.endswith(
            "deployment-branch-policies"
        ):
            return _make_completed(
                json.dumps({"type": "branch", "name": "feature"}) + "\n"
            )
        return base(*args, **kwargs)

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=fake),
    ):
        results = run_all_checks(_config(harness="codex"), repo="owner/repo")
    refresh = next(r for r in results if r.name == "codex-refresh-environment")
    assert refresh.passed is False
    assert "feature" in refresh.message


def test_codex_engine_fails_when_no_auth() -> None:
    """Engine=codex with OPENAI_API_KEY unset is a hard failure."""

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(environment_secrets=(BOT_TOKEN_SECRET,)),
        ),
    ):
        results = run_all_checks(_config(harness="codex"), repo="owner/repo")
    codex_check = [r for r in results if r.name == "codex-auth"]
    assert codex_check[0].passed is False
    assert OPENAI_KEY_SECRET in codex_check[0].message


def test_claude_engine_omits_codex_auth_check() -> None:
    """The codex-auth check only runs when harness=codex."""
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_gh_all_pass()),
    ):
        results = run_all_checks(_config(), repo="owner/repo")
    assert not any(r.name == "codex-auth" for r in results)


def test_claude_engine_passes_with_oauth_token() -> None:
    """Engine=claude with the OAuth token secret set passes claude-auth."""
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_gh_all_pass()),
    ):
        results = run_all_checks(_config(), repo="owner/repo")
    claude_check = [r for r in results if r.name == "claude-auth"]
    assert len(claude_check) == 1
    assert claude_check[0].passed is True
    assert CLAUDE_TOKEN_SECRET in claude_check[0].message


def test_claude_engine_passes_with_api_key() -> None:
    """Engine=claude with only ANTHROPIC_API_KEY set passes claude-auth."""

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(
                environment_secrets=(BOT_TOKEN_SECRET, ANTHROPIC_API_KEY_SECRET)
            ),
        ),
    ):
        results = run_all_checks(_config(), repo="owner/repo")
    claude_check = [r for r in results if r.name == "claude-auth"]
    assert claude_check[0].passed is True
    assert ANTHROPIC_API_KEY_SECRET in claude_check[0].message


def test_claude_engine_fails_when_no_auth() -> None:
    """Engine=claude with neither secret set is a hard failure."""

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch(
            "tend.checks._gh",
            side_effect=_gh_all_pass(environment_secrets=(BOT_TOKEN_SECRET,)),
        ),
    ):
        results = run_all_checks(_config(), repo="owner/repo")
    claude_check = [r for r in results if r.name == "claude-auth"]
    assert claude_check[0].passed is False
    assert CLAUDE_TOKEN_SECRET in claude_check[0].message
    assert ANTHROPIC_API_KEY_SECRET in claude_check[0].message


def test_run_all_checks_deduplicates_default_branch() -> None:
    """If protected_branches includes the default branch, it's not checked twice."""
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_gh_all_pass("main", "v1")),
    ):
        results = run_all_checks(
            _config(protected_branches=["main", "v1"]),
            repo="owner/repo",
        )
    # main (deduped) + v1 + bot-permission + environment + environment-deployments
    # + tag protection + immutable releases + credential-environments + secrets
    # + claude-auth + allowlist + actions-event-policy = 12
    assert len(results) == 12
    bp_results = [r for r in results if r.name.startswith("branch-protection:")]
    assert len(bp_results) == 2
    assert {r.name for r in bp_results} == {
        "branch-protection:main",
        "branch-protection:v1",
    }


# ---------------------------------------------------------------------------
# CLI: tend check
# ---------------------------------------------------------------------------


def test_cli_check_all_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)

    pass_results = [
        CheckResult("branch-protection", True, "protected"),
        CheckResult("bot-permission", True, "write"),
        CheckResult("secrets", True, "present"),
    ]
    with patch("tend.cli.run_all_checks", return_value=pass_results):
        result = CliRunner().invoke(main, ["check"])
    assert result.exit_code == 0
    assert "PASS" in result.output


def test_cli_check_failure_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)

    results = [
        CheckResult("branch-protection", False, "NOT protected"),
    ]
    with patch("tend.cli.run_all_checks", return_value=results):
        result = CliRunner().invoke(main, ["check"])
    assert result.exit_code == 1
    assert "FAIL" in result.output


def test_cli_check_skips_exit_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All skipped checks should not be treated as failures."""
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)

    results = [CheckResult("prerequisites", None, "gh not found")]
    with patch("tend.cli.run_all_checks", return_value=results):
        result = CliRunner().invoke(main, ["check"])
    assert result.exit_code == 0
    assert "SKIP" in result.output


def test_cli_check_refuses_workflows_a_newer_tend_generated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older tend's audit would call the newer output stale, and `--fix`
    would act on that, so `check` stops before running any check."""
    _write_config(tmp_path, "bot_name: test-bot\nmerge: yolo\n")
    monkeypatch.chdir(tmp_path)
    newer = "# Generated by tend 9999.0.0. Regenerate with: uvx tend@latest init\n"
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks.detect_default_branch", return_value="main"),
        patch(
            "tend.checks._fetch_workflow_files",
            return_value={"ci.yaml": "on: push\n", "tend-review.yaml": newer},
        ),
        patch("tend.checks.check_branch_protection") as first_check,
        patch("tend.cli.fix_branch_protection") as fix,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
    assert result.exit_code == 1
    assert "cannot audit owner/repo's workflows, which tend 9999.0.0 generated" in (
        result.output
    )
    assert "`uvx --exclude-newer-package tend=false tend@latest check`" in (
        result.output
    )
    first_check.assert_not_called()
    fix.assert_not_called()


_ACCEPTED_CONFIG = (
    "bot_name: test-bot\n"
    "checks:\n"
    "  accepted:\n"
    "    tag-protection: hosted/ tags use their own rulesets\n"
)


def test_apply_accepted_marks_only_failures() -> None:
    results = apply_accepted(
        [
            CheckResult("tag-protection", False, "gap"),
            CheckResult("secrets", True, "present"),
            CheckResult("environment", False, "gap"),
        ],
        {"tag-protection": "reason", "secrets": "reason"},
    )
    assert [r.accepted for r in results] == ["reason", None, None]
    assert [r.failed for r in results] == [False, False, True]


def test_cli_check_accepted_failure_shows_reason_and_exits_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path, _ACCEPTED_CONFIG)
    monkeypatch.chdir(tmp_path)
    results = [
        CheckResult(
            "tag-protection",
            False,
            "tag gap",
            accepted="hosted/ tags use their own rulesets",
        ),
        CheckResult("secrets", True, "present"),
    ]
    with patch("tend.cli.run_all_checks", return_value=results):
        result = CliRunner().invoke(main, ["check"])
    assert result.exit_code == 0, result.output
    assert "ACCEPTED  tag-protection — hosted/ tags use their own rulesets" in (
        result.output
    )
    assert "FAIL" not in result.output


def test_cli_check_fix_leaves_accepted_failure_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path, _ACCEPTED_CONFIG)
    monkeypatch.chdir(tmp_path)
    accepted = CheckResult("tag-protection", False, "tag gap", accepted="reason")
    before = [accepted, CheckResult("immutable-releases", False, "release gap")]
    after = [accepted, CheckResult("immutable-releases", True, "protected")]
    with (
        patch("tend.cli.run_all_checks", side_effect=[before, after]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.fix_tag_protection") as fix_tags,
        patch(
            "tend.cli.fix_immutable_releases",
            return_value=CheckResult("immutable-releases", True, "fixed"),
        ) as fix_releases,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
    assert result.exit_code == 0, result.output
    fix_releases.assert_called_once_with("owner/repo")
    fix_tags.assert_not_called()


def test_cli_check_warns_on_acceptance_that_now_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path, _ACCEPTED_CONFIG)
    monkeypatch.chdir(tmp_path)
    results = [CheckResult("tag-protection", True, "protected")]
    with patch("tend.cli.run_all_checks", return_value=results):
        result = CliRunner().invoke(main, ["check"])
    assert result.exit_code == 0
    assert "checks.accepted names 'tag-protection', which now passes" in (result.output)


def test_cli_check_fix_repairs_tag_and_release_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    failures = [
        CheckResult("tag-protection", False, "tag gap"),
        CheckResult("immutable-releases", False, "release gap"),
    ]
    passes = [
        CheckResult("tag-protection", True, "tags protected"),
        CheckResult("immutable-releases", True, "releases protected"),
    ]
    with (
        patch("tend.cli.run_all_checks", side_effect=[failures, passes]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch(
            "tend.cli.fix_tag_protection",
            return_value=CheckResult("tag-protection", True, "fixed"),
        ) as fix_tags,
        patch(
            "tend.cli.fix_immutable_releases",
            return_value=CheckResult("immutable-releases", True, "fixed"),
        ) as fix_releases,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 0, result.output
    fix_tags.assert_called_once_with("owner/repo")
    fix_releases.assert_called_once_with("owner/repo")


def test_cli_check_fix_bootstraps_restricted_mode_while_other_refs_expose_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    blocked = [
        CheckResult("branch-protection:main", False, "maintainer-only"),
        CheckResult("control-plane-codeowners", True, "ready"),
        CheckResult("control-plane-ruleset", False, "missing"),
        CheckResult("yolo-workflows", True, "ready"),
        CheckResult("bot-permission", True, "write"),
        CheckResult("credential-environments", False, "staging exposed"),
    ]
    with (
        patch("tend.cli.run_all_checks", return_value=blocked),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.update_ruleset_bypass", return_value="never"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", True, "fixed"),
        ) as fix,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 1
    fix.assert_called_once_with("owner/repo", "main", "test-bot", "restricted", [])
    assert "credential-environments" in result.output


def test_cli_check_fix_creates_environment_during_yolo_bootstrap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    before = [
        CheckResult("branch-protection:main", False, "missing"),
        CheckResult("control-plane-ruleset", False, "missing"),
        CheckResult("environment", False, "missing"),
        CheckResult("secrets", False, "missing"),
    ]
    after_environment = [
        CheckResult("branch-protection:main", True, "maintainer-only"),
        CheckResult("environment", True, "ready"),
        CheckResult("secrets", False, "missing"),
    ]
    check_count = 0

    def check_results(config: Config, repo: str) -> list[CheckResult]:
        nonlocal check_count
        check_count += 1
        if check_count == 1:
            return before
        if check_count == 2:
            branch = check_branch_protection(
                repo,
                "main",
                config.bot_name,
                expected_bypass=config.merge_policy.expected_runtime_bypass,
            )
            return [
                branch,
                CheckResult("environment", False, "missing"),
                CheckResult("secrets", False, "missing"),
            ]
        return after_environment

    with (
        patch("tend.cli.run_all_checks", side_effect=check_results),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.update_ruleset_bypass", return_value="absent"),
        patch("tend.checks._gh", return_value=_make_completed("true\n")),
        patch("tend.checks.update_ruleset_bypass", return_value="never"),
        patch("tend.checks._ruleset_type_bypass", return_value="never"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", True, "fixed"),
        ),
        patch(
            "tend.cli.fix_environment",
            return_value=CheckResult("environment", True, "fixed"),
        ) as fix_environment,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 1
    assert check_count == 3
    fix_environment.assert_called_once_with("owner/repo", ["main"])


def test_cli_check_fix_does_not_create_environment_if_bootstrap_rules_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    before = [
        CheckResult("branch-protection:main", False, "missing"),
        CheckResult("environment", False, "missing"),
        CheckResult("secrets", False, "missing"),
    ]
    with (
        patch("tend.cli.run_all_checks", return_value=before),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.update_ruleset_bypass", return_value="absent"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", False, "failed"),
        ),
        patch("tend.cli.fix_environment") as fix_environment,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 1
    fix_environment.assert_not_called()


def test_cli_check_fix_repairs_rules_without_demoting_live_yolo_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    blocked = [
        CheckResult("branch-protection:main", False, "could not verify lifecycle"),
        CheckResult("control-plane-ruleset", True, "ready"),
        CheckResult("yolo-workflows", None, "release is ahead of regeneration"),
    ]
    with (
        patch("tend.cli.run_all_checks", return_value=blocked),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.update_ruleset_bypass", return_value="pull_requests_only"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", True, "fixed"),
        ) as fix,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 1
    fix.assert_called_once_with("owner/repo", "main", "test-bot", "yolo", [])
    assert "preserving the existing pull-request-only merge access" in result.output


def test_cli_check_fix_leaves_rules_unchanged_when_yolo_access_is_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    blocked = [
        CheckResult("branch-protection:main", False, "could not verify lifecycle"),
        CheckResult("control-plane-ruleset", True, "ready"),
        CheckResult("yolo-workflows", None, "release is ahead of regeneration"),
    ]
    with (
        patch("tend.cli.run_all_checks", return_value=blocked),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.update_ruleset_bypass", return_value=None),
        patch("tend.cli.fix_branch_protection") as fix,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 1
    fix.assert_not_called()
    assert "leaving merge rulesets unchanged" in result.output


def test_cli_check_fix_enables_yolo_only_after_prerequisites_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    before = [
        CheckResult("branch-protection:main", False, "maintainer-only"),
        CheckResult("control-plane-codeowners", True, "ready"),
        CheckResult("control-plane-ruleset", False, "missing"),
        CheckResult("yolo-workflows", True, "ready"),
        CheckResult("bot-permission", True, "write"),
        CheckResult("credential-environments", True, "gated"),
    ]
    after = [CheckResult("branch-protection:main", True, "yolo")]
    with (
        patch("tend.cli.run_all_checks", side_effect=[before, after, after]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", True, "fixed"),
        ) as fix,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 0, result.output
    fix.assert_called_once_with("owner/repo", "main", "test-bot", "yolo", [])


@pytest.mark.parametrize(
    "message",
    [
        "Branch 'main' is NOT protected.",
        "Branch 'main' is protected but the bot can still merge PRs",
    ],
    ids=["unprotected", "reviews-only"],
)
def test_cli_check_fix_creates_the_ruleset_for_any_branch_protection_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    """The ruleset is the fix for every way the branch check fails, an
    unprotected branch included — the case a new install meets first."""
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    failures = [CheckResult("branch-protection:main", False, message)]
    passes = [CheckResult("branch-protection:main", True, "protected")]
    with (
        patch("tend.cli.run_all_checks", side_effect=[failures, passes, passes]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", True, "fixed"),
        ) as fix_branch,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 0, result.output
    fix_branch.assert_called_once_with(
        "owner/repo", "main", "test-bot", "restricted", []
    )


def test_cli_check_fix_configures_the_environment_from_the_reread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On an unprotected branch the environment check has nothing verified to
    admit, so it reports unknown; only the re-read after the ruleset lands
    shows it failing, with the branch the policy must admit."""
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    before = [
        CheckResult("branch-protection:main", False, "NOT protected"),
        CheckResult("environment", None, "nothing verified"),
    ]
    reread = [
        CheckResult("branch-protection:main", True, "protected"),
        CheckResult("environment", False, "missing"),
    ]
    after = [
        CheckResult("branch-protection:main", True, "protected"),
        CheckResult("environment", True, "configured"),
    ]
    with (
        patch("tend.cli.run_all_checks", side_effect=[before, reread, after]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", True, "fixed"),
        ),
        patch(
            "tend.cli.fix_environment",
            return_value=CheckResult("environment", True, "fixed"),
        ) as fix_env,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 0, result.output
    fix_env.assert_called_once_with("owner/repo", ["main"])


def test_cli_check_fix_configures_subscription_refresh_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path, "bot_name: test-bot\nharness: codex\n")
    monkeypatch.chdir(tmp_path)
    before = [
        CheckResult("branch-protection:main", True, "protected"),
        CheckResult("codex-refresh-environment", False, "missing"),
    ]
    after = [
        CheckResult("branch-protection:main", True, "protected"),
        CheckResult("codex-refresh-environment", True, "configured"),
    ]
    with (
        patch("tend.cli.run_all_checks", side_effect=[before, after]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch(
            "tend.cli.fix_environment",
            return_value=CheckResult("codex-refresh-environment", True, "fixed"),
        ) as fix_env,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 0, result.output
    fix_env.assert_called_once_with("owner/repo", ["main"], CODEX_REFRESH_ENVIRONMENT)


# ---------------------------------------------------------------------------
# CLI: init reminder
# ---------------------------------------------------------------------------


def test_init_prints_check_reminder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["init"])
    assert result.exit_code == 0
    assert "tend check" in result.output


# ---------------------------------------------------------------------------
# Environment gate
#
# The environment is the mechanism, not a nicety: a job naming it runs only
# from a ref in its deployment branch policy, which is what refuses a workflow
# pushed to a feature branch before its first step. Each way the policy can be
# too generous is a way the secrets come back.
# ---------------------------------------------------------------------------


def _env_gh(env_body: str | None, policies: str = "main"):
    """`policies` is the newline-joined branch-policy names the API returns."""

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        url = _url(args)
        if url.endswith("deployment-branch-policies"):
            return _make_completed(
                "\n".join(
                    json.dumps({"type": "branch", "name": n}) for n in policies.split()
                )
                + "\n"
            )
        if url.endswith("environments/tend"):
            if env_body is None:
                return _make_completed(returncode=1)
            return _make_completed(env_body)
        return _make_completed(returncode=1)

    return fake


def test_environment_missing_fails() -> None:
    with patch("tend.checks._gh", side_effect=_env_gh(None)):
        result = check_environment("owner/repo", ["main"])
    assert result.passed is False
    assert "not found" in result.message


def test_environment_without_branch_policy_fails() -> None:
    """No policy means every ref reaches the secrets, including a bot branch."""
    with patch(
        "tend.checks._gh",
        side_effect=_env_gh(json.dumps({"deployment_branch_policy": None})),
    ):
        result = check_environment("owner/repo", ["main"])
    assert result.passed is False
    assert "no deployment branch policy" in result.message


def test_environment_protected_branches_policy_fails() -> None:
    """`protected_branches` keys on whether a ruleset covers the branch, not on
    who may push it, so a branch the bot can push can still be admitted."""
    body = json.dumps(
        {
            "deployment_branch_policy": {
                "protected_branches": True,
                "custom_branch_policies": False,
            }
        }
    )
    with patch("tend.checks._gh", side_effect=_env_gh(body)):
        result = check_environment("owner/repo", ["main"])
    assert result.passed is False
    assert "all protected branches" in result.message


def test_environment_extra_admitted_branch_fails() -> None:
    """A ref tend does not verify the bot is kept off must not be admitted."""
    body = json.dumps(
        {
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            }
        }
    )
    with patch("tend.checks._gh", side_effect=_env_gh(body, policies="main\nstaging")):
        result = check_environment("owner/repo", ["main"])
    assert result.passed is False
    assert "staging" in result.message


def test_environment_admitting_only_verified_refs_passes() -> None:
    body = json.dumps(
        {
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            }
        }
    )
    with patch("tend.checks._gh", side_effect=_env_gh(body, policies="main\nrelease")):
        result = check_environment("owner/repo", ["main", "release"])
    assert result.passed is True


def test_environment_rejects_tag_named_like_the_default_branch() -> None:
    body = json.dumps(
        {
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            }
        }
    )

    def fake(*args, **kwargs):
        if _url(args).endswith("deployment-branch-policies"):
            return _make_completed('{"type":"tag","name":"main","id":1}\n')
        return _make_completed(body)

    with patch("tend.checks._gh", side_effect=fake):
        checked = check_environment("owner/repo", ["main"], CODEX_REFRESH_ENVIRONMENT)
    assert checked.passed is False
    assert "non-branch refs" in checked.message


def test_environment_missing_admitted_ref_fails() -> None:
    """A ref the policy omits refuses every workflow triggered on it, which
    fails closed — invisible unless the check that owns the setup says so."""
    body = json.dumps(
        {
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            }
        }
    )
    with patch("tend.checks._gh", side_effect=_env_gh(body, policies="main")):
        result = check_environment("owner/repo", ["main", "release"])
    assert result.passed is False
    assert "does not admit release" in result.message


def test_operational_refs_excludes_unverified_branches() -> None:
    """A branch whose protection could not be verified — it 404s because it
    does not exist yet — must not be admitted. Admitting it names a ref the bot
    can then create, and the merge restriction gates `update`, not `creation`,
    so a workflow pushed on that new branch would read the secrets."""
    results = [
        CheckResult("branch-protection:main", True, ""),
        CheckResult("branch-protection:release", None, "API error: HTTP 404"),
        CheckResult("branch-protection:staging", False, "NOT protected"),
        CheckResult("bot-permission", True, ""),
    ]
    assert operational_refs(results) == ["main"]


def test_yolo_workflows_require_exact_generated_output() -> None:
    cfg = _config(merge="yolo")
    files = {workflow.filename: workflow.content for workflow in generate_all(cfg)}

    assert check_yolo_workflows(files, cfg).passed is True

    changed = dict(files)
    changed["tend-nightly.yaml"] += "\n# stale\n"
    result = check_yolo_workflows(changed, cfg)
    assert result.passed is False
    assert "tend-nightly.yaml" in result.message
    assert "tend init" in result.message
    assert "credential-environments" not in result.message


def test_yolo_workflows_unknown_when_canonical_owner_is_unresolved() -> None:
    """Without the owner, the expected output lacks the fork guard every
    committed file carries, so a comparison could only report a false drift."""
    cfg = _config(merge="yolo")
    current = replace(cfg, repo_owner="owner")
    files = {w.filename: w.content for w in generate_all(current)}
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_gh_all_pass()),
        patch(
            "tend.checks.detect_canonical_owner",
            side_effect=OwnerLookupError("Could not read repos/owner/repo"),
        ),
        patch("tend.checks._fetch_workflow_files", return_value=files),
    ):
        results = run_all_checks(cfg, repo="owner/repo")

    result = next(r for r in results if r.name == "yolo-workflows")
    assert result.passed is None


@pytest.mark.parametrize("generated_drift", [False, True])
def test_yolo_workflows_reject_other_users_of_tend_environment(
    generated_drift: bool,
) -> None:
    cfg = _config(merge="yolo")
    files = {workflow.filename: workflow.content for workflow in generate_all(cfg)}
    if generated_drift:
        files["tend-nightly.yaml"] += "\n# stale\n"
    files["publish.yaml"] = """\
on: push
jobs:
  publish:
    runs-on: ubuntu-latest
    environment: tend
    steps: []
"""

    result = check_yolo_workflows(files, cfg)

    assert result.passed is False
    assert "publish.yaml" in result.message
    assert ("tend init" in result.message) is generated_drift
    assert "credential-environments" in result.message


def test_yolo_workflows_environment_names_are_case_insensitive() -> None:
    cfg = _config(merge="yolo")
    files = {workflow.filename: workflow.content for workflow in generate_all(cfg)}
    files["publish.yaml"] = """\
on: push
jobs:
  publish:
    runs-on: ubuntu-latest
    environment: TEND
    steps: []
"""

    result = check_yolo_workflows(files, cfg)

    assert result.passed is False
    assert "publish.yaml" in result.message


def test_yolo_workflows_reject_external_reusable_workflows() -> None:
    cfg = _config(merge="yolo")
    files = {workflow.filename: workflow.content for workflow in generate_all(cfg)}
    files["publish.yaml"] = """\
on: push
jobs:
  publish:
    uses: other/repo/.github/workflows/publish.yaml@v1
"""

    result = check_yolo_workflows(files, cfg)

    assert result.passed is False
    assert "external or ref-qualified reusable workflows" in result.message
    assert "publish.yaml" in result.message
    assert "tend init" not in result.message
    assert "./.github/workflows/..." in result.message


def test_yolo_workflows_reject_ref_qualified_same_repo_workflows() -> None:
    cfg = _config(merge="yolo")
    files = {workflow.filename: workflow.content for workflow in generate_all(cfg)}
    files["publish.yaml"] = """\
on: push
jobs:
  publish:
    uses: owner/repo/.github/workflows/old-deploy.yaml@v1
"""

    result = check_yolo_workflows(files, cfg)

    assert result.passed is False
    assert "external or ref-qualified reusable workflows" in result.message
    assert "publish.yaml" in result.message


def test_yolo_workflows_reject_unresolved_environment_names() -> None:
    cfg = _config(merge="yolo")
    files = {workflow.filename: workflow.content for workflow in generate_all(cfg)}
    files["publish.yaml"] = """\
on: push
jobs:
  publish:
    runs-on: ubuntu-latest
    environment: ${{ github.ref_name }}
    steps: []
"""

    result = check_yolo_workflows(files, cfg)

    assert result.passed is False
    assert "environment use could not be resolved" in result.message
    assert "tend init" not in result.message
    assert "Resolve unreadable or dynamic environment use" in result.message


def test_unverified_protected_branch_is_not_demanded() -> None:
    """End to end: configuring a protected branch that does not exist yet must
    not make the check demand a policy entry for it — `--fix` would comply, and
    the bot could then mint the ref."""

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        if _url(args).endswith("branches/release"):
            return _make_completed(stderr="gh: Not Found (HTTP 404)", returncode=1)
        return _gh_all_pass()(*args, **kwargs)

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=fake),
    ):
        results = run_all_checks(
            _config(protected_branches=["release"]), repo="owner/repo"
        )
    env = next(r for r in results if r.name == "environment")
    assert env.passed is True, env.message
    assert "release" not in env.message


def _credential_env_gh(
    environments: dict[str, tuple[list[str], dict, str]],
    tag_rulesets: dict[str, dict] | None = None,
    workflows: dict[str, str | None] | None = None,
    unreadable_workflows: bool = False,
    login: str | None = None,
):
    """A `_gh` fake serving the calls `check_credential_environments` makes: the
    environment list, carrying each environment's detail; per environment its
    secret names and deployment-branch-policy lines (`"<type> <name>"` per line); the tag
    rulesets (id → detail) the tag gate reads when a policy admits tags; the
    workflow tree the OIDC and trigger reads parse; and `user`, answering
    `login` (or returncode=1 if None)."""
    tag_rulesets = tag_rulesets or {}

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        if "graphql" in args:
            if unreadable_workflows:
                return _make_completed(returncode=1)
            return _make_completed(_workflow_tree(workflows or {}))
        url = args[-3] if "--jq" in args else args[-1]
        if url == "user":
            return _login_response(login)
        if url.endswith("/environments"):
            return _make_completed(
                _environment_listing(
                    *(
                        {"name": env_name, **detail}
                        for env_name, (_, detail, _) in environments.items()
                    )
                )
            )
        if url.endswith("/rulesets"):
            return _make_completed(
                _ruleset_listing(
                    *((ruleset_id, "Tags", "tag") for ruleset_id in tag_rulesets)
                )
            )
        for ruleset_id, detail in tag_rulesets.items():
            if url.endswith(f"/rulesets/{ruleset_id}"):
                return _make_completed(json.dumps(detail))
        for env_name, (secrets, _, policies) in environments.items():
            # Matched percent-encoded, as GitHub answers: a name is one path
            # segment, so a caller that interpolates it raw addresses another
            # environment (or none) once the name holds a `/`.
            seg = quote(env_name, safe="")
            if url.endswith(f"/environments/{seg}/deployment-branch-policies"):
                entries = [
                    dict(zip(("type", "name"), line.split(" ", 1)))
                    for line in policies.splitlines()
                    if line
                ]
                return _make_completed("\n".join(json.dumps(e) for e in entries) + "\n")
            if url.endswith(f"/environments/{seg}/secrets"):
                return _make_completed("\n".join(secrets) + "\n")
        return _make_completed(returncode=1)

    return fake


def _reviewers(*entries: tuple[str, str]) -> dict:
    return {
        "protection_rules": [
            {
                "type": "required_reviewers",
                "reviewers": [
                    {"type": kind, "reviewer": {"login": who, "slug": who}}
                    for kind, who in entries
                ],
            }
        ]
    }


_ADMIN_TAG_RULESET = {
    "conditions": {"ref_name": {"include": ["~ALL"], "exclude": []}},
    "rules": [{"type": "creation"}, {"type": "update"}],
    "bypass_actors": [_role_actor(ROLE_ID_ADMIN)],
    # Real responses always carry the caller's own verdict; an admin caller
    # reading the full list bypasses via the admin role, so "always".
    "current_user_can_bypass": "always",
}

# An environment detail whose policy is the custom named-list mode; the list
# itself is served by the deployment-branch-policies endpoint.
_CUSTOM_POLICY = {
    "deployment_branch_policy": {
        "protected_branches": False,
        "custom_branch_policies": True,
    }
}


_GENERATED_JOB = """\
name: tend-review
on: pull_request_target
jobs:
  review:
    runs-on: ubuntu-24.04
    environment:
      name: tend
      deployment: false
    steps:
      - run: echo hello
"""


def test_environment_deployments_passes_on_the_generated_shape() -> None:
    """The block the `environment()` macro emits files no deployment."""
    with patch(
        "tend.checks._fetch_workflow_files",
        return_value={"tend-review.yaml": _GENERATED_JOB},
    ):
        result = check_environment_deployments("owner/repo")
    assert result.passed is True


def test_environment_deployments_flags_the_shorthand() -> None:
    """`environment: tend` gates the job exactly as well, so nothing else in
    the repo fails — the only symptom is a deployment record posted on every
    push to every PR, which is why this check exists at all."""
    text = _GENERATED_JOB.replace(
        "    environment:\n      name: tend\n      deployment: false\n",
        "    environment: tend\n",
    )
    with patch(
        "tend.checks._fetch_workflow_files", return_value={"tend-review.yaml": text}
    ):
        result = check_environment_deployments("owner/repo")
    assert result.passed is False
    assert "tend-review.yaml job 'review'" in result.message


def test_environment_deployments_flags_deployment_true() -> None:
    """Spelling the default out loud files the same record."""
    text = _GENERATED_JOB.replace("deployment: false", "deployment: true")
    with patch(
        "tend.checks._fetch_workflow_files", return_value={"tend-review.yaml": text}
    ):
        result = check_environment_deployments("owner/repo")
    assert result.passed is False


@pytest.mark.parametrize("environment", ["TEND", "TEND-CODEX-REFRESH"])
def test_environment_deployments_matches_tend_case_insensitively(
    environment: str,
) -> None:
    text = _GENERATED_JOB.replace("name: tend", f"name: {environment}").replace(
        "deployment: false", "deployment: true"
    )
    with patch("tend.checks._fetch_workflow_files", return_value={"manual.yaml": text}):
        result = check_environment_deployments("owner/repo")
    assert result.passed is False


def test_environment_deployments_leaves_real_deploy_targets_alone() -> None:
    """A release environment deploys something, so its record is the point.
    The check is the operational-secret environment's, not every job's."""
    text = _GENERATED_JOB.replace(
        "      name: tend\n      deployment: false\n", "      name: release\n"
    )
    # Without this the substitution could silently miss and leave a compliant
    # `tend` job behind, which passes for the wrong reason.
    assert "      name: release\n" in text and "      name: tend\n" not in text
    with patch(
        "tend.checks._fetch_workflow_files", return_value={"release.yaml": text}
    ):
        result = check_environment_deployments("owner/repo")
    assert result.passed is True


def test_environment_deployments_unreadable_does_not_pass() -> None:
    """A workflow tend could not read holds jobs it cannot vouch for, so the
    claim is withheld rather than granted."""
    with patch("tend.checks._fetch_workflow_files", return_value={"opaque.yaml": None}):
        result = check_environment_deployments("owner/repo")
    assert result.passed is None


def test_credential_environments_none_holding_secrets_passes() -> None:
    """Before the migration nothing holds any secret, and an environment
    holding none has nothing to gate."""
    fake = _credential_env_gh({"tend": ([], {}, ""), "github-pages": ([], {}, "")})
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is True


def test_credential_environments_covers_release_secrets() -> None:
    """The sweep is every secret, not the operational names: an ungated
    environment holding only a release token is readable by a workflow the
    bot pushes naming it, which is the same exposure with a different key."""
    fake = _credential_env_gh({"pypi": (["PYPI_TOKEN"], {}, "")})
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False
    assert "pypi" in result.message


def test_credential_environments_tend_is_gated_by_its_policy() -> None:
    """`tend` earns its pass from the branch policy the `environment` check
    verifies, so holding the secrets there is not a finding."""
    fake = _credential_env_gh({"tend": (["T1", "T2"], {}, "")})
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is True
    assert "tend" in result.message


def test_credential_environments_matches_tend_case_insensitively() -> None:
    fake = _credential_env_gh({"TEND": (["T1", "T2"], {}, "")})
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is True
    assert "TEND" in result.message


def test_credential_environments_flags_an_ungated_holder() -> None:
    """No reviewer and no policy leaves the secrets on every ref."""
    fake = _credential_env_gh({"tend-manual": (["T1"], {"protection_rules": []}, "")})
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False
    assert "no required reviewers" in result.message


def test_credential_environments_is_keyed_on_secrets_not_on_the_name() -> None:
    """The gate must not depend on the name `tend-manual`: renaming the
    environment, or standing a second one beside it, must still be checked."""
    fake = _credential_env_gh({"smoke-secrets": (["T2"], {"protection_rules": []}, "")})
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False
    assert "smoke-secrets" in result.message


def test_credential_environments_reads_a_name_containing_a_space() -> None:
    """GitHub admits a space in an environment name, and the list endpoint
    returns one name per line. Splitting on whitespace instead made two names
    that exist nowhere; both 404, and the first 404 returned the whole check
    as skipped-for-want-of-admin — so a repo could hold an ungated credential
    and read PASS-adjacent silence."""
    fake = _credential_env_gh(
        {"staging deploy": (["T1"], {"protection_rules": []}, "")}
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False, result.message
    assert "staging deploy" in result.message


def test_credential_environments_reads_a_name_containing_a_slash() -> None:
    """The other half of the same failure: GitHub admits `/` in an environment
    name too, and a name is one path segment. Interpolating it raw addressed a
    path that 404s, which is the same skipped-for-want-of-admin return as the
    split above — so the name survives the read only to be lost on the way back
    out. Verified against live GitHub: an environment named `a/b probe` lists
    under that name, `gh api repos/<r>/environments/a/b probe/secrets` exits 1
    with 404, and the percent-encoded path resolves."""
    fake = _credential_env_gh({"a/b probe": (["T1"], {"protection_rules": []}, "")})
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False, result.message
    assert "a/b probe" in result.message


def test_credential_environments_accepts_a_human_reviewer() -> None:
    fake = _credential_env_gh(
        {"tend-manual": (["T1"], _reviewers(("User", "maintainer")), "")}
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is True


def test_credential_environments_rejects_the_bot_as_reviewer() -> None:
    """Case-insensitively: GitHub logins are, and the config takes whatever
    case the maintainer typed."""
    fake = _credential_env_gh(
        {"tend-manual": (["T1"], _reviewers(("User", "Bot")), "")}
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments(
            "owner/repo", _config(bot_name="bot"), ["main"]
        )
    assert result.passed is False
    assert "approves its own run" in result.message


def test_credential_environments_team_reviewer_is_unverifiable() -> None:
    """Team membership is invisible here, so the bot may be in it — the same
    stance the ruleset check takes on a Team bypass actor."""
    fake = _credential_env_gh(
        {"tend-manual": (["T1"], _reviewers(("Team", "maints")), "")}
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False
    assert "team" in result.message


def test_credential_environments_accepts_a_verified_branch_policy() -> None:
    """A reviewer is one gate; a policy admitting only verified refs is the
    other — a deploy environment pinned to the default branch needs no human."""
    fake = _credential_env_gh(
        {"deploy": (["DEPLOY_KEY"], _CUSTOM_POLICY, "branch main")}
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is True


def test_credential_environments_rejects_an_unverified_branch_policy() -> None:
    """A policy entry naming a ref outside the verified set is one the bot may
    be able to write — including a pattern, which cannot be verified at all."""
    fake = _credential_env_gh(
        {"deploy": (["DEPLOY_KEY"], _CUSTOM_POLICY, "branch staging")}
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False
    assert "staging" in result.message


def test_credential_environments_accepts_tags_under_an_admin_ruleset() -> None:
    """A release environment must admit tags to run on tag pushes; that is a
    gate only while an all-tags ruleset keeps the bot from minting one."""
    fake = _credential_env_gh(
        {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main\ntag v*")},
        tag_rulesets={"7": _ADMIN_TAG_RULESET},
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is True, result.message


def test_yolo_keeps_tag_only_credentials_behind_admin_tags() -> None:
    release = {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "tag v*")}
    cfg = _config(merge="yolo")
    with patch(
        "tend.checks._gh",
        side_effect=_credential_env_gh(release, tag_rulesets={"7": _ADMIN_TAG_RULESET}),
    ):
        assert check_credential_environments("owner/repo", cfg, ["main"]).passed is True
    with patch("tend.checks._gh", side_effect=_credential_env_gh(release)):
        result = check_credential_environments("owner/repo", cfg, ["main"])
    assert result.passed is False
    assert "admits tags" in result.message


def test_credential_environments_rejects_tags_without_a_ruleset() -> None:
    """With no admin-gated all-tags ruleset, a tag entry admits a ref the bot
    can create, workflow file and all."""
    fake = _credential_env_gh(
        {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main\ntag v*")}
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False
    assert "admits tags" in result.message


def test_credential_environments_withheld_bypass_list_is_unknown() -> None:
    """GitHub omits `bypass_actors` below repo admin, so a write-scoped token
    that isn't the bot's reads the gating ruleset as unverifiable rather than
    absent — its own `current_user_can_bypass` proves nothing about the bot.
    Calling that a failure would fail on exactly the shape tend prescribes,
    while a maintainer running the same check as admin sees it pass."""
    withheld = {k: v for k, v in _ADMIN_TAG_RULESET.items() if k != "bypass_actors"}
    withheld["current_user_can_bypass"] = "never"
    fake = _credential_env_gh(
        {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main\ntag v*")},
        tag_rulesets={"7": withheld},
        login="a-maintainer",
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is None, result.message
    assert "release" in result.message


def test_credential_environments_bot_run_reads_its_own_bypass_verdict() -> None:
    """The nightly runs as the bot — exactly the identity whose bypass
    matters — so GitHub's `current_user_can_bypass: never` settles the tag
    gate that the withheld `bypass_actors` list leaves unverifiable."""
    withheld = {k: v for k, v in _ADMIN_TAG_RULESET.items() if k != "bypass_actors"}
    withheld["current_user_can_bypass"] = "never"
    fake = _credential_env_gh(
        {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main\ntag v*")},
        tag_rulesets={"7": withheld},
        login="bot",
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is True, result.message


def test_credential_environments_confirmed_bad_ref_outranks_a_withheld_list() -> None:
    """An entry naming an unverified ref is a finding the token did settle, so
    it must not be downgraded to unknown by a tag entry it could not. The API
    returns policy entries in creation order, so whichever comes first would
    otherwise decide the verdict."""
    withheld = {k: v for k, v in _ADMIN_TAG_RULESET.items() if k != "bypass_actors"}
    for order in ("tag v*\nbranch staging", "branch staging\ntag v*"):
        fake = _credential_env_gh(
            {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, order)},
            tag_rulesets={"7": withheld},
        )
        with patch("tend.checks._gh", side_effect=fake):
            result = check_credential_environments("owner/repo", _config(), ["main"])
        assert result.passed is False, f"{order}: {result.message}"
        assert "staging" in result.message


def test_credential_environments_unlistable_branch_policy_is_unknown() -> None:
    """Listing the policy entries can fail on permission alone, and an unread
    list is not a gate confirmed absent — the same reason a withheld bypass
    list reports unknown."""
    inner = _credential_env_gh(
        {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")}
    )

    def fake(*args, **kwargs):
        url = args[-3] if "--jq" in args else args[-1]
        if url.endswith("/deployment-branch-policies"):
            return _make_completed(returncode=1)
        return inner(*args, **kwargs)

    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is None, result.message
    assert "cannot list" in result.message


def test_credential_environments_bot_bypassable_tag_ruleset_does_not_gate() -> None:
    """A tag ruleset whose bypass list includes a write-level role is one the
    bot walks through, so it must not credit the tag entries."""
    bypassable = dict(_ADMIN_TAG_RULESET, bypass_actors=[_role_actor(ROLE_ID_WRITE)])
    fake = _credential_env_gh(
        {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "tag v*")},
        tag_rulesets={"7": bypassable},
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is False
    assert "admits tags" in result.message


def test_credential_environments_unreadable_does_not_pass() -> None:
    """A 403 listing secrets must not read as 'holds none' — that would clear
    an ungated environment whenever the request failed."""

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        url = args[-3] if "--jq" in args else args[-1]
        if url.endswith("/environments"):
            return _make_completed(_environment_listing("tend-manual"))
        return _make_completed(stderr="HTTP 403", returncode=1)

    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments("owner/repo", _config(), ["main"])
    assert result.passed is None


# ---------------------------------------------------------------------------
# What the workflows add to the sweep: OIDC, and triggers the bot steers
#
# A trusted-publishing repo stores no secret at all, so a sweep keyed on
# stored secrets walks past exactly the repos that publish. And a ref policy
# gates which ref a run starts from, not who starts it, so a trigger the bot
# both fires and fills in escapes it.
# ---------------------------------------------------------------------------

_OIDC_PUBLISH = """
name: release
on:
  push:
    tags: ["v*"]
jobs:
  publish:
    runs-on: ubuntu-latest
    environment: pypi
    permissions:
      id-token: write
    steps:
      - run: echo publish
"""


def _credential_check(
    environments: dict[str, tuple[list[str], dict, str]], **kwargs
) -> CheckResult:
    fake = _credential_env_gh(environments, **kwargs)
    with patch("tend.checks._gh", side_effect=fake):
        return check_credential_environments("owner/repo", _config(), ["main"])


def test_credential_environments_names_are_case_insensitive() -> None:
    result = _credential_check(
        {"PyPI": ([], _CUSTOM_POLICY, "branch main")},
        workflows={
            "publish.yaml": (
                "on: repository_dispatch\njobs:\n  publish:\n"
                "    environment: pYpI\n    permissions:\n      id-token: write\n"
            )
        },
    )
    assert result.passed is False
    assert "PyPI" in result.message


def test_credential_environments_oidc_environment_without_secrets_is_swept() -> None:
    """Trusted publishing stores no secret: the credential is the OIDC token
    the environment's name appears in. An ungated environment a publish job
    mints one in is the same exposure as an ungated token."""
    result = _credential_check(
        {"pypi": ([], {"protection_rules": []}, "")},
        workflows={"release.yaml": _OIDC_PUBLISH},
    )
    assert result.passed is False
    assert "pypi" in result.message


def test_credential_environments_environment_holding_nothing_is_ignored() -> None:
    """A repo that publishes nothing must not be told it is misconfigured: an
    environment with no secret and no OIDC job is a deployment label."""
    result = _credential_check(
        {"github-pages": ([], {"protection_rules": []}, "")},
        workflows={
            "pages.yaml": "on: push\njobs:\n  build:\n    environment: github-pages\n"
        },
    )
    assert result.passed is True


def test_credential_environments_oidc_outside_any_environment_fails() -> None:
    """Named in no environment, the minted token carries no environment claim
    and nothing gates the ref it comes from."""
    result = _credential_check(
        {},
        workflows={
            "release.yaml": (
                "on: push\n"
                "jobs:\n"
                "  publish:\n"
                "    permissions:\n"
                "      id-token: write\n"
                "    steps:\n"
                "      - run: echo publish\n"
            )
        },
    )
    assert result.passed is False
    assert "id-token: write" in result.message
    assert "release.yaml:publish" in result.message


def test_credential_environments_write_all_grants_oidc() -> None:
    """`permissions: write-all` is the shorthand that includes `id-token`."""
    result = _credential_check(
        {},
        workflows={
            "release.yaml": (
                "on: push\npermissions: write-all\njobs:\n  publish:\n"
                "    steps:\n      - run: echo publish\n"
            )
        },
    )
    assert result.passed is False
    assert "id-token: write" in result.message


def test_credential_environments_job_permissions_replace_the_workflow_block() -> None:
    """GitHub's `permissions:` does not merge — a job block replaces the
    workflow one outright, so a job that drops `id-token` mints nothing."""
    result = _credential_check(
        {},
        workflows={
            "release.yaml": (
                "on: push\n"
                "permissions:\n"
                "  id-token: write\n"
                "jobs:\n"
                "  publish:\n"
                "    permissions:\n"
                "      contents: read\n"
                "    steps:\n"
                "      - run: echo publish\n"
            )
        },
    )
    assert result.passed is True


def test_credential_environments_steerable_trigger_defeats_a_ref_policy() -> None:
    """A write-scoped actor creating a release against an existing tag takes no
    tag operation, and writes the run's payload itself — so the policy admits
    the ref and the bot supplies the code."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "release.yaml": (
                "on:\n"
                "  release:\n"
                "    types: [published]\n"
                "jobs:\n"
                "  publish:\n"
                "    environment: pypi\n"
                "    steps:\n"
                "      - run: echo publish\n"
            )
        },
    )
    assert result.passed is False
    assert "`release`" in result.message


def test_yolo_main_credentials_reject_a_steerable_trigger() -> None:
    fake = _credential_env_gh(
        {"deploy": (["DEPLOY_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "deploy.yaml": (
                "on: repository_dispatch\njobs:\n  deploy:\n    environment: deploy\n"
            )
        },
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments(
            "owner/repo", _config(merge="yolo"), ["main"]
        )
    assert result.passed is False
    assert "`repository_dispatch`" in result.message


def test_yolo_tag_only_credentials_still_reject_a_steerable_trigger() -> None:
    fake = _credential_env_gh(
        {"release": (["PYPI_TOKEN"], _CUSTOM_POLICY, "tag v*")},
        tag_rulesets={"7": _ADMIN_TAG_RULESET},
        workflows={
            "release.yaml": (
                "on:\n  release:\n    types: [published]\n"
                "jobs:\n  release:\n    environment: release\n"
            )
        },
    )
    with patch("tend.checks._gh", side_effect=fake):
        result = check_credential_environments(
            "owner/repo", _config(merge="yolo"), ["main"]
        )
    assert result.passed is False
    assert "`release`" in result.message


def test_credential_environments_steerable_trigger_outranks_an_unverified_tag() -> None:
    """The trigger defeats the policy whichever way the tag entry would have
    settled, so it is a finding the token did reach — it must not be held back
    to unknown by the entry it could not."""
    withheld = {k: v for k, v in _ADMIN_TAG_RULESET.items() if k != "bypass_actors"}
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main\ntag v*")},
        tag_rulesets={"7": withheld},
        workflows={
            "release.yaml": (
                "on:\n  release:\n    types: [published]\n"
                "jobs:\n  publish:\n    environment: pypi\n"
            )
        },
    )
    assert result.passed is False, result.message
    assert "`release`" in result.message


def test_credential_environments_reviewers_cover_a_steerable_trigger() -> None:
    """Required reviewers gate every trigger, ref-independent — the one control
    that covers the triggers a ref policy cannot."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _reviewers(("User", "maintainer")), "")},
        workflows={
            "release.yaml": (
                "on:\n  release:\n    types: [published]\n"
                "jobs:\n  publish:\n    environment: pypi\n"
            )
        },
    )
    assert result.passed is True


def test_credential_environments_input_free_dispatch_is_not_steerable() -> None:
    """Without inputs a dispatch runs the code the ref already carries, so
    against an admitted ref it re-publishes what an admin published."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "release.yaml": (
                "on:\n"
                "  workflow_dispatch:\n"
                "  push:\n"
                "    tags: ['v*']\n"
                "jobs:\n"
                "  publish:\n"
                "    environment: pypi\n"
            )
        },
    )
    assert result.passed is True


def test_credential_environments_unclassified_trigger_counts_as_steerable() -> None:
    """Tend names the ref-fixed triggers, so one it has never heard of — a
    trigger GitHub adds later — fails closed rather than passing silently."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "release.yaml": (
                "on:\n  some_future_event:\njobs:\n  publish:\n    environment: pypi\n"
            )
        },
    )
    assert result.passed is False
    assert "`some_future_event`" in result.message


def test_credential_environments_deployment_is_steerable() -> None:
    """A write-access actor creates a deployment against any existing ref with
    a `payload` of its own, as it supplies `client_payload` to a dispatch."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "deploy.yaml": (
                "on: deployment\njobs:\n  publish:\n    environment: pypi\n"
            )
        },
    )
    assert result.passed is False
    assert "`deployment`" in result.message


def test_credential_environments_callable_workflow_takes_its_callers_triggers() -> None:
    """`workflow_call` is not itself a way in: a callee reached only from a
    ref-fixed caller is gated by the ref policy like the caller."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "caller.yaml": (
                "on:\n  push:\n    branches: [main]\n"
                "jobs:\n  call:\n    uses: ./.github/workflows/publish.yaml\n"
            ),
            "publish.yaml": (
                "on: workflow_call\njobs:\n  publish:\n    environment: pypi\n"
            ),
        },
    )
    assert result.passed is True


def test_credential_environments_unknown_reviewer_type_is_unresolved() -> None:
    """A reviewer type other than User or Team names a principal whose relation
    to the bot tend cannot read, so it does not count as a gate — and an entry
    without a login no longer crashes the check."""
    gate = {
        "protection_rules": [
            {
                "type": "required_reviewers",
                "reviewers": [{"type": "SomeFutureType", "reviewer": {"id": 7}}],
            }
        ]
    }
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], gate, "")},
        workflows={
            "release.yaml": (
                "on:\n  release:\n    types: [published]\n"
                "jobs:\n  publish:\n    environment: pypi\n"
            )
        },
    )
    assert result.passed is False
    assert "SomeFutureType" in result.message


def test_credential_environments_dispatch_with_inputs_is_steerable() -> None:
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "release.yaml": (
                "on:\n"
                "  workflow_dispatch:\n"
                "    inputs:\n"
                "      version:\n"
                "        required: true\n"
                "jobs:\n"
                "  publish:\n"
                "    environment: pypi\n"
            )
        },
    )
    assert result.passed is False
    assert "`workflow_dispatch`" in result.message


def test_credential_environments_reusable_workflow_inherits_caller_triggers() -> None:
    """A reusable workflow's own `on:` says only that it is callable; what can
    start it is whatever starts its callers."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "dispatch.yaml": (
                "on:\n"
                "  repository_dispatch:\n"
                "    types: [publish]\n"
                "jobs:\n"
                "  call:\n"
                "    uses: ./.github/workflows/publish.yaml\n"
            ),
            "publish.yaml": (
                "on:\n  workflow_call:\njobs:\n  publish:\n    environment: pypi\n"
            ),
        },
    )
    assert result.passed is False
    assert "`repository_dispatch`" in result.message


def test_credential_environments_reusable_caller_job_is_not_ungated_oidc() -> None:
    """A `uses:` job declares no environment of its own and mints nothing —
    its `permissions:` only caps what the callee may request."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "release.yaml": (
                "on: push\n"
                "jobs:\n"
                "  call:\n"
                "    uses: ./.github/workflows/publish.yaml\n"
                "    permissions:\n"
                "      id-token: write\n"
            ),
            "publish.yaml": (
                "on:\n  workflow_call:\njobs:\n  publish:\n    environment: pypi\n"
            ),
        },
    )
    assert result.passed is True


def test_credential_environments_absolute_self_call_is_unverified() -> None:
    """Ref-qualified calls may run different code from the inspected tree."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "dispatch.yaml": (
                "on:\n"
                "  repository_dispatch:\n"
                "    types: [publish]\n"
                "jobs:\n"
                "  call:\n"
                "    uses: owner/repo/.github/workflows/publish.yaml@main\n"
            ),
            "publish.yaml": (
                "on:\n  workflow_call:\njobs:\n  publish:\n    environment: pypi\n"
            ),
        },
    )
    assert result.passed is None
    assert "ref-qualified or external workflow" in result.message


def test_credential_environments_own_triggers_reach_a_callable_workflow() -> None:
    """`workflow_call` alongside triggers of its own widens the way in rather
    than replacing it: the workflow's own `on:` still starts it here, so an
    uncallable-from-here verdict would walk past an ungated credential this
    repo really can spend."""
    result = _credential_check(
        {"pypi": ([], {"protection_rules": []}, "")},
        workflows={
            "tests.yaml": (
                "on:\n"
                "  pull_request:\n"
                "  push:\n"
                "    branches: [main]\n"
                "  schedule:\n"
                "    - cron: '49 10 * * *'\n"
                "  workflow_dispatch:\n"
                "  workflow_call:\n"
                "jobs:\n"
                "  deploy:\n"
                "    environment: pypi\n"
                "    permissions:\n"
                "      id-token: write\n"
            )
        },
    )
    assert result.passed is False, result.message
    assert "pypi" in result.message


def test_credential_environments_unreached_through_a_caller_spends_nothing() -> None:
    """The chain has to anchor on a workflow with triggers of its own: a caller
    that nothing here starts leaves its callee unreachable too, and what an
    unreachable job names is not this repo's to gate."""
    result = _credential_check(
        {"pypi": ([], {"protection_rules": []}, "")},
        workflows={
            "wrapper.yaml": (
                "on:\n"
                "  workflow_call:\n"
                "jobs:\n"
                "  call:\n"
                "    uses: ./.github/workflows/publish.yaml\n"
            ),
            "publish.yaml": (
                "on:\n"
                "  workflow_call:\n"
                "jobs:\n"
                "  publish:\n"
                "    environment: pypi\n"
                "    permissions:\n"
                "      id-token: write\n"
            ),
        },
    )
    assert result.passed is True, result.message


def test_credential_environments_unreached_reusable_workflow_spends_nothing() -> None:
    """A run belongs to the repo that starts it: an outside caller's run reads
    that repo's secrets, deploys to its environments, and mints OIDC for it. So
    the ungated 'pypi' here is not a credential this repo can spend, and the
    check must neither fail on it nor stop short of a verdict."""
    result = _credential_check(
        {"pypi": ([], {"protection_rules": []}, "")},
        workflows={
            "publish.yaml": (
                "on:\n"
                "  workflow_call:\n"
                "jobs:\n"
                "  publish:\n"
                "    environment: pypi\n"
                "    permissions:\n"
                "      id-token: write\n"
            )
        },
    )
    assert result.passed is True, result.message


def test_credential_environments_unreached_dynamic_environment_spends_nothing() -> None:
    """What an unreachable workflow leaves unreadable is not this repo's to
    gate either. A reusable deploy parameterised by its caller's input names no
    environment tend can resolve, and reporting that would hold the check at
    unverified for as long as the consumer keeps the workflow."""
    result = _credential_check(
        {"pypi": ([], {"protection_rules": []}, "")},
        workflows={
            "publish.yaml": (
                "on:\n"
                "  workflow_call:\n"
                "jobs:\n"
                "  publish:\n"
                "    environment: ${{ inputs.environment }}\n"
            )
        },
    )
    assert result.passed is True, result.message


def test_credential_environments_call_out_of_the_repo_is_unread() -> None:
    """The same fact the other way: a workflow this repo calls elsewhere
    deploys to *this* repo's environments, and its file cannot be read from
    here — so which environment a steerable run reaches is unknown."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "dispatch.yaml": (
                "on:\n"
                "  repository_dispatch:\n"
                "    types: [publish]\n"
                "jobs:\n"
                "  call:\n"
                "    uses: other/repo/.github/workflows/publish.yaml@v1\n"
            )
        },
    )
    assert result.passed is None
    assert "dispatch.yaml runs on `repository_dispatch`" in result.message
    assert "'call'" in result.message


def test_credential_environments_call_out_of_the_repo_granting_oidc_is_unread() -> None:
    """A calling job's `permissions:` cap what the callee may request, so one
    granting `id-token: write` mints on this repo's behalf — and whether the
    callee does it inside an environment is not visible here."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "release.yaml": (
                "on: push\n"
                "jobs:\n"
                "  call:\n"
                "    uses: other/repo/.github/workflows/publish.yaml@v1\n"
                "    permissions:\n"
                "      id-token: write\n"
            )
        },
    )
    assert result.passed is None
    assert "release.yaml job 'call' grants `id-token: write`" in result.message


def test_credential_environments_call_out_of_the_repo_changing_nothing() -> None:
    """With no steerable trigger to defeat the ref policy and no OIDC granted,
    the unread callee cannot change a verdict — and an unknown that changes no
    verdict is a skip for nothing."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], _CUSTOM_POLICY, "branch main")},
        workflows={
            "release.yaml": (
                "on: push\n"
                "jobs:\n"
                "  call:\n"
                "    uses: other/repo/.github/workflows/publish.yaml@v1\n"
            )
        },
    )
    assert result.passed is True, result.message


def test_credential_environments_dynamic_environment_name_is_unverified() -> None:
    result = _credential_check(
        {},
        workflows={
            "deploy.yaml": (
                "on: push\njobs:\n  deploy:\n    environment: ${{ github.ref_name }}\n"
            )
        },
    )
    assert result.passed is None
    assert "dynamically" in result.message


def test_credential_environments_unparsable_workflow_is_unverified() -> None:
    result = _credential_check({}, workflows={"broken.yaml": "jobs: {unclosed\n"})
    assert result.passed is None
    assert "could not be parsed" in result.message


def test_credential_environments_unreadable_workflow_tree_is_unverified() -> None:
    result = _credential_check({}, unreadable_workflows=True)
    assert result.passed is None
    assert ".github/workflows could not be read" in result.message


def test_credential_environments_untexted_blob_is_unverified() -> None:
    """GitHub serves no `text` for an oversized or binary blob; that is unread,
    not empty."""
    result = _credential_check({}, workflows={"release.yaml": None})
    assert result.passed is None
    assert "could not be read" in result.message


def test_credential_environments_a_definite_gap_outranks_unverified() -> None:
    """An unreadable corner must not downgrade a hole tend can already see."""
    result = _credential_check(
        {"pypi": (["PYPI_TOKEN"], {"protection_rules": []}, "")},
        workflows={"broken.yaml": "jobs: {unclosed\n"},
    )
    assert result.passed is False
    assert "pypi" in result.message


def test_fix_environment_reconciles_the_admitted_set() -> None:
    """The fix leaves exactly the admitted refs: it adds what is missing and
    drops what an earlier config left behind (a ref the bot may be able to
    push), while leaving an already-admitted ref alone — re-POSTing it errors,
    and deleting it would refuse every tend workflow."""
    calls: list[tuple[tuple[str, ...], dict]] = []

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        calls.append((args, kwargs))
        if _url(args).endswith("deployment-branch-policies"):
            return _make_completed(
                '{"type": "branch", "name": "main", "id": 1}\n'
                '{"type": "branch", "name": "stale", "id": 7}\n'
                '{"type": "tag", "name": "main", "id": 8}\n'
            )
        return _make_completed("{}")

    with patch("tend.checks._gh", side_effect=fake):
        result = fix_environment("owner/repo", ["main", "release"])

    assert result.passed is True
    added = {
        arg.split("=", 1)[1]
        for args, _ in calls
        for arg in args
        if arg.startswith("name=")
    }
    assert added == {"release"}
    deleted = {
        args[-1].rsplit("/", 1)[1]
        for args, _ in calls
        if "DELETE" in args and "deployment-branch-policies/" in args[-1]
    }
    assert deleted == {"7", "8"}

    # The PUT body is the security-critical half: `protected_branches` mode
    # admits any branch carrying a rule, including ones the bot can push, and
    # the check refuses it — so a fix writing that mode would leave check and
    # fix disagreeing forever with `--fix` reporting success.
    put_bodies = [
        json.loads(kwargs["input"]) for args, kwargs in calls if "PUT" in args
    ]
    assert put_bodies == [
        {
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            }
        }
    ]


def test_fix_environment_surfaces_a_failed_delete() -> None:
    """A stale ref left admitted is the hole the reconcile exists to close, so
    a failed delete must not report success."""

    def fake(*args, **kwargs) -> subprocess.CompletedProcess[str]:
        if _url(args).endswith("deployment-branch-policies"):
            return _make_completed('{"type": "branch", "name": "stale", "id": 7}\n')
        if "DELETE" in args:
            return _make_completed(stderr="HTTP 422", returncode=1)
        return _make_completed("{}")

    with patch("tend.checks._gh", side_effect=fake):
        result = fix_environment("owner/repo", ["main"])
    assert result.passed is False
    assert "stale" in result.message


# Actions policy API responses are external fixtures; all workflow generation,
# policy matching, pagination, reconciliation and CLI dispatch below are real.
def _actions_policy(
    *,
    policy_id: int = 1,
    events: tuple[str, ...] = ("pull_request_target",),
    include: tuple[str, ...] = (".github/workflows/tend-review.yaml",),
    exclude: tuple[str, ...] = (),
    enforcement: str = "active",
    rules: list[dict] | None = None,
) -> dict:
    return {
        "id": policy_id,
        "name": f"Custom policy {policy_id}",
        "enforcement": enforcement,
        "conditions": {
            "workflow_path": {"include": list(include), "exclude": list(exclude)}
        },
        "rules": rules
        if rules is not None
        else [
            {
                "type": "restrict_action_events",
                "parameters": {"allowed_events": list(events)},
            }
        ],
    }


def _actions_policy_summary(policy: dict, *, inherited: bool = False) -> dict:
    source = "orgs/owner" if inherited else "repos/owner/repo"
    return {
        "id": policy["id"],
        "name": policy["name"],
        "enforcement": policy["enforcement"],
        "_links": {
            "self": {
                "href": f"https://api.github.com/{source}/actions/policies/{policy['id']}"
            }
        },
    }


def _actions_policy_api(
    monkeypatch: pytest.MonkeyPatch,
    policies: list[dict],
    *,
    private: bool = False,
    inherited: bool = False,
    pages: int = 1,
):
    calls = []

    def api(*args, input=None):
        calls.append((args, input))
        endpoint = _url(args)
        if endpoint == "repos/owner/repo" and ".private" in args:
            return _make_completed(str(private).lower())
        if "--method" in args:
            assert args[args.index("--method") + 1] == "POST", (
                "Must not edit existing restrictions"
            )
            new = json.loads(input)
            new["id"] = len(policies) + 100
            policies.append(new)
            return _make_completed(json.dumps(new))
        if "/actions/policies?" in endpoint:
            summaries = [
                _actions_policy_summary(p, inherited=inherited) for p in policies
            ]
            listed_pages = [
                {"total_count": len(summaries), "policies": summaries[i::pages]}
                for i in range(pages)
            ]
            return _make_completed(json.dumps(listed_pages))
        if "/actions/policies/" in endpoint:
            policy_id = int(endpoint.rsplit("/", 1)[1])
            return _make_completed(
                json.dumps(next(p for p in policies if p["id"] == policy_id))
            )
        raise AssertionError(args)

    monkeypatch.setattr("tend.checks._gh", api)
    return calls


def test_actions_policy_missing_check_and_fix_preserves_generated_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policies = []
    calls = _actions_policy_api(monkeypatch, policies)
    cfg = _config(
        workflows={
            "review": WorkflowConfig(
                workflow_extra={
                    "on": {"workflow_dispatch": {}, "issues": {"types": ["opened"]}}
                }
            )
        }
    )
    before = check_actions_event_policy("owner/repo", cfg)
    assert before.passed is False
    assert "December 2, 2026" in before.message
    assert fix_actions_event_policy("owner/repo", cfg).passed is True
    assert len(policies) == 1
    assert policies[0]["conditions"] == {
        "workflow_path": {
            "include": [".github/workflows/tend-review.yaml"],
            "exclude": [],
        }
    }
    assert policies[0]["rules"] == [
        {
            "type": "restrict_action_events",
            "parameters": {
                "allowed_events": ["issues", "pull_request_target", "workflow_dispatch"]
            },
        }
    ]
    assert fix_actions_event_policy("owner/repo", cfg).passed is True
    assert sum(input is not None for _, input in calls) == 1
    assert any("--paginate" in args and "--slurp" in args for args, _ in calls)


@pytest.mark.parametrize(
    "policies, expected",
    [
        ([_actions_policy(include=("~ALL",))], True),
        ([_actions_policy(include=())], True),
        ([_actions_policy(), _actions_policy(policy_id=2, events=("push",))], False),
        ([_actions_policy(enforcement="evaluate")], False),
        ([_actions_policy(enforcement="disabled")], False),
        (
            [
                _actions_policy(
                    include=("~ALL",), exclude=(".github/workflows/tend-review.yaml",)
                )
            ],
            False,
        ),
        ([_actions_policy(include=(".github/workflows/other.yaml",))], False),
        ([_actions_policy(include=(".github/workflows/*.yaml",))], None),
        (
            [_actions_policy(include=("~ALL",), exclude=(".github/workflows/*.yaml",))],
            None,
        ),
        (
            [
                _actions_policy(
                    rules=[
                        {
                            "type": "restrict_actions_actors",
                            "parameters": {
                                "allowed_actors": [{"type": "User", "id": 1}]
                            },
                        }
                    ]
                )
            ],
            False,
        ),
    ],
)
def test_actions_policy_effective_inherited_scope(
    monkeypatch: pytest.MonkeyPatch, policies: list[dict], expected: bool | None
) -> None:
    calls = _actions_policy_api(monkeypatch, policies, inherited=True, pages=2)
    result = check_actions_event_policy("owner/repo", _config())
    assert result.passed is expected
    if any(p["enforcement"] == "active" for p in policies):
        assert any("orgs/owner/actions/policies/1" in args for args, _ in calls)
    if expected is not True:
        before = json.dumps(policies, sort_keys=True)
        fixed = fix_actions_event_policy("owner/repo", _config())
        if (
            expected is None
            or "blocks" in result.message
            or "actor restrictions" in result.message
        ):
            assert fixed.passed is expected
            assert json.dumps(policies, sort_keys=True) == before
            assert all(input is None for _, input in calls)
        else:
            assert fixed.passed is True
            assert sum(input is not None for _, input in calls) == 1


def test_actions_policy_applies_to_any_generated_target_and_disabled_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policies = []
    calls = _actions_policy_api(monkeypatch, policies)
    cfg = _config(
        workflows={
            "review": WorkflowConfig(enabled=False),
            "nightly": WorkflowConfig(
                workflow_extra={"on": {"pull_request_target": {"types": ["opened"]}}}
            ),
        }
    )
    assert fix_actions_event_policy("owner/repo", cfg).passed is True
    assert policies[0]["conditions"]["workflow_path"]["include"] == [
        ".github/workflows/tend-nightly.yaml"
    ]
    assert policies[0]["rules"][0]["parameters"]["allowed_events"] == [
        "pull_request_target",
        "schedule",
        "workflow_dispatch",
    ]
    calls.clear()
    cfg = _config(
        workflows={
            "review": WorkflowConfig(
                workflow_extra={"on": {"pull_request_target": None, "pull_request": {}}}
            )
        }
    )
    assert check_actions_event_policy("owner/repo", cfg).passed is True
    assert not calls


def test_actions_policy_private_or_no_target_needs_no_policy_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _actions_policy_api(monkeypatch, [], private=True)
    assert check_actions_event_policy("owner/repo", _config()).passed is True
    assert len(calls) == 1
    calls.clear()
    cfg = _config(workflows={"review": WorkflowConfig(enabled=False)})
    assert check_actions_event_policy("owner/repo", cfg).passed is True
    assert not calls


@pytest.mark.parametrize(
    "response",
    [
        None,
        _make_completed(returncode=1, stderr="HTTP 403"),
        _make_completed("not json"),
        _make_completed('[{"total_count": 1, "policies": []}]'),
    ],
)
def test_actions_policy_unread_listing_is_unknown(
    monkeypatch: pytest.MonkeyPatch, response
) -> None:
    def api(*args, **kwargs):
        if ".private" in args:
            return _make_completed("false")
        return response

    monkeypatch.setattr("tend.checks._gh", api)
    result = check_actions_event_policy("owner/repo", _config())
    assert result.passed is None
    if response is None or response.returncode or response.stdout == "not json":
        assert "Administration" in result.message
    assert fix_actions_event_policy("owner/repo", _config()).passed is None


def test_actions_policy_missing_detail_unknown_and_fix_does_not_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def api(*args, **kwargs):
        calls.append(args)
        assert "--method" not in args
        if ".private" in args:
            return _make_completed("false")
        if "--paginate" in args:
            return _make_completed(
                json.dumps(
                    [
                        {
                            "total_count": 1,
                            "policies": [
                                _actions_policy_summary(
                                    _actions_policy(), inherited=True
                                )
                            ],
                        }
                    ]
                )
            )
        return _make_completed(returncode=1, stderr="HTTP 403")

    monkeypatch.setattr("tend.checks._gh", api)
    result = fix_actions_event_policy("owner/repo", _config())
    assert result.passed is None
    assert "Administration" in result.message
    assert any("orgs/owner/actions/policies/1" in args for args in calls)


def test_cli_check_fix_dispatches_actions_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    failure = [CheckResult("actions-event-policy", False, "missing policy")]
    passed = [CheckResult("actions-event-policy", True, "policy verified")]
    with (
        patch("tend.cli.run_all_checks", side_effect=[failure, passed]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.fix_actions_event_policy", return_value=passed[0]) as fix,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
    assert result.exit_code == 0, result.output
    assert "Configuring Actions event policies" in result.output
    fix.assert_called_once()
    assert fix.call_args.args[0] == "owner/repo"


@pytest.mark.parametrize(
    "malformed",
    [
        {"enforcement": []},
        {"enforcement": {}},
        {"_links": None},
        {"_links": []},
        {"_links": {"self": "not an object"}},
        {"conditions": {"workflow_path": None}},
        *[
            {"conditions": {"workflow_path": {"include": bad, "exclude": []}}}
            for bad in (None, 0, "", {})
        ],
        {
            "conditions": {
                "workflow_path": {
                    "include": [".github/workflows/{tend-review,other}.yaml"],
                    "exclude": [],
                }
            }
        },
        {
            "conditions": {
                "workflow_path": {
                    "include": [".github/workflows/(tend-review).yaml"],
                    "exclude": [],
                }
            }
        },
        {"rules": [{"type": "restrict_action_events", "parameters": None}]},
        {"rules": [{"type": "restrict_action_events", "parameters": []}]},
        {
            "rules": [
                {
                    "type": "restrict_action_events",
                    "parameters": {"allowed_events": "pull_request_target"},
                }
            ]
        },
        {"rules": "not an array"},
    ],
)
def test_actions_policy_malformed_external_data_is_unknown(
    monkeypatch: pytest.MonkeyPatch, malformed: dict
) -> None:
    policy = _actions_policy()
    policy.update(malformed)

    def api(*args, **kwargs):
        assert "--method" not in args
        if ".private" in args:
            return _make_completed("false")
        if "--paginate" in args:
            summary = _actions_policy_summary(policy)
            if "_links" in malformed:
                summary.update(malformed)
            return _make_completed(
                json.dumps([{"total_count": 1, "policies": [summary]}])
            )
        return _make_completed(json.dumps(policy))

    monkeypatch.setattr("tend.checks._gh", api)
    assert fix_actions_event_policy("owner/repo", _config()).passed is None


def test_actions_policy_fix_preserves_actor_restrictions_and_owned_name_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _actions_policy(
        rules=[
            {"type": "restrict_actions_actors", "parameters": {"allowed_actors": []}}
        ]
    )
    calls = _actions_policy_api(monkeypatch, [policy])
    result = fix_actions_event_policy("owner/repo", _config())
    assert result.passed is False
    assert "No active Actions event policy" in result.message
    assert all(input is None for _, input in calls)
    policy = _actions_policy(enforcement="disabled")
    policy["name"] = "Tend events: .github/workflows/tend-review.yaml"
    calls = _actions_policy_api(monkeypatch, [policy])
    assert fix_actions_event_policy("owner/repo", _config()).passed is False
    assert all(input is None for _, input in calls)


def test_cli_yolo_policy_unknown_is_visible_without_gating_merge_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path, "bot_name: test-bot\nmerge: yolo\n")
    monkeypatch.chdir(tmp_path)
    skipped = CheckResult("actions-event-policy", None, "Run as a repository admin")
    with patch("tend.cli.run_all_checks", return_value=[skipped]):
        result = CliRunner().invoke(main, ["check", "--repo", "owner/repo"])
    assert result.exit_code == 0, result.output
    assert "SKIP" in result.output
    assert "repository admin" in result.output
    before = [skipped, CheckResult("branch-protection:main", False, "not protected")]
    after = [skipped, CheckResult("branch-protection:main", True, "protected")]
    with (
        patch("tend.cli.run_all_checks", side_effect=[before, after, after]),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.fix_branch_protection", return_value=after[1]) as fix,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
    assert result.exit_code == 0, result.output
    assert fix.call_args.args[3] == "yolo"
