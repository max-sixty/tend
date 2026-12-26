"""CLI for configuring Tend workflows and running action operations."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import click

from tend.checks import (
    CheckResult,
    OwnerLookupError,
    detect_authenticated_user,
    detect_canonical_owner,
    detect_default_branch,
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
from tend.config import CODEX_REFRESH_ENVIRONMENT, Config
from tend.runtime.cli import runtime
from tend.workflows import (
    actionlint_config,
    codeowners_config,
    control_plane_block,
    generate_all,
    refuse_older_generator,
)


def _detect_default_branch() -> str:
    """The repository's default branch, read from the GitHub API.

    `origin/HEAD` is no substitute where `gh` can answer: `actions/checkout`
    never creates it, and a clone made before the default branch was renamed
    keeps the old one. The local ref is read only when `gh` resolves no
    repository, the same condition that drops the fork guard.
    """
    repo = detect_repo()
    if repo is None:
        return _detect_default_branch_local()
    branch = detect_default_branch(repo)
    if branch is None:
        raise click.ClickException(
            f"Could not read the default branch of {repo}; rerun once `gh` "
            "can reach the API."
        )
    return branch


def _detect_default_branch_local() -> str:
    """Detect the default branch from the local git remote."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "origin/HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if result.returncode == 0:
            # Returns "origin/main" or "origin/master" — strip the remote prefix
            ref = result.stdout.strip()
            if "/" in ref:
                return ref.split("/", 1)[1]
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return "main"


def _update_actionlint_config(dry_run: bool) -> None:
    """Ensure `.github/actionlint.yaml` ignores the `concurrency.queue` schema
    false positive, so a consumer's workflow lint stays green on regen.

    actionlint reads `.yaml` in preference to `.yml`, so a new `.yaml` written
    beside a consumer's `.yml` would silently disable their whole config —
    update the file they already have.
    """
    github_dir = Path(".github")
    for name in ("actionlint.yaml", "actionlint.yml"):
        path = github_dir / name
        if path.exists():
            break
    else:
        path = github_dir / "actionlint.yaml"

    existing = path.read_text(encoding="utf-8") if path.exists() else None
    updated = actionlint_config(existing, path.name)
    if updated is None:
        return
    if dry_run:
        click.echo(f"  would update {path} (actionlint `concurrency.queue` ignore)")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(updated, encoding="utf-8")
    click.echo(f"  wrote {path}")


def _codeowners_path() -> Path:
    candidates = (
        Path(".github/CODEOWNERS"),
        Path("CODEOWNERS"),
        Path("docs/CODEOWNERS"),
    )
    return next(
        (
            candidate
            for candidate in candidates
            if candidate.exists() or candidate.is_symlink()
        ),
        candidates[0],
    )


def _update_codeowners(owner: str | None, dry_run: bool) -> None:
    """Put Tend's ownership rules in the effective CODEOWNERS file."""
    path = _codeowners_path()
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    updated = codeowners_config(existing, owner)
    if updated is None:
        return
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise click.ClickException(
            f"{path} must be a regular file in the repository, not a symbolic link"
        )
    if dry_run:
        click.echo(f"  would update {path} (tend control-plane ownership)")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(updated, encoding="utf-8")
    click.echo(f"  wrote {path}")


def _print_check_results(results: list[CheckResult]) -> None:
    """Print check results with pass/fail/skip indicators."""
    for r in results:
        if r.passed is True:
            icon = click.style("PASS", fg="green")
        elif r.accepted is not None:
            icon = click.style("ACCEPTED", fg="cyan")
            click.echo(f"  {icon}  {r.name} — {r.accepted}")
            click.echo(f"      (check reported: {r.message})")
            continue
        elif r.passed is False:
            icon = click.style("FAIL", fg="red")
        else:
            icon = click.style("SKIP", fg="yellow")
        click.echo(f"  {icon}  {r.name} — {r.message}")


