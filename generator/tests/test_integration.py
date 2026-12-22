"""Integration tests exercising the full init/check CLI flow end-to-end.

Unit tests (test_generate.py, test_checks.py, test_config_edge_cases.py) cover
individual functions. These tests run the CLI against a temp directory with a
.config/tend.yaml and verify the generated workflow files on disk.
"""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import ExitStack
from itertools import takewhile
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

import click.testing
import pytest
from click.testing import CliRunner
from tend.checks import CheckResult, OwnerLookupError
from tend.cli import main
from tend.runtime.shared import verify_generation
from tend.workflows import (
    ACTIONLINT_QUEUE_IGNORE,
    ACTIONLINT_TEND_GLOB,
    CONTROL_PLANE_PATHS,
    codeowners_config,
)

from tests import ACTION_VERSION, BASH, tool_path
from tests import _yaml as yaml


def _write_config(tmp_path: Path, content: str) -> None:
    cfg = tmp_path / ".config" / "tend.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(content)


def _run_init(extra_args: list[str] | None = None) -> click.testing.Result:
    """Run `tend init` via CliRunner. Caller must chdir to the target directory."""
    args = ["init", *(extra_args or [])]
    return CliRunner().invoke(main, args)


def _workflow_dir(tmp_path: Path) -> Path:
    return tmp_path / ".github" / "workflows"


# ---------------------------------------------------------------------------
# Full end-to-end: minimal config → init → verify files on disk
# ---------------------------------------------------------------------------


def test_init_creates_correct_files_with_valid_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Minimal config produces 8 workflow files, each valid YAML with expected
    top-level keys (name, on, jobs) and the tend action reference."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    result = _run_init()
    assert result.exit_code == 0

    wf_dir = _workflow_dir(tmp_path)
    files = sorted(p.name for p in wf_dir.glob("tend-*.yaml"))
    assert files == [
        "tend-mention-relay.yaml",
        "tend-mention.yaml",
        "tend-nightly.yaml",
        "tend-notifications.yaml",
        "tend-review-runs.yaml",
        "tend-review.yaml",
        "tend-triage.yaml",
        "tend-weekly.yaml",
    ]

    for path in wf_dir.glob("tend-*.yaml"):
        data = yaml.safe_load(path.read_text())
        assert "name" in data, f"{path.name} missing 'name'"
        assert "on" in data, f"{path.name} missing 'on'"
        assert "jobs" in data, f"{path.name} missing 'jobs'"
        if path.name == "tend-mention-relay.yaml":
            continue  # re-posts review events; runs no agent
        assert f"max-sixty/tend/claude@{ACTION_VERSION}" in path.read_text(), (
            f"{path.name} missing action reference"
        )


def test_init_workflows_have_correct_triggers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each workflow type uses the correct GitHub event trigger."""
    _write_config(
        tmp_path,
        dedent("""\
        bot_name: test-bot
        workflows:
          ci-failures:
            watched_workflows: ["ci"]
    """),
    )
    monkeypatch.chdir(tmp_path)
    _run_init()

    wf_dir = _workflow_dir(tmp_path)
    expected_triggers = {
        "tend-review.yaml": "pull_request_target",
        "tend-mention-relay.yaml": "pull_request_review",
        "tend-triage.yaml": "issues",
        "tend-ci-failures.yaml": "workflow_run",
        "tend-nightly.yaml": "schedule",
        "tend-weekly.yaml": "schedule",
        "tend-notifications.yaml": "schedule",
        "tend-review-runs.yaml": "schedule",
    }

    for filename, trigger in expected_triggers.items():
        data = yaml.safe_load((wf_dir / filename).read_text())
        assert trigger in data["on"], f"{filename} missing trigger '{trigger}'"


def test_init_workflows_have_required_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All workflows must request contents:write and pull-requests:write for
    the tend action to function — and must not request id-token:write, which
    nothing in the action chain uses and which would let the most exposed job
    in the repo mint the repository's OIDC identity."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    _run_init()

    wf_dir = _workflow_dir(tmp_path)
    checked = 0
    for path in wf_dir.glob("tend-*.yaml"):
        data = yaml.safe_load(path.read_text())
        for job_name, job in data["jobs"].items():
            # The invariant binds the jobs that run the agent; mention's
            # verify job has no permissions block, and mention-relay's job
            # requests only the contents: write its dispatch POST needs — no
            # secrets, no agent.
            if not any(
                s.get("uses", "").split("@", 1)[0]
                in {"max-sixty/tend/claude", "max-sixty/tend/codex"}
                for s in job.get("steps", [])
            ):
                continue
            checked += 1
            perms = job["permissions"]
            assert perms.get("contents") == "write", (
                f"{path.name}:{job_name} missing contents:write"
            )
            assert perms.get("pull-requests") == "write", (
                f"{path.name}:{job_name} missing pull-requests:write"
            )
            assert "id-token" not in perms, (
                f"{path.name}:{job_name} grants id-token, which tend does not use"
            )
    assert checked == 7, "every workflow must contribute one agent job"


# ---------------------------------------------------------------------------
# Config options flow through to generated files on disk
# ---------------------------------------------------------------------------


def test_init_ci_failures_with_watched_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ci-failures workflow is generated when watched_workflows is configured,
    and the watched workflow names appear in the trigger."""
    _write_config(
        tmp_path,
        dedent("""\
        bot_name: test-bot
        workflows:
          ci-failures:
            watched_workflows: ["build", "test"]
    """),
    )
    monkeypatch.chdir(tmp_path)
    _run_init()

    report_path = _workflow_dir(tmp_path) / "tend-ci-failures.yaml"
    assert report_path.exists()
    data = yaml.safe_load(report_path.read_text())
    workflows_trigger = data["on"]["workflow_run"]["workflows"]
    assert "build" in workflows_trigger
    assert "test" in workflows_trigger


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


