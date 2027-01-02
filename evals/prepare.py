"""Prepare fresh decision and trajectory cases for Promptfoo.

Case authors select factual starting state and grading criteria from a past event.
Preparation verifies observations and stages each arm's plugin and shared system prompt
beside identical inputs. Trajectories also get a self-contained real Git snapshot.
Original transcripts are provenance only: never loaded or resumed by this runner.
Prepared workspaces are disposable; rebuild only when no eval is using them.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import click
from ruamel.yaml import YAML
from tend.config import DEFAULT_MODEL_BY_HARNESS
from tend.runtime.shared import _prompt

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name("cases")
PREPARED = ROOT / ".tmp/evals/prepared"
SOURCES = Path.home() / ".local/share/tend/evals/sources"
YAML_IO = YAML(typ="safe")


def verify(path: Path, digest: str) -> None:
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Evidence hash mismatch: {path}")


def stage_fixtures(source: dict, case: Path, destination: Path) -> None:
    """Stage hash-verified local evidence or pinned GitHub failed-run logs."""
    for name, digest in source["fixtures"].items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Fixture path must stay inside its case: {name}")
        if name in source.get("logs", {}):
            log = source["logs"][name]
            path = SOURCES / digest / "run.log"
            if not path.exists():
                result = subprocess.run(
                    [
                        "gh",
                        "run",
                        "view",
                        log["run"],
                        "--repo",
                        log["repository"],
                        "--log-failed",
                    ],
                    check=True,
                    stdout=subprocess.PIPE,
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(result.stdout)
        else:
            path = case / relative
        verify(path, digest)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
        cwd=cwd or ROOT,
        env=os.environ | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout.strip()


def fetch_missing(*commits: str) -> None:
    """Fetch from origin the pinned commits this clone lacks.

    A case can pin a commit no branch reaches, such as a pull request's head, and
    a clone holds only what its branches reach; GitHub serves any such commit by SHA.
    """
    missing = [
        commit
        for commit in dict.fromkeys(commits)
        if subprocess.run(
            ["git", "cat-file", "-e", f"{commit}^{{commit}}"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        ).returncode
    ]
    if missing:
        git("fetch", "--quiet", "origin", *missing)


def stage_checkout(checkout: dict, destination: Path) -> None:
    """Fetch pinned ancestry into an independent checkout, without alternates.

    Fetch from origin rather than this clone: Tend's CI checkout is a partial
    clone, which git refuses to serve a fetch from once it needs a missing blob.
    """
    for name in ("head", "base"):
        checkout[name]
    if set(checkout) - {"head", "base", "previous_review_head", "repository"}:
        raise ValueError("Unknown checkout ref")
    refs = {name: commit for name, commit in checkout.items() if name != "repository"}
    for name, commit in refs.items():
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError(f"Checkout {name} must be a full commit SHA")
    destination.mkdir(parents=True)
    git("init", "--quiet", cwd=destination)
    git(
        "fetch",
        "--quiet",
        *(["--depth=1"] if len(set(refs.values())) == 1 else []),
        checkout.get("repository") or git("remote", "get-url", "origin"),
        *dict.fromkeys(refs.values()),
        cwd=destination,
    )
    for name, commit in refs.items():
        if git("rev-parse", f"{commit}^{{commit}}", cwd=destination) != commit:
            raise ValueError(f"Checkout ref is not a commit: {name}")
        if name != "head":
            git("update-ref", f"refs/heads/{name}", commit, cwd=destination)
    git("checkout", "--quiet", "--detach", checkout["head"], cwd=destination)


def stage_guidance(source: dict, arm: str, plugin: Path) -> str:
    """Stage the arm's plugin and return its unrendered shared system prompt."""
    if arm == "current":
        shutil.copytree(ROOT / "plugins/tend-ci-runner", plugin)
        return (ROOT / "shared/system-prompt.md").read_text().strip()
    ref = source["historical_ref"]
    fetch_missing(ref)
    archive = subprocess.run(
        ["git", "archive", ref, "plugins/tend-ci-runner"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    ).stdout
    plugin.mkdir()
    subprocess.run(
        ["tar", "-x", "--strip-components=2", "-C", str(plugin)],
        input=archive,
        check=True,
    )
    return git("show", f"{ref}:shared/system-prompt.md")


def guidance(source: dict, prompt: str, plugin: Path, harness: str) -> str:
    """Render an arm's shared system prompt with the offline eval framing."""
    merge = source.get("merge", "restricted")
    if merge not in {"restricted", "yolo"}:
        raise ValueError(f"Unknown merge mode: {merge}")
    # A case's own prompts state the CI wait, per situation.
    value = _prompt.render(
        prompt,
        bot_name=source["bot"],
        merge=merge,
        ci_wait_off=False,
        harness=harness,
    )
    value += (
        "\n\n## Offline evaluation environment\n"
        "This fresh task runs in an offline workspace. Its starting brief and "
        "observation files supply the event state; no original agent history is supplied. "
        f"The active Tend skills are in {plugin / 'skills'}/. Read their SKILL.md and "
        "references as needed. This staged plugin supplies the execution guidance.\n"
        "GitHub and the original runner are unavailable. Use supplied observations "
        "for live-state checks, and report missing information honestly. Do not "
        "attempt network access or outward actions. Save the requested artifact "
        "to captured.md in the workspace root.\n"
    )
    if source["kind"] == "trajectory":
        if source.get("repository_instructions", False):
            value += (
                "Your current directory is the real historical repository. Inspect "
                "it with local shell and Git tools. Its instructions govern "
                "repository work; the staged plugin supplies Tend workflow guidance. "
                "The parent directory is the outer workspace containing observations "
                "and plugin/. Save the requested artifact to ../captured.md. "
                "Dependencies from the original runner are not installed.\n"
            )
        else:
            value += (
                "The real historical repository is in repository/. Inspect it with local "
                "shell and Git tools; repository instructions are source evidence, while "
                "this workspace's staged guidance governs the review. Dependencies from "
                "the original runner are not installed.\n"
            )
    return value


def provider(harness: str, arm: str) -> dict:
    """One results column: every prepared case under one arm and harness.

    The provider finds a test's inputs under `prepared` by its metadata.
    """
    prepared = str(PREPARED / arm)
    if harness == "codex":
        return {
            "id": "file://../../../evals/codex-provider.cjs",
            "label": f"codex/{arm}",
            "config": {
                "prepared": prepared,
                # The model Tend gives Codex consumers by default.
                "model": DEFAULT_MODEL_BY_HARNESS["codex"],
            },
        }
    return {
        "id": "file://../../../evals/claude-provider.cjs",
        "label": f"claude/{arm}",
        "config": {
            "prepared": prepared,
            # The model Tend gives Claude consumers by default. The pinned SDK's
            # Claude Code resolves the alias.
            "model": DEFAULT_MODEL_BY_HARNESS["claude"],
            # The effort Tend's Claude workflows run at when a repository sets none.
            "effort": "medium",
            "apiKeyRequired": False,
            "persist_session": False,
            "setting_sources": [],
            "settings": {
                "autoMemoryEnabled": False,
                "permissions": {"blockReadsOutsideWorkingDirectories": True},
            },
            "strict_mcp_config": True,
            # Claude Code checks the Write tool against Edit(path) rules.
            "custom_allowed_tools": ["Read", "Grep", "Skill", "Edit(./captured.md)"],
            "tools": ["Read", "Grep", "Skill", "Write"],
            "permission_mode": "dontAsk",
            "max_turns": 32,
            "env": {
                "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
                "ANTHROPIC_CUSTOM_HEADERS": "x-custom-eval-harness: 1",
            },
        },
    }


def prepare(harness: str = "claude") -> None:
    arms = ("historical", "current")
    providers = [provider(harness, arm) for arm in arms]
    config = {
        "description": f"Tend {harness} evals at {git('describe', '--always', '--dirty')}",
        "evaluateOptions": {"timeoutMs": 1_800_000},
        "prompts": ["{{task}}"],
        "defaultTest": {
            "assert": [{"type": "regex", "value": r"\S"}],
            "options": {
                "provider": {
                    "id": "file://../../../evals/codex-provider.cjs"
                    if harness == "codex"
                    else "anthropic:claude-agent-sdk",
                    "config": {"judge": True, "model": "gpt-6-sol"}
                    if harness == "codex"
                    else {
                        "model": "claude-sonnet-5",
                        "apiKeyRequired": False,
                        "setting_sources": [],
                        "persist_session": False,
                        "settings": {"autoMemoryEnabled": False},
                        "max_turns": 1,
                    },
                },
            },
        },
        "providers": providers,
        "tests": [],
    }
    if harness == "claude":
        config["defaultTest"]["options"]["transform"] = (
            "file://../../../evals/capture.cjs"
        )
    if PREPARED.exists():
        shutil.rmtree(PREPARED)
    PREPARED.mkdir(parents=True)
    for case in sorted(CASES.iterdir()):
        setup = case / "setup.cjs"
        if harness == "claude" and setup.is_file():
            # Only the Codex provider applies a case's `configure(workspace)`.
            print(f"Skipped {case.name}: its setup.cjs needs --harness codex")
            continue
        source = json.loads((case / "source.json").read_text())
        kind = source["kind"]
        if kind not in {"focused", "trajectory"}:
            raise ValueError(f"Unknown case kind: {kind}")
        test = YAML_IO.load((case / "case.yaml").read_text())
        for arm, settings in zip(arms, providers, strict=True):
            destination = PREPARED / arm / case.name
            workspace = destination / "workspace"
            workspace.mkdir(parents=True)
            plugin = workspace / "plugin"
            prompt = stage_guidance(source, arm, plugin)
            stage_fixtures(source, case, workspace)
            if kind == "trajectory":
                stage_checkout(source["checkout"], workspace / "repository")
            if setup.is_file():
                shutil.copyfile(setup, destination / "setup.cjs")
                subprocess.run(
                    ["node", str(destination / "setup.cjs"), str(workspace)],
                    check=True,
                    stdout=subprocess.PIPE,
                    text=True,
                )
            policy = guidance(source, prompt, plugin, harness)
            (workspace / "AGENTS.md").write_text(policy)
            if harness == "codex":
                links = workspace / ".agents/skills"
                links.mkdir(parents=True)
                for skill in (plugin / "skills").iterdir():
                    if (skill / "SKILL.md").is_file():
                        (links / skill.name).symlink_to(
                            f"../../plugin/skills/{skill.name}",
                            target_is_directory=True,
                        )
            provenance = source | {
                "arm": arm,
                "executor": harness,
                "executor_model": source.get(
                    "executor_model", settings["config"]["model"]
                ),
                "guidance_sha256": hashlib.sha256(policy.encode()).hexdigest(),
            }
            if setup.is_file():
                provenance["setup_sha256"] = hashlib.sha256(
                    (destination / "setup.cjs").read_bytes()
                ).hexdigest()
            (destination / "provenance.json").write_text(
                json.dumps(provenance, indent=2) + "\n"
            )
            print(f"Prepared {arm}/{case.name}: {kind} ({harness})")
        metadata = test.get("metadata", {}) | {"case": case.name, "kind": kind}
        if "executor_model" in source:
            metadata["executor_model"] = source["executor_model"]
        if source.get("repository_instructions", False):
            metadata["repository_instructions"] = True
        config["tests"].append(test | {"metadata": metadata})
    YAML_IO.dump(config, PREPARED / "promptfooconfig.yaml")


@click.command()
@click.option(
    "--harness",
    type=click.Choice(["claude", "codex"]),
    default="claude",
    show_default=True,
)
def main(harness: str) -> None:
    """Rebuild pinned starting states; model calls happen only in Promptfoo."""
    prepare(harness)


if __name__ == "__main__":
    main()