def _warn_unused_acceptances(results: list[CheckResult], cfg: Config) -> None:
    """Name `checks.accepted` entries that matched no failing check."""
    by_name = {r.name: r for r in results}
    for name in sorted(cfg.accepted_checks):
        result = by_name.get(name)
        if result is None:
            click.echo(
                f"Warning: checks.accepted names '{name}', which tend check "
                "did not run",
                err=True,
            )
        elif result.passed is True:
            click.echo(
                f"Warning: checks.accepted names '{name}', which now passes; "
                "remove the entry",
                err=True,
            )


def _yolo_activation_blockers(results: list[CheckResult]) -> list[CheckResult]:
    """Non-fixable checks that must hold before granting merge access."""
    fixable = {
        "actions-event-policy",
        "control-plane-ruleset",
        "environment",
        "immutable-releases",
        "tag-protection",
    }
    return [
        result
        for result in results
        if result.passed is not True
        and result.name not in fixable
        and not result.name.startswith("branch-protection:")
    ]


@click.group()
def main() -> None:
    """An autonomous junior maintainer for GitHub repos, powered by Claude or OpenAI Codex. Generates and manages workflows from .config/tend.yaml."""


main.add_command(runtime)


@main.command()
@click.option(
    "--config",
    "-c",
    "config_path",
    type=click.Path(exists=True, path_type=Path),
    default=None,
)
@click.option("--dry-run", is_flag=True, help="Print generated files without writing")
@click.option(
    "--with-install-test",
    is_flag=True,
    help=(
        "Also generate tend-install-test.yaml, a one-shot workflow that runs "
        "on the install PR to verify secrets and generator drift. The install "
        "skill passes this flag during initial setup; the nightly regen runs "
        "without it so the file is removed once the install PR has landed."
    ),
)
def init(config_path: Path | None, dry_run: bool, with_install_test: bool) -> None:
    """Generate workflow files from config. Idempotent — always overwrites."""
    outdir = Path(".github/workflows")
    refuse_older_generator(
        (
            path.read_text(encoding="utf-8", errors="replace")
            for path in outdir.glob("tend-*.yaml")
        ),
        f"would downgrade {outdir}",
        "init",
    )
    cfg = Config.load(config_path)
    cfg.default_branch = _detect_default_branch()
    try:
        cfg.repo_owner = detect_canonical_owner() or ""
    except OwnerLookupError as e:
        raise click.ClickException(
            f"{e}. The fork guard needs the canonical owner; rerun once "
            "`gh` can reach the API."
        ) from e
    if not cfg.repo_owner:
        click.echo(
            "Warning: could not detect the canonical repo owner via `gh` "
            "(install gh and run `gh repo set-default` if multiple remotes "
            "are configured). Generated workflows will not include the fork "
            "guard, so jobs may fail noisily if a contributor runs them from "
            "a fork.",
            err=True,
        )

    workflows = generate_all(cfg, with_install_test=with_install_test)

    if not cfg.merge_policy.requires_control_plane_review:
        _update_codeowners(None, dry_run)

    if workflows and not dry_run:
        outdir.mkdir(parents=True, exist_ok=True)

    for wf in workflows:
        path = outdir / wf.filename
        if dry_run:
            click.echo(f"--- {wf.filename} ---")
            click.echo(wf.content)
            continue

        path.write_text(wf.content, encoding="utf-8")
        click.echo(f"  wrote {path}")

    if any(wf.filename in {"tend-review.yaml", "tend-land.yaml"} for wf in workflows):
        _update_actionlint_config(dry_run)
    # Remove stale tend-*.yaml files the generator didn't produce this run.
    # Catches: install-test cleanup on regen, disabled workflows leaving
    # behind their YAML, and workflows renamed across generator versions.
    # Runs even when the generated set is empty (every workflow disabled)
    # so the cleanup contract still applies. The tend-*.yaml glob is the
    # generator's filename contract per AGENTS.md — consumer-owned workflows
    # live under other names.
    generated = {wf.filename for wf in workflows}
    removed = 0
    for path in sorted(outdir.glob("tend-*.yaml")):
        if path.name in generated:
            continue
        if dry_run:
            click.echo(f"  would remove {path}")
        else:
            path.unlink()
            click.echo(f"  removed {path}")
        removed += 1

    if dry_run:
        return

    if not workflows:
        suffix = f" Removed {removed} stale tend-*.yaml file(s)." if removed else ""
        click.echo(f"No workflows generated from config.{suffix}")
        return

    suffix = f" ({removed} removed)" if removed else ""
    click.echo(f"\nGenerated {len(workflows)} workflow files{suffix}.")
    click.echo("Run `tend check` to verify security prerequisites.")