def test_init_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Running init twice produces identical files."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    _run_init()
    first_run = {
        p.name: p.read_text() for p in _workflow_dir(tmp_path).glob("tend-*.yaml")
    }

    _run_init()
    second_run = {
        p.name: p.read_text() for p in _workflow_dir(tmp_path).glob("tend-*.yaml")
    }

    assert first_run == second_run


@pytest.mark.parametrize("codeowners_path", [None, "CODEOWNERS", "docs/CODEOWNERS"])
def test_init_writes_only_paths_the_regeneration_checks_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, codeowners_path: str | None
) -> None:
    """Nightly regeneration and install-test cover every file init may write.

    CODEOWNERS can live at the root or under docs in a consumer repo, so
    neither output can be omitted from those jobs' staging paths.
    """
    config = "bot_name: test-bot"
    if codeowners_path is not None:
        config += "\nmerge: yolo"
        codeowners = tmp_path / codeowners_path
        codeowners.parent.mkdir(parents=True, exist_ok=True)
        codeowners.write_text("*.py @python-team\n")
    _write_config(tmp_path, config)
    monkeypatch.chdir(tmp_path)

    assert _run_init().exit_code == 0

    written = {
        path.relative_to(tmp_path).as_posix()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }
    assert ".github/actionlint.yaml" in written, "review no longer writes the ignore"

    uncovered = sorted(
        path
        for path in written
        if not any(
            path == spec or path.startswith(f"{spec}/")
            for spec in verify_generation.GENERATED_PATHS
        )
    )
    assert not uncovered, (
        f"`tend init` writes paths neither the nightly regeneration nor the "
        f"install-test drift check stages: {uncovered}. Add them to "
        "`GENERATED_DIRS` or `CODEOWNERS_PATHS` in `verify_generation` so the "
        "regeneration PR carries them and the drift check sees them."
    )


# ---------------------------------------------------------------------------
# actionlint config
# ---------------------------------------------------------------------------


def _actionlint_path(tmp_path: Path) -> Path:
    return tmp_path / ".github" / "actionlint.yaml"


def test_init_writes_actionlint_queue_ignore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`concurrency.queue` is valid GitHub syntax actionlint's schema rejects,
    so init ships the ignore that keeps a consumer's lint green — scoped to the
    generated files so a real schema error elsewhere still fails."""
    _write_config(tmp_path, "bot_name: test-bot\n")
    monkeypatch.chdir(tmp_path)

    assert _run_init().exit_code == 0

    data = yaml.safe_load(_actionlint_path(tmp_path).read_text())
    assert data["paths"]["**/.github/workflows/tend-*.yaml"]["ignore"] == [
        ACTIONLINT_QUEUE_IGNORE
    ]


def test_init_skips_actionlint_config_without_queued_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        dedent("""\
            bot_name: test-bot
            workflows:
              review:
                enabled: false
            """),
    )
    existing = _actionlint_path(tmp_path)
    existing.parent.mkdir(parents=True, exist_ok=True)
    original = "self-hosted-runner:\n  labels: [my-runner]\n"
    existing.write_text(original)
    monkeypatch.chdir(tmp_path)

    assert _run_init().exit_code == 0

    assert existing.read_text() == original
    assert (_workflow_dir(tmp_path) / "tend-mention.yaml").exists()


def test_init_merges_actionlint_ignore_into_existing_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A consumer's own actionlint config survives — the ignore is merged in,
    not written over the top of it."""
    _write_config(tmp_path, "bot_name: test-bot")
    existing = _actionlint_path(tmp_path)
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_text(
        dedent("""\
            self-hosted-runner:
              labels:
                - my-runner
            paths:
              .github/workflows/release.yaml:
                ignore:
                  - 'some consumer pattern'
            """)
    )
    monkeypatch.chdir(tmp_path)

    assert _run_init().exit_code == 0

    data = yaml.safe_load(existing.read_text())
    assert data["self-hosted-runner"]["labels"] == ["my-runner"]
    assert data["paths"][".github/workflows/release.yaml"]["ignore"] == [
        "some consumer pattern"
    ]
    assert data["paths"][ACTIONLINT_TEND_GLOB]["ignore"] == [ACTIONLINT_QUEUE_IGNORE]


def test_init_preserves_comments_only_actionlint_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path, "bot_name: test-bot")
    existing = _actionlint_path(tmp_path)
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_text("# consumer note\n")
    monkeypatch.chdir(tmp_path)

    assert _run_init().exit_code == 0

    updated = existing.read_text()
    assert updated.startswith("# consumer note\n")
    assert yaml.safe_load(updated)["paths"][ACTIONLINT_TEND_GLOB]["ignore"] == [
        ACTIONLINT_QUEUE_IGNORE
    ]


def test_init_leaves_actionlint_config_alone_once_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The nightly regen must not churn a file it already updated."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    _run_init()
    first = _actionlint_path(tmp_path).read_text()
    _run_init()

    assert _actionlint_path(tmp_path).read_text() == first


def test_init_updates_existing_actionlint_yml_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """actionlint reads `.yaml` in preference to `.yml`, so writing a new
    `.yaml` beside a consumer's `.yml` would silently disable their config.
    Update the file they have."""
    _write_config(tmp_path, "bot_name: test-bot")
    yml = tmp_path / ".github" / "actionlint.yml"
    yml.parent.mkdir(parents=True, exist_ok=True)
    yml.write_text("self-hosted-runner:\n  labels:\n    - my-runner\n")
    monkeypatch.chdir(tmp_path)

    assert _run_init().exit_code == 0

    assert not _actionlint_path(tmp_path).exists()
    data = yaml.safe_load(yml.read_text())
    assert data["self-hosted-runner"]["labels"] == ["my-runner"]
    assert data["paths"][ACTIONLINT_TEND_GLOB]["ignore"] == [ACTIONLINT_QUEUE_IGNORE]


def test_init_dry_run_writes_no_actionlint_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--dry-run writes nothing."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    result = _run_init(["--dry-run"])

    assert result.exit_code == 0
    assert not _actionlint_path(tmp_path).exists()


def test_init_leaves_unmergeable_actionlint_config_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A config shape the generator can't merge into is the consumer's to fix:
    warn and leave it byte-for-byte, rather than rewrite their linter config
    into something they didn't ask for."""
    _write_config(tmp_path, "bot_name: test-bot")
    existing = _actionlint_path(tmp_path)
    existing.parent.mkdir(parents=True, exist_ok=True)
    original = "paths:\n  - .github/workflows/release.yaml\n"
    existing.write_text(original)
    monkeypatch.chdir(tmp_path)

    result = _run_init()

    assert result.exit_code == 0
    assert existing.read_text() == original
    assert "leaving it unchanged" in result.output
    assert ACTIONLINT_QUEUE_IGNORE in result.output  # the by-hand snippet

    # The snippet is meant to be pasted, so it has to parse: the glob opens
    # with `**`, which YAML reads as an alias unless the key is quoted.
    lines = result.output[result.output.index("  paths:") :].splitlines()
    snippet = "\n".join(takewhile(lambda ln: ln.startswith("  "), lines))
    assert yaml.safe_load(dedent(snippet))["paths"][ACTIONLINT_TEND_GLOB] == {
        "ignore": [ACTIONLINT_QUEUE_IGNORE]
    }


def test_init_leaves_unparsable_actionlint_config_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that doesn't parse — conflict markers mid-rebase, a tab indent —
    is the likeliest form of "a config the generator doesn't understand", so it
    warns like the shape mismatches rather than raising a traceback out of
    `init` with the workflow files already half-written."""
    _write_config(tmp_path, "bot_name: test-bot")
    existing = _actionlint_path(tmp_path)
    existing.parent.mkdir(parents=True, exist_ok=True)
    original = "paths:\n  - a\n  b: c\n"
    existing.write_text(original)
    monkeypatch.chdir(tmp_path)

    result = _run_init()

    assert result.exit_code == 0
    assert existing.read_text() == original
    assert "leaving it unchanged" in result.output
    # The whole run finishes: the workflow files land and the summary prints.
    assert (_workflow_dir(tmp_path) / "tend-review.yaml").exists()


# ---------------------------------------------------------------------------
# Custom config path
# ---------------------------------------------------------------------------


def test_init_custom_config_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The -c flag uses a config at a non-default path."""
    custom = tmp_path / "custom" / "my-tend.yaml"
    custom.parent.mkdir(parents=True)
    custom.write_text("bot_name: custom-bot")
    monkeypatch.chdir(tmp_path)

    runner = CliRunner()
    result = runner.invoke(main, ["init", "-c", str(custom)])
    assert result.exit_code == 0

    mention = (_workflow_dir(tmp_path) / "tend-mention.yaml").read_text()
    assert "@custom-bot" in mention


# ---------------------------------------------------------------------------
# Generated header
# ---------------------------------------------------------------------------


def test_init_files_have_generation_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every generated file starts with the 'Generated by tend' header."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    _run_init()

    for path in _workflow_dir(tmp_path).glob("tend-*.yaml"):
        content = path.read_text()
        assert content.startswith("# Generated by tend"), (
            f"{path.name} missing generation header"
        )
        assert "Do not edit this file directly" in content


# ---------------------------------------------------------------------------
# tend check — CLI integration with mocked API
# ---------------------------------------------------------------------------


def test_init_warns_when_canonical_owner_undetected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a detectable canonical owner, `init` emits a warning so the
    user can fix their gh setup before shipping un-guarded workflows."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tend.cli.detect_canonical_owner", lambda: None)

    result = CliRunner().invoke(main, ["init"])
    assert result.exit_code == 0
    assert "could not detect the canonical repo owner" in result.output


def test_init_reads_default_branch_from_api_without_origin_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`actions/checkout` creates no `origin/HEAD`, so a nightly regen on a
    repo whose default branch isn't `main` must take it from the API rather
    than fall back to `main`."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "-b", "launcher"], check=True)
    monkeypatch.setattr("tend.cli.detect_repo", lambda: "owner/repo")
    monkeypatch.setattr("tend.cli.detect_default_branch", lambda repo: "launcher")
    monkeypatch.setattr("tend.cli.detect_canonical_owner", lambda: "owner")

    result = CliRunner().invoke(main, ["init"])
    assert result.exit_code == 0, result.output
    triage = (_workflow_dir(tmp_path) / "tend-triage.yaml").read_text()
    assert "ref: launcher" in triage
    assert "ref: main" not in triage


def test_init_refuses_when_the_default_branch_read_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repo `gh` resolved but whose default branch the API would not return
    stops `init` rather than stamping `main` into every workflow."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tend.cli.detect_repo", lambda: "owner/repo")
    monkeypatch.setattr("tend.cli.detect_default_branch", lambda repo: None)

    result = CliRunner().invoke(main, ["init"])
    assert result.exit_code != 0
    assert "Could not read the default branch of owner/repo" in result.output
    assert not _workflow_dir(tmp_path).exists()


def test_init_refuses_when_the_owner_read_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repo `gh` resolved but whose owner the API would not return (rate
    limit, auth, network) stops `init` before it writes anything, so a
    transient failure cannot strip the fork guard from committed workflows."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    def fail() -> str:
        raise OwnerLookupError("Could not read repos/PRQL/prql: HTTP 403")

    monkeypatch.setattr("tend.cli.detect_canonical_owner", fail)

    result = CliRunner().invoke(main, ["init"])
    assert result.exit_code != 0
    assert "Could not read repos/PRQL/prql" in result.output
    assert not _workflow_dir(tmp_path).exists()