@main.command()
@click.option(
    "--config",
    "-c",
    "config_path",
    type=click.Path(exists=True, path_type=Path),
    default=None,
)
@click.option(
    "--repo", "-r", help="GitHub repo (owner/name). Auto-detected if omitted."
)
@click.option("--fix", is_flag=True, help="Fix failing checks (creates rulesets, etc.)")
def check(config_path: Path | None, repo: str | None, fix: bool) -> None:
    """Verify event policies, releases, branch protection, bot access, and credentials."""
    cfg = Config.load(config_path)
    results = run_all_checks(cfg, repo)
    click.echo("Security checks:")
    _print_check_results(results)
    _warn_unused_acceptances(results, cfg)

    failures = [r for r in results if r.failed]
    activation_blockers = (
        _yolo_activation_blockers(results) if cfg.merge == "yolo" else []
    )
    unverified_yolo = cfg.merge == "yolo" and any(
        result.passed is None and result.name != "actions-event-policy"
        for result in results
    )
    if not failures and not unverified_yolo:
        return

    if not fix:
        if unverified_yolo:
            raise click.ClickException(
                "Yolo security checks are incomplete; resolve the skipped checks."
            )
        raise SystemExit(1)

    # Resolve repo for fix operations.
    if repo is None:
        repo = detect_repo()
    if repo is None:
        click.echo("Could not detect repo — pass --repo to fix.")
        raise SystemExit(1)

    # Every fix is written in terms of the default branch, and guessing it
    # wrong writes a ref the bot can create: a `main` guessed for a `master`
    # repo is outside the configured merge policy, so the environment would
    # admit a branch the bot can push. The checks just resolved it, so a
    # failure here is a transient one to surface, not to paper over.
    default_branch = detect_default_branch(repo)
    if default_branch is None:
        click.echo(f"Could not detect the default branch for {repo} — not fixing.")
        raise SystemExit(1)

    if cfg.merge == "yolo" and any(
        r.name == "control-plane-codeowners" and r.passed is False for r in results
    ):
        local_repo = detect_repo()
        if local_repo is None or local_repo.casefold() != repo.casefold():
            click.echo(
                "Control-plane ownership fix requires the target repository checkout."
            )
        else:
            path = _codeowners_path()
            if any(part.is_symlink() for part in (path, *path.parents)):
                click.echo(f"{path} must be a regular file for yolo.")
            else:
                content = path.read_text(encoding="utf-8") if path.exists() else ""
                if control_plane_block(content, cfg.bot_name) is not None:
                    click.echo(
                        "Review the existing control-plane CODEOWNERS block, "
                        "commit any correction, and rerun `tend check --fix`."
                    )
                else:
                    login = detect_authenticated_user()
                    if login is None or login.casefold() == cfg.bot_name.casefold():
                        click.echo(
                            "Sign in to gh as a maintainer other than the Tend bot "
                            "to fix CODEOWNERS."
                        )
                    else:
                        _update_codeowners(f"@{login}", dry_run=False)
                        click.echo(
                            "Commit and merge the CODEOWNERS change, then rerun "
                            "`tend check --fix`."
                        )

    fixed_any = False
    rules_fixable = any(
        result.name.startswith("branch-protection:")
        or result.name == "control-plane-ruleset"
        for result in failures
    )
    merge_to_apply = cfg.merge
    if activation_blockers:
        current_bypass = update_ruleset_bypass(repo, default_branch, cfg.bot_name)
        if current_bypass == "pull_requests_only":
            click.echo()
            click.echo(
                "Yolo prerequisites are not all verified; preserving the "
                "existing pull-request-only merge access while these remain "
                "unresolved: "
                + ", ".join(result.name for result in activation_blockers)
            )
        elif current_bypass is None:
            click.echo()
            click.echo(
                "Yolo prerequisites are not all verified, and the current "
                "merge access could not be read; leaving merge rulesets "
                "unchanged."
            )
            rules_fixable = False
        else:
            merge_to_apply = "restricted"

    if rules_fixable or (activation_blockers and merge_to_apply == "restricted"):
        click.echo()
        if merge_to_apply != cfg.merge:
            click.echo(
                "Yolo prerequisites are not all verified; configuring restricted "
                "merge mode until these pass: "
                + ", ".join(result.name for result in activation_blockers)
            )
        else:
            click.echo(f"Configuring {cfg.merge} merge rulesets...")
        fix_result = fix_branch_protection(
            repo,
            default_branch,
            cfg.bot_name,
            merge_to_apply,
            cfg.protected_branches,
        )
        _print_check_results([fix_result])
        if fix_result.passed:
            fixed_any = True
            # The environment's admitted set is read off the branch-protection
            # results, which the ruleset just changed. Re-read them, or the
            # policy would be written from the pre-fix picture — for a repo
            # whose only failure was the missing ruleset, an empty one.
            applied_cfg = (
                cfg
                if merge_to_apply == cfg.merge
                else replace(cfg, merge=merge_to_apply)
            )
            results = run_all_checks(applied_cfg, repo)
            failures = [r for r in results if r.failed]

    if any(r.name == "actions-event-policy" for r in failures):
        click.echo()
        click.echo("Configuring Actions event policies...")
        fix_result = fix_actions_event_policy(repo, cfg)
        _print_check_results([fix_result])
        if fix_result.passed:
            fixed_any = True

    if any(r.name == "immutable-releases" for r in failures):
        click.echo()
        click.echo("Enabling immutable releases...")
        fix_result = fix_immutable_releases(repo)
        _print_check_results([fix_result])
        if fix_result.passed:
            fixed_any = True

    if any(r.name == "tag-protection" for r in failures):
        click.echo()
        click.echo("Protecting tag operations...")
        fix_result = fix_tag_protection(repo)
        _print_check_results([fix_result])
        if fix_result.passed:
            fixed_any = True

    environment_refs = operational_refs(results)
    can_fix_environment = not activation_blockers or (
        merge_to_apply == "restricted" and default_branch in environment_refs
    )
    if any(r.name == "environment" for r in failures) and can_fix_environment:
        click.echo()
        click.echo("Configuring the 'tend' environment...")
        # Read off the same run's branch-protection results, so the policy the
        # fix writes is the set the check just demanded — never a ref whose
        # protection this run could not verify. An empty set can't reach here:
        # the check reports unknown rather than failure when nothing verified.
        fix_result = fix_environment(repo, environment_refs)
        _print_check_results([fix_result])
        if fix_result.passed:
            fixed_any = True

    if (
        any(r.name == "codex-refresh-environment" for r in failures)
        and can_fix_environment
    ):
        click.echo()
        click.echo("Configuring the 'tend-codex-refresh' environment...")
        fix_result = fix_environment(repo, [default_branch], CODEX_REFRESH_ENVIRONMENT)
        _print_check_results([fix_result])
        if fix_result.passed:
            fixed_any = True

    if fixed_any:
        click.echo()
        click.echo("Re-running checks...")
        results = run_all_checks(cfg, repo)
        _print_check_results(results)
    if cfg.merge == "yolo" and any(
        r.passed is None and r.name != "actions-event-policy" for r in results
    ):
        raise click.ClickException(
            "Yolo security checks are incomplete; resolve the skipped checks."
        )
    if not fixed_any or any(r.failed for r in results):
        raise SystemExit(1)