def test_init_upgrades_but_refuses_to_downgrade_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`init` regenerates workflows an older tend generated, and leaves alone
    those a newer one generated, naming the command that runs the latest tend."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    committed = _workflow_dir(tmp_path) / "tend-review.yaml"
    committed.parent.mkdir(parents=True)

    older = "# Generated by tend 0.0.1. Regenerate with: uvx tend@latest init\n"
    committed.write_text(older)
    result = _run_init()
    assert result.exit_code == 0, result.output
    assert committed.read_text() != older

    for path in committed.parent.iterdir():
        path.unlink()
    newer = "# Generated by tend 9999.0.0. Regenerate with: uvx tend@latest init\n"
    committed.write_text(newer)
    result = _run_init()
    assert result.exit_code == 1
    assert "would downgrade .github/workflows, which tend 9999.0.0 generated" in (
        result.output
    )
    assert "`uvx --exclude-newer-package tend=false tend@latest init`" in (
        result.output
    )
    assert [p.name for p in committed.parent.iterdir()] == ["tend-review.yaml"]
    assert committed.read_text() == newer


def test_init_wires_detected_owner_into_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end: cli.init must inject `detect_canonical_owner`'s result
    into the rendered workflows. The per-file rendered shape (every guarded
    workflow, with/without a setup step) is already snapshotted by
    `test_fork_guard_rendered_shape_regtest`; here we only verify the wiring."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tend.cli.detect_canonical_owner", lambda: "PRQL")

    result = CliRunner().invoke(main, ["init"])
    assert result.exit_code == 0
    content = (_workflow_dir(tmp_path) / "tend-nightly.yaml").read_text()
    assert "github.repository_owner == 'PRQL'" in content


@pytest.mark.parametrize("codeowners_path", ["CODEOWNERS", "docs/CODEOWNERS"])
def test_yolo_init_leaves_the_effective_codeowners_file_for_check_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, codeowners_path: str
) -> None:
    _write_config(
        tmp_path,
        dedent("""\
            bot_name: test-bot
            merge: yolo
            """),
    )
    codeowners = tmp_path / codeowners_path
    codeowners.parent.mkdir(parents=True, exist_ok=True)
    codeowners.write_text("*.py @python-team\n")
    monkeypatch.chdir(tmp_path)

    result = _run_init()

    assert result.exit_code == 0
    assert not (tmp_path / ".github" / "CODEOWNERS").exists()
    assert codeowners.read_text() == "*.py @python-team\n"
    workflow = (_workflow_dir(tmp_path) / "tend-nightly.yaml").read_text()
    assert "merge: yolo" in workflow


def test_yolo_init_output_passes_exact_workflow_check_with_same_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check must reconstruct init's owner, default branch, and custom
    config path before comparing generated workflow bytes."""
    config_path = tmp_path / "config" / "custom-tend.yaml"
    config_path.parent.mkdir()
    config_path.write_text(
        dedent("""\
            bot_name: test-bot
            merge: yolo
            """),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tend.cli._detect_default_branch", lambda: "trunk")
    monkeypatch.setattr("tend.cli.detect_canonical_owner", lambda: "canonical-org")

    initialized = CliRunner().invoke(main, ["init", "-c", str(config_path)])
    assert initialized.exit_code == 0, initialized.output
    files = {
        path.name: path.read_text(encoding="utf-8")
        for path in _workflow_dir(tmp_path).glob("*.yaml")
    }

    passing_checks = {
        "check_branch_protection": "branch-protection:trunk",
        "check_control_plane_codeowners": "control-plane-codeowners",
        "check_control_plane_ruleset": "control-plane-ruleset",
        "check_actions_event_policy": "actions-event-policy",
        "check_bot_permission": "bot-permission",
        "check_tag_protection": "tag-protection",
        "check_immutable_releases": "immutable-releases",
        "check_environment": "environment",
        "check_environment_deployments": "environment-deployments",
        "check_credential_environments": "credential-environments",
        "check_secrets": "secrets",
        "check_claude_auth": "claude-auth",
        "check_repo_secret_allowlist": "repo-secret-allowlist",
    }
    patchers = [
        patch(
            f"tend.checks.{function}",
            return_value=CheckResult(name, True, "ready"),
        )
        for function, name in passing_checks.items()
    ]
    with ExitStack() as stack:
        stack.enter_context(patch("shutil.which", return_value="/usr/bin/gh"))
        stack.enter_context(
            patch("tend.checks.detect_default_branch", return_value="trunk")
        )
        stack.enter_context(
            patch(
                "tend.checks.detect_canonical_owner",
                return_value="canonical-org",
            )
        )
        stack.enter_context(
            patch("tend.checks._fetch_workflow_files", return_value=files)
        )
        for patcher in patchers:
            stack.enter_context(patcher)
        checked = CliRunner().invoke(
            main,
            ["check", "-c", str(config_path), "--repo", "fork/repo"],
        )

    assert checked.exit_code == 0, checked.output
    assert "PASS  yolo-workflows" in checked.output


@pytest.mark.parametrize("target_exists", [False, True])
def test_yolo_check_fix_rejects_codeowners_symlink_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target_exists: bool
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "owners.txt"
    original = "*.py @octocat\n"
    if target_exists:
        target.write_text(original)
    (tmp_path / "CODEOWNERS").symlink_to(target)

    from tend.cli import _update_codeowners

    with pytest.raises(click.ClickException, match="symbolic link"):
        _update_codeowners("@octocat", dry_run=False)

    assert not _workflow_dir(tmp_path).exists()
    assert target.exists() == target_exists
    if target_exists:
        assert target.read_text() == original


@pytest.mark.parametrize(
    ("fix", "repair"), [(False, False), (True, True), (True, False)]
)
def test_yolo_check_requires_verified_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fix: bool, repair: bool
) -> None:
    """An unreadable protection cannot report success, including after repair."""
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)
    unverified = [CheckResult("immutable-releases", None, "No published release")]
    reads = (
        [[CheckResult("tag-protection", False, "missing")], unverified]
        if repair
        else [unverified]
    )
    with (
        patch("tend.cli.run_all_checks", side_effect=reads),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch(
            "tend.cli.fix_tag_protection",
            return_value=CheckResult("tag-protection", True, "fixed"),
        ),
    ):
        result = CliRunner().invoke(
            main, ["check", "--repo", "owner/repo", *(["--fix"] if fix else [])]
        )
    assert result.exit_code == 1, result.output
    assert "SKIP  immutable-releases" in result.output
    assert "Yolo security checks are incomplete" in result.output


def test_yolo_init_dry_run_does_not_write_codeowners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        tmp_path,
        "bot_name: test-bot\nmerge: yolo\n",
    )
    monkeypatch.chdir(tmp_path)

    result = _run_init(["--dry-run"])

    assert result.exit_code == 0
    assert "would update .github/CODEOWNERS" not in result.output
    assert not (tmp_path / ".github" / "CODEOWNERS").exists()


def test_yolo_check_fix_uses_authenticated_user_and_preserves_local_owners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(tmp_path, "bot_name: test-bot\nmerge: yolo\n")
    monkeypatch.chdir(tmp_path)
    failed = [CheckResult("control-plane-codeowners", False, "missing")]
    with (
        patch("tend.cli.run_all_checks", return_value=failed),
        patch("tend.cli.detect_repo", return_value="owner/repo"),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.detect_authenticated_user", return_value="alice") as identity,
        patch("tend.cli.update_ruleset_bypass", return_value="pull_requests_only"),
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
        assert result.exit_code == 1, result.output
        path = tmp_path / ".github" / "CODEOWNERS"
        assert path.read_text() == codeowners_config(None, "@alice")

        owners = codeowners_config(None, "@alice @bob")
        assert owners is not None
        path.write_text(owners)
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
        assert result.exit_code == 1, result.output
        assert path.read_text() == owners
        assert all(
            f"{protected} @alice @bob" in owners for protected in CONTROL_PLANE_PATHS
        )

        unrelated = "*.py @python\n\n"
        path.write_text(unrelated + owners)
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
        assert result.exit_code == 1, result.output
        assert path.read_text() == unrelated + owners
        assert "Review the existing control-plane CODEOWNERS block" in result.output

        path.write_text("*.py @python\n")
        identity.return_value = "test-bot"
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])
        assert result.exit_code == 1, result.output
        assert "other than the Tend bot" in result.output
        assert path.read_text() == "*.py @python\n"


@pytest.mark.parametrize(
    "local_repo,login", [(None, "alice"), ("owner/repo", "test-bot")]
)
def test_yolo_check_fix_keeps_remote_repairs_when_local_owner_cannot_be_written(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    local_repo: str | None,
    login: str,
) -> None:
    _write_config(tmp_path, "bot_name: test-bot\nmerge: yolo\n")
    monkeypatch.chdir(tmp_path)
    failures = [
        CheckResult("control-plane-codeowners", False, "missing"),
        CheckResult("branch-protection:main", False, "missing"),
    ]
    with (
        patch("tend.cli.run_all_checks", return_value=failures),
        patch("tend.cli.detect_repo", return_value=local_repo),
        patch("tend.cli.detect_default_branch", return_value="main"),
        patch("tend.cli.detect_authenticated_user", return_value=login),
        patch("tend.cli.update_ruleset_bypass", return_value="pull_requests_only"),
        patch(
            "tend.cli.fix_branch_protection",
            return_value=CheckResult("branch-protection:main", False, "still missing"),
        ) as fix_rules,
    ):
        result = CliRunner().invoke(main, ["check", "--fix", "--repo", "owner/repo"])

    assert result.exit_code == 1, result.output
    fix_rules.assert_called_once()
    assert not (tmp_path / ".github" / "CODEOWNERS").exists()


def test_check_passes_repo_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The --repo flag is forwarded to run_all_checks."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    results = [CheckResult("branch-protection:main", True, "protected")]
    with patch("tend.cli.run_all_checks", return_value=results) as mock_check:
        CliRunner().invoke(main, ["check", "--repo", "owner/repo"])
    mock_check.assert_called_once()
    _, repo_arg = mock_check.call_args.args
    assert repo_arg == "owner/repo"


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


def _fake_gh_all_pass(*args: str, **kwargs: str) -> subprocess.CompletedProcess[str]:
    """Simulate a gh CLI where all checks pass for owner/repo."""
    if "graphql" in args:
        # The workflow tree the credential sweep reads: no workflows, so no
        # OIDC job and no trigger the bot steers.
        return _make_completed(
            json.dumps({"data": {"repository": {"object": {"entries": []}}}})
        )
    url = _url(args)
    # Only the ref-gated environment exists, holding the operational secrets.
    if url.endswith("/environments"):
        return _make_completed('{"name": "tend"}\n')
    if url.endswith("/secrets") and "/environments/" in url:
        names = (
            ["TEND_BOT_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"]
            if url.endswith("tend/secrets")
            else []
        )
        return _make_completed("".join(f"{n}\n" for n in names))
    if url == "repos/owner/repo" and ".default_branch" in args:
        return _make_completed("main\n")
    if "rules/branches" in url:
        # `--paginate --slurp`: an array of pages, here one.
        return _make_completed(
            json.dumps(
                [
                    [
                        {
                            "type": rule_type,
                            "ruleset_id": 1,
                            "ruleset_source_type": "Repository",
                            "ruleset_source": "owner/repo",
                        }
                        for rule_type in ("creation", "update", "deletion")
                    ]
                ]
            )
        )
    if "/rulesets/" in url:
        # Admin-only bypass — the shape `tend check --fix` creates.
        return _make_completed(
            json.dumps(
                {
                    "bypass_actors": [
                        {
                            "actor_id": 5,
                            "actor_type": "RepositoryRole",
                            "bypass_mode": "exempt",
                        }
                    ]
                }
            )
        )
    if "branches" in url:
        return _make_completed("true\n")
    if "collaborators" in url:
        return _make_completed(
            json.dumps(
                {
                    "permission": "write",
                    "role_name": "write",
                    "user": {
                        "permissions": {"admin": False, "maintain": False, "push": True}
                    },
                }
            )
        )
    if url.endswith("deployment-branch-policies"):
        return _make_completed('{"type": "branch", "name": "main"}\n')
    if url.endswith("environments/tend"):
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
    # Repo and org level answer bare — the environment-secrets branch above is
    # deliberately the only place the operational names appear, so a check
    # reading the wrong level cannot pass by accident.
    if "secrets" in url:
        return _make_completed("")
    return _make_completed(returncode=1)


def test_check_full_pipeline_with_mocked_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the full check pipeline: CLI → run_all_checks → individual
    check functions → mocked _gh. Verifies wiring between cli.py and checks.py."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=_fake_gh_all_pass),
    ):
        result = CliRunner().invoke(main, ["check", "--repo", "owner/repo"])

    assert result.exit_code == 0, result.output
    assert "FAIL" not in result.output
    # branch-protection + bot-permission + environment + environment-deployments
    # + credential-environments + secrets + claude-auth + allowlist = 8
    assert result.output.count("PASS") == 8


def test_check_full_pipeline_branch_not_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing branch protection check propagates through to CLI exit code 1."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    def fake_gh_unprotected(
        *args: str, **kwargs: str
    ) -> subprocess.CompletedProcess[str]:
        url = _url(args)
        if url == "repos/owner/repo" and ".default_branch" in args:
            return _make_completed("main\n")
        if "rules/branches" in url:
            return _make_completed(json.dumps([]))
        if "branches/main" in url and ".protected" in args:
            return _make_completed("false\n")
        if "collaborators" in url:
            return _make_completed("write\n")
        if "secrets" in url:
            return _make_completed("TEND_BOT_TOKEN\nCLAUDE_CODE_OAUTH_TOKEN\n")
        return _make_completed(returncode=1)

    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("tend.checks._gh", side_effect=fake_gh_unprotected),
    ):
        result = CliRunner().invoke(main, ["check", "--repo", "owner/repo"])

    assert result.exit_code == 1
    assert "FAIL" in result.output
    assert "NOT protected" in result.output


# ---------------------------------------------------------------------------
# Combined flow: init then check
# ---------------------------------------------------------------------------


def test_init_then_check_combined_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate a real user flow: init generates files, then check reports status."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    runner = CliRunner()

    # Step 1: init
    init_result = runner.invoke(main, ["init"])
    assert init_result.exit_code == 0
    assert "Generated 8 workflow files" in init_result.output
    assert "tend check" in init_result.output  # reminder to run check

    # Step 2: check (mocked)
    results = [
        CheckResult("branch-protection:main", True, "protected"),
        CheckResult("bot-permission", True, "write"),
        CheckResult("secrets", True, "present"),
    ]
    with patch("tend.cli.run_all_checks", return_value=results):
        check_result = runner.invoke(main, ["check"])
    assert check_result.exit_code == 0


# ---------------------------------------------------------------------------
# Mention workflow specifics (complex multi-job workflow)
# ---------------------------------------------------------------------------


def test_init_mention_workflow_has_two_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mention workflow has verify and handle jobs with proper dependency."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    _run_init()

    mention = yaml.safe_load(
        (_workflow_dir(tmp_path) / "tend-mention.yaml").read_text()
    )
    assert "verify" in mention["jobs"]
    assert "handle" in mention["jobs"]
    assert mention["jobs"]["handle"]["needs"] == "verify"


# ---------------------------------------------------------------------------
# Notifications pre-check
# ---------------------------------------------------------------------------


def test_init_notifications_has_precheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frequent poll boots only for notifications or possible conflicts."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    _run_init()

    data = yaml.safe_load(
        (_workflow_dir(tmp_path) / "tend-notifications.yaml").read_text()
    )
    assert data["jobs"]["notifications"]["concurrency"] == {
        "group": "tend-notifications",
        "cancel-in-progress": False,
    }
    steps = data["jobs"]["notifications"]["steps"]

    check_index = next(i for i, step in enumerate(steps) if step.get("id") == "check")
    check_step = steps[check_index]
    assert check_step["id"] == "check"
    assert check_step["run"].strip() == "tend runtime notifications-check"
    assert any(
        step.get("uses") == f"max-sixty/tend/setup-runtime@{ACTION_VERSION}"
        for step in steps[:check_index]
    )

    # Everything after the notification check is gated on its output, except
    # the outage report, which runs only on a failure.
    *gated, report = steps[check_index + 1 :]
    assert report["uses"] == f"max-sixty/tend/report-failure@{ACTION_VERSION}"
    for step in gated:
        assert "if" in step, (
            f"step {step.get('uses', step.get('name'))} missing if guard"
        )
        assert "steps.check.outputs.count" in step["if"]
        assert "steps.check.outputs.conflict_count" in step["if"]
        # workflow_dispatch bypasses the pre-check
        assert "workflow_dispatch" in step["if"]

    agent_step = gated[-1]
    assert "steps.check.outputs.cutoff" in agent_step["with"]["prompt"]
    assert "steps.check.outputs.conflict_count" in agent_step["with"]["prompt"]


def test_notifications_precheck_tolerates_transient_non_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-check must not fail the build when `gh api notifications`
    transiently returns a non-JSON (HTML) body — a routine GitHub API blip.
    An untolerated fetch fails the step and aborts the whole job red. The
    correct disposition is to skip this cycle (count=0, exit 0); the next
    scheduled cycle picks up anything missed."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    _run_init()

    data = yaml.safe_load(
        (_workflow_dir(tmp_path) / "tend-notifications.yaml").read_text()
    )
    script = next(
        step["run"]
        for step in data["jobs"]["notifications"]["steps"]
        if step.get("id") == "check"
    )

    # Fake `gh` accepts the idempotent repository-watch write, then mimics a
    # transient notifications blip: the endpoint returns a 200 with an HTML
    # body (exit 0, non-JSON output).
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        'case "$2" in repos/*/subscription) echo true; exit 0;; esac\n'
        'echo "<html><body>error</body></html>"\n'
        "exit 0\n"
    )
    gh.chmod(0o755)
    output_file = tmp_path / "gh_output"
    output_file.write_text("")
    env = {
        "PATH": tool_path(Path(sys.executable).parent, bindir),
        "HOME": str(tmp_path),
        "GITHUB_OUTPUT": str(output_file),
        "GITHUB_REPOSITORY": "owner/repo",
    }
    result = subprocess.run(
        [BASH, "-e", "-c", script], env=env, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, (
        f"pre-check aborted on a transient non-JSON response "
        f"(exit {result.returncode}); stderr:\n{result.stderr}"
    )
    assert "count=0" in output_file.read_text().splitlines()


# ---------------------------------------------------------------------------
# Bot name flows into workflow content
# ---------------------------------------------------------------------------


def test_init_bot_name_in_workflow_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configured identity filters engagement; the action resolves its token identity."""
    _write_config(tmp_path, "bot_name: my-custom-bot")
    monkeypatch.chdir(tmp_path)
    _run_init()

    mention = yaml.safe_load(
        (_workflow_dir(tmp_path) / "tend-mention.yaml").read_text()
    )
    assert "@my-custom-bot" in mention["jobs"]["verify"]["if"]


# ---------------------------------------------------------------------------
# --with-install-test flag + cleanup of stale tend-*.yaml files
# ---------------------------------------------------------------------------


def test_init_with_install_test_generates_extra_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flag adds tend-install-test.yaml on top of the standard set."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    result = _run_init(["--with-install-test"])
    assert result.exit_code == 0

    wf_dir = _workflow_dir(tmp_path)
    files = sorted(p.name for p in wf_dir.glob("tend-*.yaml"))
    assert "tend-install-test.yaml" in files
    assert len(files) == 9  # 7 agent workflows, mention-relay, install-test


def test_init_without_flag_omits_install_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plain `init` produces the standard 8-file set without the install-test workflow."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    _run_init()

    wf_dir = _workflow_dir(tmp_path)
    files = sorted(p.name for p in wf_dir.glob("tend-*.yaml"))
    assert "tend-install-test.yaml" not in files


def test_init_removes_install_test_on_regen_without_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run with flag, then without — the install-test file must disappear.

    This is the lifecycle the install skill depends on: maintainer runs
    `init --with-install-test`, install PR merges, nightly regen runs `init`
    (no flag) and removes the file from the default branch.
    """
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    _run_init(["--with-install-test"])
    install_test = _workflow_dir(tmp_path) / "tend-install-test.yaml"
    assert install_test.exists()

    result = _run_init()
    assert result.exit_code == 0
    assert not install_test.exists()
    assert "removed" in result.output


def test_init_removes_unknown_tend_yaml_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cleanup also removes stale tend-*.yaml files left by older generators
    (renamed workflows, disabled workflows). Non-tend workflows are kept."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    wf_dir = _workflow_dir(tmp_path)
    wf_dir.mkdir(parents=True)
    (wf_dir / "tend-defunct.yaml").write_text("# leftover from an older generator\n")
    (wf_dir / "ci.yaml").write_text("# consumer-owned, must not be touched\n")

    _run_init()

    assert not (wf_dir / "tend-defunct.yaml").exists()
    assert (wf_dir / "ci.yaml").exists()


def test_init_removes_stale_files_when_no_workflows_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disabling every workflow shouldn't skip cleanup. Stale tend-*.yaml
    must still be removed so a maintainer can confidently turn tend off."""
    _write_config(
        tmp_path,
        dedent("""\
            bot_name: test-bot
            workflows:
              review:
                enabled: false
              mention:
                enabled: false
              triage:
                enabled: false
              nightly:
                enabled: false
              weekly:
                enabled: false
              notifications:
                enabled: false
              review-runs:
                enabled: false
        """),
    )
    monkeypatch.chdir(tmp_path)

    wf_dir = _workflow_dir(tmp_path)
    wf_dir.mkdir(parents=True)
    stale = wf_dir / "tend-review.yaml"
    stale.write_text("# leftover from a previous run\n")

    result = _run_init()
    assert result.exit_code == 0
    assert not stale.exists()
    assert "No workflows generated from config." in result.output
    assert "Removed 1 stale" in result.output


def test_init_dry_run_previews_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--dry-run must not delete anything on disk, but should report what
    would be removed so the user can preview the regen accurately."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)

    wf_dir = _workflow_dir(tmp_path)
    wf_dir.mkdir(parents=True)
    stale = wf_dir / "tend-defunct.yaml"
    stale.write_text("# would be removed on a non-dry-run\n")

    result = _run_init(["--dry-run"])

    assert stale.exists()
    assert "would remove" in result.output


def test_install_test_workflow_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The install-test workflow has the expected trigger, fork-PR skip, and
    generator-drift check — and reads no secrets. It runs on `pull_request`,
    whose merge ref the `tend` environment's policy refuses, so the secrets
    are unreachable from here by design; `tend check` (run by the installer
    with admin credentials) is what verifies them."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    _run_init(["--with-install-test"])

    path = _workflow_dir(tmp_path) / "tend-install-test.yaml"
    content = path.read_text()
    data = yaml.safe_load(content)

    assert data["name"] == "tend-install-test"
    assert "pull_request" in data["on"]
    assert data["on"]["pull_request"]["paths"] == [
        ".github/workflows/tend-*.yaml",
        ".github/CODEOWNERS",
        "CODEOWNERS",
        "docs/CODEOWNERS",
        ".config/tend.yaml",
    ]

    job = data["jobs"]["install-test"]
    assert "head.repo.full_name == github.repository" in job["if"]
    assert job["permissions"] == {"contents": "read"}
    assert "secrets." not in content

    # The setup action pins the installed generator, including its drift check.
    assert job["steps"][1]["uses"] == f"max-sixty/tend/setup-runtime@{ACTION_VERSION}"
    step = job["steps"][-1]
    assert step["run"].strip() == "tend runtime verify-generation"
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}


@pytest.mark.parametrize(
    "drift",
    ["added", "removed", "actionlint", "root-codeowners", "docs-codeowners", "none"],
)
def test_install_test_drift_check_sees_every_direction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    drift: str,
) -> None:
    """The drift check must fail on generator output the PR never committed —
    a workflow or the actionlint ignore — and on a workflow the regen no
    longer emits.

    A plain `git diff` misses the uncommitted cases: untracked files are
    invisible to it, which is the add-a-file case the one-shot check exists to
    cover (switching a workflow to the Codex harness emits
    tend-codex-auth-refresh.yaml, and `git commit -a` leaves it behind, as it
    does the `.github/actionlint.yaml` every install newly creates).
    Staging intents to fix that stages removals along with them, so the
    comparison has to be against HEAD or the removal case goes green instead.
    The pathspecs also cover both consumer-owned CODEOWNERS locations that
    yolo `init` can update.

    Runs the same drift check the installed CLI invokes. Editing the workflow
    files stands in for regeneration; git and its index are real."""
    _write_config(tmp_path, "bot_name: test-bot")
    monkeypatch.chdir(tmp_path)
    _run_init(["--with-install-test"])

    git = ("git", "-c", "user.email=tend@example.com", "-c", "user.name=tend")
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run([*git, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-qm", "install tend"], cwd=tmp_path, check=True)

    wf_dir = _workflow_dir(tmp_path)
    expected: str | None = None
    if drift == "added":
        expected = "tend-codex-auth-refresh.yaml"
        (wf_dir / expected).write_text("# emitted by the regen, never committed\n")
    elif drift == "removed":
        expected = "tend-triage.yaml"
        (wf_dir / expected).unlink()
    elif drift == "actionlint":
        # Committed without the ignore `init` newly created, which stays in
        # the worktree as an untracked file — what `git commit -a` leaves.
        expected = "actionlint.yaml"
        subprocess.run(
            [*git, "rm", "-q", "--cached", f".github/{expected}"],
            cwd=tmp_path,
            check=True,
        )
        subprocess.run(
            [*git, "commit", "-qm", "forget the ignore"], cwd=tmp_path, check=True
        )
    elif drift in {"root-codeowners", "docs-codeowners"}:
        expected = "CODEOWNERS" if drift == "root-codeowners" else "docs/CODEOWNERS"
        path = tmp_path / expected
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# regenerated control-plane ownership\n")

    result = verify_generation.check_drift()
    captured = capfd.readouterr()
    output = captured.out + captured.err

    if expected is None:
        assert result == 0, f"drift check failed on a clean tree:\n{output}"
    else:
        assert result != 0, f"drift check passed on the {drift} case"
        assert expected in output


def test_install_test_fetches_non_main_default_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_gh,
) -> None:
    remote = tmp_path / "upstream"
    remote.mkdir()
    git = ("git", "-c", "user.email=tend@example.com", "-c", "user.name=tend")
    subprocess.run([*git, "init", "-q", "-b", "trunk"], cwd=remote, check=True)
    (remote / "README").write_text("upstream\n")
    subprocess.run([*git, "add", "."], cwd=remote, check=True)
    subprocess.run([*git, "commit", "-qm", "initial"], cwd=remote, check=True)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run([*git, "init", "-q", "-b", "topic"], cwd=checkout, check=True)
    subprocess.run(
        [*git, "remote", "add", "origin", str(remote)], cwd=checkout, check=True
    )
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    fake_gh.respond("api", "repos/owner/repo", with_={"default_branch": "trunk"})

    verify_generation.prepare_default_branch()

    assert (
        subprocess.check_output(
            ["git", "symbolic-ref", "refs/remotes/origin/HEAD"],
            text=True,
        ).strip()
        == "refs/remotes/origin/trunk"
    )
    assert (
        subprocess.check_output(
            ["git", "show", "origin/HEAD:README"],
            text=True,
        )
        == "upstream\n"
    )


def test_install_test_regenerates_with_the_installed_python(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []
    monkeypatch.setattr(
        verify_generation, "prepare_default_branch", lambda: calls.append("prepare")
    )

    def run(command, **kwargs):
        assert kwargs == {"check": True}
        calls.append(command)

    monkeypatch.setattr(verify_generation.subprocess, "run", run)

    def drift():
        calls.append("drift")
        return 1

    monkeypatch.setattr(verify_generation, "check_drift", drift)
    assert verify_generation.main() == 1
    assert calls == [
        "prepare",
        [
            verify_generation.sys.executable,
            "-I",
            "-m",
            "tend",
            "init",
            "--with-install-test",
        ],
        "drift",
    ]
