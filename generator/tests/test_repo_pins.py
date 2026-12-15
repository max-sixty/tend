"""Repo-wide invariants that no single suite owns.

Mostly pins: a version named in two places drifts silently unless something
asserts the pair. The rest are lints over a whole tree — a shape that holds for
every file, not a phrase pinned in one.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from tend.config import KNOWN_HARNESSES, Config
from tend.runtime.shared import _prompt as prompt

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_generated_workflow_snapshot_hook_covers_every_snapshot() -> None:
    config = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / ".pre-commit-config.yaml").read_text()
    )
    hooks = [
        hook
        for repo in config["repos"]
        for hook in repo["hooks"]
        if hook.get("name") == "Lint generated workflow snapshots"
    ]
    assert len(hooks) == 1, f"expected one snapshot actionlint hook, got: {hooks}"

    snapshots = sorted((REPO_ROOT / "generator/tests/_regtest_outputs").glob("*.out"))
    assert snapshots, "no generated workflow snapshots found"

    pattern = re.compile(hooks[0]["files"])
    unmatched = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in snapshots
        if not pattern.search(path.relative_to(REPO_ROOT).as_posix())
    ]
    assert not unmatched, f"snapshot actionlint hook skips: {unmatched}"


def test_claude_transcript_summary_is_opt_in() -> None:
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / "claude" / "action.yaml").read_text()
    )

    assert action["inputs"]["show_full_output"]["default"] == "false"


def test_codex_action_does_not_choose_a_model_for_direct_callers() -> None:
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / "codex" / "action.yaml").read_text()
    )

    assert "default" not in action["inputs"]["model"]


def test_codex_agent_never_receives_the_pat_or_api_key() -> None:
    """Long-lived credentials stop in runner-owned auth and proxy steps."""
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / "codex" / "action.yaml").read_text()
    )
    steps = {step["name"]: step for step in action["runs"]["steps"]}

    assert "experimental" in action["name"].lower()
    setup_env = steps["Set up credential-isolation sandbox"]["env"]
    assert setup_env["TEND_GH_TOKEN"] == "${{ inputs.github_token }}"
    assert setup_env["TEND_GITHUB_ONLY"] == "1"
    assert "TEND_OPENAI_API_KEY" not in setup_env
    auth = steps["Configure Codex auth"]
    assert auth["env"]["OPENAI_API_KEY"] == "${{ inputs.openai_api_key }}"
    assert auth["env"]["CODEX_AUTH_JSON"] == "${{ inputs.codex_auth_json }}"
    assert "tend-codex-auth.json" in auth["run"]
    openai_proxy = steps["Start OpenAI Responses proxy"]
    assert openai_proxy["if"] == "steps.codex_auth.outputs.mode == 'api-key'"
    assert openai_proxy["env"]["PROXY_API_KEY"] == "${{ inputs.openai_api_key }}"
    assert shlex.split(openai_proxy["run"]) == [
        "tend",
        "runtime",
        "codex",
        "responses-proxy",
        "start",
    ]
    assert [
        name
        for name, step in steps.items()
        if "${{ inputs.openai_api_key }}" in str(step)
    ] == ["Configure Codex auth", "Start OpenAI Responses proxy"]
    assert [
        name
        for name, step in steps.items()
        if "${{ inputs.codex_auth_json }}" in str(step)
    ] == ["Configure Codex auth"]
    subscription = steps["Stage subscription auth (sandbox)"]
    assert subscription["if"] == "steps.codex_auth.outputs.mode == 'subscription'"
    assert not (
        {"OPENAI_API_KEY", "CODEX_AUTH_JSON", "GH_TOKEN", "GITHUB_TOKEN"}
        & subscription.get("env", {}).keys()
    )
    assert '"$AGENT_HOME/.codex/auth.json"' in subscription["run"]
    assert 'rm -f -- "$RUNNER_TEMP/tend-codex-auth.json"' in subscription["run"]
    run_env = steps["Run Codex"]["env"]
    assert not (
        {"OPENAI_API_KEY", "CODEX_AUTH_JSON", "GH_TOKEN", "GITHUB_TOKEN"}
        & run_env.keys()
    )
    assert shlex.split(steps["Run Codex"]["run"]) == [
        "exec",
        "tend",
        "runtime",
        "launch-agent",
    ]
    assert "CODEX_SANDBOX_MODE" not in run_env
    assert run_env["AUTH_MODE"] == "${{ steps.codex_auth.outputs.mode }}"
    assert steps["Token usage"]["env"]["SANDBOX_REAPED"] == (
        "${{ steps.codex.outputs.sandbox_reaped }}"
    )


def test_codex_action_drives_its_stateful_phases_through_the_runner() -> None:
    """The action runs setup through the installed Tend runtime CLI.

    The lifecycle dispatches the agent command inside the sandbox; these
    assertions cover the two outer action commands and their package interface.
    """
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / "codex" / "action.yaml").read_text()
    )
    steps = action["runs"]["steps"]
    prefix = ("tend", "runtime", "codex")
    setup = {
        "Install Tend plugins (sandbox)": "install-plugin",
        "Stage AGENTS.md (sandbox)": "stage-agents",
    }
    commands = {step["name"]: step["run"] for step in steps if "run" in step}
    for name, command in setup.items():
        assert tuple(shlex.split(commands[name])) == (*prefix, command)

    run_codex = next(step for step in steps if step["name"] == "Run Codex")
    assert "TEND_CODEX_RUNNER" not in run_codex["env"]


def test_codex_marketplace_declares_the_plugins_the_runner_installs() -> None:
    """`runner.py` copies this manifest into the sandbox and installs both
    plugins by name (`plugin add <name>@tend`, pinned in test_codex_runner.py).
    A rename here surfaces only as a failed Codex run.
    """
    marketplace = json.loads(
        (REPO_ROOT / ".agents" / "plugins" / "marketplace.json").read_text()
    )
    sources = {plugin["name"]: plugin["source"] for plugin in marketplace["plugins"]}

    assert {"install-tend", "tend-ci-runner"} <= set(sources)
    missing = sorted(
        name
        for name, source in sources.items()
        if not (REPO_ROOT / source["path"]).is_dir()
    )
    assert not missing, f"marketplace points at no directory for: {missing}"


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_sandbox_resources_are_removed_immediately_after_agent_reap(
    harness: str,
) -> None:
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / harness / "action.yaml").read_text()
    )
    steps = action["runs"]["steps"]
    run_name = "Run Claude" if harness == "claude" else "Run Codex"
    run_at = next(index for index, step in enumerate(steps) if step["name"] == run_name)
    cleanup_at = run_at + (2 if harness == "codex" else 1)
    if harness == "codex":
        stop = steps[run_at + 1]
        assert stop["name"] == "Stop OpenAI Responses proxy"
        assert stop["if"] == "always()"
        assert shlex.split(stop["run"]) == [
            "tend",
            "runtime",
            "codex",
            "responses-proxy",
            "stop",
        ]
    cleanup = steps[cleanup_at]

    assert cleanup["name"] == "Dispose sandbox resources"
    assert cleanup["if"] == "always()"
    assert shlex.split(cleanup["run"]) == [
        "tend",
        "runtime",
        "dispose-sandbox-resources",
    ]


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_agent_launch_replaces_the_step_shell(harness: str) -> None:
    """A cancelled job signals only the step shell's PID.

    bash neither passes SIGINT to its foreground child nor survives SIGTERM, so
    a supervisor run beneath it never sees the cancel, never reaps the sandbox,
    and its session log is never exported. ``exec`` makes the supervisor the
    process the runner signals.
    """
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / harness / "action.yaml").read_text()
    )
    steps = {step["name"]: step for step in action["runs"]["steps"]}
    run_name = "Run Claude" if harness == "claude" else "Run Codex"

    assert shlex.split(steps[run_name]["run"]) == [
        "exec",
        "tend",
        "runtime",
        "launch-agent",
    ]


def test_hosted_probe_launches_only_from_the_installed_action_package() -> None:
    script = (REPO_ROOT / "proxy" / "test-setup-sandbox.sh").read_text()
    invocation = "tend runtime launch-agent || rc=$?"

    assert script.count(invocation) == 2
    assert "-s shared/steps/launch_agent.py" not in script


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_experimental_memory_gist_sync_cannot_replace_the_agent_verdict(
    harness: str,
) -> None:
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / harness / "action.yaml").read_text()
    )
    steps = {step["name"]: step for step in action["runs"]["steps"]}
    restore = steps["Restore experimental memory Gist"]
    save = steps["Save experimental memory Gist"]
    cleanup = steps["Remove experimental memory Gist working copy"]

    assert action["inputs"]["memory_gist"]["default"] == "false"
    assert restore["if"] == "inputs.memory_gist == 'true'"
    for step in (restore, save, cleanup):
        assert step["continue-on-error"] is True
    assert save["if"] == (
        "always() && steps.auto_memory.outcome == 'success' && "
        f"steps.{harness}.outputs.sandbox_reaped == 'true'"
    )
    assert cleanup["if"] == "always() && steps.auto_memory.outcome == 'success'"


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_memory_gist_actions_share_the_trusted_lifecycle(harness: str) -> None:
    """Only restore/save receive Gist credentials; save follows sandbox disposal.

    The shared Python helper owns working copies outside disposable resources,
    so actions only invoke the lifecycle rather than constructing it in shell.
    """
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / harness / "action.yaml").read_text()
    )
    steps = action["runs"]["steps"]
    names = [step["name"] for step in steps]
    restore_name = "Restore experimental memory Gist"
    save_name = "Save experimental memory Gist"
    cleanup_name = "Remove experimental memory Gist working copy"
    lifecycle = {step["name"]: step for step in steps}

    for name, command in (
        (restore_name, "restore"),
        (save_name, "save"),
        (cleanup_name, "cleanup"),
    ):
        invocation = lifecycle[name]["run"]
        assert len(invocation.splitlines()) == 1
        assert shlex.split(invocation) == [
            "tend",
            "runtime",
            "gist-memory",
            command,
        ]
    assert lifecycle[restore_name]["env"]["TEND_HARNESS"] == harness

    assert (
        names.index(restore_name)
        < names.index(f"Run {harness.capitalize()}")
        < names.index("Dispose sandbox resources")
        < names.index(save_name)
        < names.index(cleanup_name)
    )
    if harness == "codex":
        assert names.index(restore_name) < names.index("Stage AGENTS.md (sandbox)")

    for step in steps:
        if step["name"] in {restore_name, save_name}:
            assert step["env"]["GITHUB_TOKEN"] == "${{ inputs.github_token }}"
            assert step["env"]["TEND_MEMORY_GIST_ID"] == "${{ inputs.memory_gist_id }}"
        else:
            assert "${{ inputs.memory_gist_id }}" not in json.dumps(step)
    assert "GITHUB_TOKEN" not in lifecycle[cleanup_name].get("env", {})
    assert "${{ inputs.github_token }}" not in json.dumps(lifecycle[cleanup_name])


def test_uv_build_range_admits_the_pinned_uv() -> None:
    # uv only *warns* when `build-system.requires` doesn't contain the uv
    # running the build, so a stale range survives every release and every
    # `uv sync` without failing anything. The harness `uv_version` inputs are
    # the repo's statement of which uv is current — the weekly sweep moves them
    # to the latest release — so tying the range to them makes that sweep carry
    # the backend along instead of leaving it for someone to notice in the noise.
    # Both operands are in-repo, so this can only go red on a bump, never on
    # the day astral publishes something.
    requires = tomllib.loads((REPO_ROOT / "generator" / "pyproject.toml").read_text())[
        "build-system"
    ]["requires"]
    backends = [
        Requirement(r)
        for r in requires
        if canonicalize_name(Requirement(r).name) == "uv-build"
    ]
    assert len(backends) == 1, f"expected one uv_build requirement, got: {requires}"

    uv_version, _ = _install_uv_pins()

    assert Version(uv_version) in backends[0].specifier, (
        f"build-system.requires pins `{backends[0]}`, which does not contain the "
        f"uv this repo pins ({uv_version}); `uv build` warns and the wheel is "
        "built by a backend a release older than the uv building it"
    )


def _install_uv_pins() -> tuple[str, dict[str, str]]:
    """The uv version and per-`runner.arch` archive sha256s install-uv.sh pins."""
    script = (REPO_ROOT / "shared" / "steps" / "install-uv.sh").read_text()
    (version,) = re.findall(r"^UV_VERSION=(\S+)$", script, re.MULTILINE)
    arches = {"x86_64": "X64", "aarch64": "ARM64"}
    sha256 = {
        arches[machine]: digest
        for machine, digest in re.findall(
            r"^  (\w+)\)\n    target=\S+\n    sha256=([0-9a-f]{64})$",
            script,
            re.MULTILINE,
        )
    }
    assert set(sha256) == set(arches.values()), f"install-uv.sh arms: {sha256}"
    return version, sha256


# A `uses:` line outside a comment. Tests carry arbitrary refs as fixture data,
# and generated tend-*.yaml track the published release rather than this tree.
USES_LINE = re.compile(r"^\s*(?:- )?uses: *(\S+)(.*)$", re.MULTILINE)
PINNED_REF = re.compile(r"(?P<action>[^@]+)@(?P<sha>[0-9a-f]{40})")
VERSION_COMMENT = re.compile(r" # (v\d+\.\d+\.\d+)")


def test_third_party_actions_are_pinned_by_sha() -> None:
    """A tag, even an exact one, is a pointer its publisher can move.

    The `# vX.Y.Z` comment is what the weekly sweep compares against the latest
    release, and one pin per action keeps each bump to a single value.
    """
    files = subprocess.run(
        [
            "git",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "*.yaml",
            "*.yml",
            "*.j2",
            "*.py",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    pins: dict[str, set[tuple[str, str]]] = {}
    bad = []
    for name in files:
        path = Path(name)
        if (
            not (REPO_ROOT / path).is_file()
            or "tests" in path.parts
            or path.name.startswith("test_")
            or (
                path.parent == Path(".github/workflows")
                and path.name.startswith("tend-")
            )
        ):
            continue
        for ref, rest in USES_LINE.findall((REPO_ROOT / path).read_text()):
            if ref.startswith(("./", "max-sixty/tend/", "docker://")):
                continue
            pinned = PINNED_REF.fullmatch(ref)
            comment = VERSION_COMMENT.fullmatch(rest)
            if not (pinned and comment):
                bad.append(f"{name}: {ref}{rest}")
                continue
            pins.setdefault(pinned["action"], set()).add((pinned["sha"], comment[1]))
    assert not bad, f"expected `owner/repo@<40-hex sha> # vX.Y.Z`: {bad}"
    assert pins, "no third-party `uses:` refs found"
    split = {action: refs for action, refs in pins.items() if len(refs) > 1}
    assert not split, f"actions pinned at more than one ref: {split}"


def test_pre_commit_hooks_are_pinned_by_sha() -> None:
    """Hook repos are tags too; `pre-commit autoupdate --freeze` keeps them SHAs."""
    config = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / ".pre-commit-config.yaml").read_text()
    )
    unpinned = [
        f"{repo['repo']}@{repo['rev']}"
        for repo in config["repos"]
        if repo["repo"] != "local" and not re.fullmatch(r"[0-9a-f]{40}", repo["rev"])
    ]
    assert not unpinned, f"expected `rev: <sha>  # frozen: <tag>`: {unpinned}"


def test_codex_actions_pin_the_same_cli_version() -> None:
    versions = {
        action: YAML(typ="safe", pure=True).load((REPO_ROOT / action).read_text())[
            "inputs"
        ]["codex_version"]["default"]
        for action in ("codex/action.yaml", "codex/refresh/action.yaml")
    }

    assert len(set(versions.values())) == 1, f"Codex CLI pins differ: {versions}"


def test_codex_smoke_uses_only_access_auth_on_canonical_main() -> None:
    path = REPO_ROOT / ".github/workflows/codex-model-smoke.yaml"
    workflow = YAML(typ="safe", pure=True).load(path.read_text())
    assert set(workflow["on"]) == {"workflow_dispatch"}
    job = workflow["jobs"]["smoke"]
    assert job["if"] == (
        "github.repository == 'max-sixty/tend' && github.ref == 'refs/heads/main'"
    )
    assert job["environment"] == {"name": "tend", "deployment": False}
    assert job["permissions"] == {"contents": "read"}
    checkout = job["steps"][0]
    assert checkout["with"] == {
        "ref": "${{ github.sha }}",
        "persist-credentials": False,
    }
    assert re.findall(r"secrets\.([A-Z_]+)", path.read_text()) == ["CODEX_AUTH_JSON"]
    smoke = job["steps"][-1]
    assert smoke["env"] == {"CODEX_AUTH_JSON": "${{ secrets.CODEX_AUTH_JSON }}"}
    assert smoke["run"] == (
        "uv run --package tend --no-dev tend runtime codex model-smoke"
    )
    assert (
        REPO_ROOT / "generator/src/tend/runtime/codex/codex_model_smoke.py"
    ).is_file()


def test_codex_rotation_test_owns_only_its_environment_on_canonical_main() -> None:
    path = REPO_ROOT / ".github/workflows/codex-rotation-test.yaml"
    workflow = YAML(typ="safe", pure=True).load(path.read_text())
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["concurrency"] == {
        "group": "codex-rotation-test",
        "cancel-in-progress": False,
    }
    job = workflow["jobs"]["rotate"]
    assert job["if"] == (
        "github.repository == 'max-sixty/tend' && github.ref == 'refs/heads/main'"
    )
    assert job["environment"] == {"name": "codex-rotation-test", "deployment": False}
    assert job["permissions"] == {"contents": "read"}
    assert job["steps"][0]["with"] == {
        "ref": "${{ github.sha }}",
        "persist-credentials": False,
    }
    assert set(re.findall(r"secrets\.([A-Z_]+)", path.read_text())) == {
        "CODEX_AUTH_JSON",
        "CODEX_ROTATION_TEST_PAT",
    }
    prefix = "uv run --package tend --no-dev tend runtime codex rotation-test "
    steps = {
        step["run"].removeprefix(prefix).split()[0]: step
        for step in job["steps"]
        if "run" in step
    }
    assert list(steps) == ["check-write", "rotate", "persist", "verify"]
    for name, step in steps.items():
        assert step["run"].startswith(prefix)
        assert "${{" not in step["run"]
        # The candidate CLI runs only in rotate and verify, which must not hold
        # the write-back token.
        holds_pat = "CODEX_ROTATION_TEST_PAT" in str(step.get("env", {}))
        assert holds_pat is (name in {"check-write", "persist"})


def test_release_requires_successful_smoke_on_exact_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Execute the publication gate with GitHub run-list responses.

    The GitHub CLI boundary is replaced; the workflow runs its owning script,
    including rejecting API failure and a successful different SHA.
    """
    workflow = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / ".github/workflows/pypi-release.yaml").read_text()
    )
    build = workflow["jobs"]["build"]
    assert build["permissions"] == {"contents": "read", "actions": "read"}
    gate = next(
        step
        for step in build["steps"]
        if step.get("name") == "Require successful Codex smoke on the release commit"
    )
    assert gate["shell"] == "bash"
    assert gate["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "if" not in gate and "continue-on-error" not in gate
    assert workflow["jobs"]["pypi"]["needs"] == "build"
    assert workflow["jobs"]["github-release"]["needs"] == "pypi"

    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$@" > "$SMOKE_ARGS"\n'
        'printf "%s\\n" "$SMOKE_RUNS"\n'
        'exit "$SMOKE_GH_EXIT"\n'
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_REPOSITORY", "max-sixty/tend")
    monkeypatch.setenv("SMOKE_ARGS", str(tmp_path / "args"))
    success = {"headSha": "a" * 40, "status": "completed", "conclusion": "success"}
    cases = [
        ([success], 0, True),
        ([], 0, False),
        ([success | {"headSha": "b" * 40}], 0, False),
        ([success | {"status": "in_progress"}], 0, False),
        ([success | {"conclusion": "failure"}], 0, False),
        ([success], 1, False),
    ]
    for runs, gh_exit, accepted in cases:
        monkeypatch.setenv("SMOKE_RUNS", json.dumps(runs))
        monkeypatch.setenv("SMOKE_GH_EXIT", str(gh_exit))
        result = subprocess.run(
            ["bash", "-eo", "pipefail", "-c", gate["run"]],
            capture_output=True,
            text=True,
            check=False,
        )
        assert (result.returncode == 0) is accepted, (runs, gh_exit, result.stderr)
    args = (tmp_path / "args").read_text().splitlines()
    assert args == [
        "run",
        "list",
        "--repo",
        "max-sixty/tend",
        "--workflow",
        "codex-model-smoke.yaml",
        "--branch",
        "main",
        "--commit",
        "a" * 40,
        "--event",
        "workflow_dispatch",
        "--json",
        "headSha,status,conclusion",
    ]


# Every `${{ github.action_path }}/…` reference in the composite actions.
# Nothing else reads them: the pre-commit actionlint hook is pinned to
# ^.github/workflows/, so neither action.yaml is linted at all, and no workflow
# here consumes the actions with `uses: ./` — they pin a released ref, so an
# edited body first runs in a consumer's job. A path that resolves nowhere fails
# its step, for every consumer, on the first run after a release.
ACTION_PATH_REF = re.compile(r"\$\{\{\s*github\.action_path\s*\}\}/?([^\s\"')]*)")


# Every composite action a consumer's workflow can name. Each ships at the
# release tag under its own path, so a new one is covered with no edit here.
COMPOSITE_ACTIONS = tuple(
    str(path.relative_to(REPO_ROOT))
    for path in sorted(REPO_ROOT.glob("**/action.yaml"))
    if not {"node_modules", ".tmp", ".venv"} & set(path.parts)
)


@pytest.mark.parametrize("action", COMPOSITE_ACTIONS)
def test_credential_actions_cache_only_in_restricted_mode(action: str) -> None:
    """Only restricted mode trusts main-branch code that can publish caches.

    The harness actions, which take the merge mode, keep their cache for it.
    """
    data = YAML(typ="safe").load((REPO_ROOT / action).read_text())
    restores = [
        step
        for step in data["runs"]["steps"]
        if step.get("uses", "").split("@", 1)[0].casefold()
        in {"actions/cache", "actions/cache/restore"}
    ]
    if "merge" in (data.get("inputs") or {}):
        assert restores, f"{action} must retain caching in restricted mode"
    assert all(step.get("if") == "inputs.merge == 'restricted'" for step in restores)


@pytest.mark.parametrize("action", COMPOSITE_ACTIONS)
def test_action_path_references_resolve(action: str) -> None:
    action_path = REPO_ROOT / action
    body = action_path.read_text()
    matched = ACTION_PATH_REF.findall(body)

    missing = [
        ref
        for ref in sorted(set(matched))
        if not (action_path.parent / ref).resolve().exists()
    ]
    assert not missing, f"{action} references nothing at: {missing}"


# Every `references/<file>` a skill cites. A reference holds text one skill owns,
# and the citation is the only path to it: one pointing nowhere means the session
# reads no file and goes ahead without it, with nothing failing. The path is
# written from the owning skill's directory, with that skill in front of it where
# another skill's text does the citing (``/tend-ci-runner:review`'s
# `references/approving.md``).
SKILL_REFERENCE = re.compile(
    r"(?:`/[a-z-]+:(?P<skill>[a-z-]+)`'s\s+)?`?" r"references/(?P<file>[\w.-]+\.\w+)`?"
)
# A bare filename inside a `references/` directory. Its own neighbour is still
# cited `references/<file>`, so that one citation form reads the same wherever
# it appears and moves with the text that carries it.
BARE_MD = re.compile(r"`(?P<file>[\w-]+\.md)`")
# Names that are bare wherever they appear: the files a repo carries at its own
# root, and `SKILL.md`, which reference files name literally (a path in a shell
# recipe, the file a new skill starts as). Citing a *rule* in the skill's own
# `SKILL.md` still goes by section and skill, which no regex can tell from the
# literal mentions — AGENTS.md's Authoring skills carries that half.
ROOT_FILES = {
    "AGENTS.md",
    "CLAUDE.local.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    "README.md",
    "SKILL.md",
}


def test_skill_reference_citations_resolve() -> None:
    """Every `references/` citation resolves, and every reference file is cited.

    A citation naming a file that isn't there loads nothing; a file nothing
    names loads in no session. Both ship silently, so the check runs in each
    direction.
    """
    skill_dirs = [
        *(REPO_ROOT / "plugins").glob("*/skills/*"),
        *(REPO_ROOT / ".claude" / "skills").glob("*"),
    ]
    by_name = {d.name: d for d in skill_dirs}
    on_disk = {path for d in skill_dirs for path in (d / "references").glob("*.md")}
    resolved: set[Path] = set()
    cited, broken = 0, []

    for skill in skill_dirs:
        # Symlinks stay in: `shared/` is reachable only through them.
        for path in skill.glob("**/*.md"):
            text = path.read_text()

            for match in SKILL_REFERENCE.finditer(text):
                cited += 1
                named = match.group("skill")
                if named and named not in by_name:
                    broken.append(
                        f"{path.relative_to(REPO_ROOT)}: no skill named `{named}`"
                    )
                    continue
                owner = by_name[named] if named else skill
                target = owner / "references" / match.group("file")
                if target.exists():
                    resolved.add(target)
                else:
                    broken.append(
                        f"{path.relative_to(REPO_ROOT)}: {match.group().strip()}"
                    )

            if path.parent.name == "references":
                for match in BARE_MD.finditer(text):
                    name = match.group("file")
                    if name not in ROOT_FILES:
                        broken.append(
                            f"{path.relative_to(REPO_ROOT)}: `{name}` — cite it "
                            f"as `references/{name}`, or add it to ROOT_FILES "
                            f"if the repo carries it at its root"
                        )

    assert cited, "no references/ citations found — did the skill layout move?"
    assert not broken, "references named but absent:\n" + "\n".join(broken)

    orphans = sorted(str(path.relative_to(REPO_ROOT)) for path in on_disk - resolved)
    assert not orphans, (
        "reference files no skill cites, so no session loads them:\n"
        + "\n".join(orphans)
    )


# `@file.md`, as a CLAUDE.md import line or an inline span. That import is a
# memory-file feature: a skill body reaches the session with the line verbatim,
# so the file loads only if the session guesses to read it.
AT_INCLUDE = re.compile(r"(?m)^@[\w./-]+\.md\s*$|`@[\w./-]+\.md`")


def test_skills_cite_files_rather_than_at_include_them() -> None:
    """A skill loads a neighbouring file by citing it, never by `@` import."""
    skill_dirs = [
        *(REPO_ROOT / "plugins").glob("*/skills/*"),
        *(REPO_ROOT / ".claude" / "skills").glob("*"),
    ]
    found = [
        f"{path.relative_to(REPO_ROOT)}: {match.group().strip()}"
        for skill in skill_dirs
        for path in skill.glob("**/*.md")
        for match in AT_INCLUDE.finditer(path.read_text())
    ]
    listing = "\n".join(found)
    assert not found, f"cite these as `references/<file>.md` instead:\n{listing}"


# Inline `run:` bodies in the composite actions. Nothing else lints them:
# actionlint only reads workflow files (it parses an action.yaml as a malformed
# workflow — "jobs section is missing"), and the shellcheck hook's `files:`
# regex covers the standalone step scripts, not `claude/` or `codex/`.
# Replace `${{ … }}` with an opaque shell variable before checking composite
# bodies. A literal placeholder would make shellcheck report on the replacement
# instead of the code (`[ -z "literal" ]` → SC2157 "always false").
GHA_EXPR = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)


@pytest.mark.parametrize("action", COMPOSITE_ACTIONS)
def test_inline_run_bodies_pass_shellcheck(action: str) -> None:
    """Hold inline step bodies to the same shellcheck the step scripts get.

    Severity matches the shellcheck hook in .pre-commit-config.yaml.
    """
    shellcheck = shutil.which("shellcheck")
    assert shellcheck, "install shellcheck (preinstalled on CI runners)"

    doc = YAML(typ="safe", pure=True).load((REPO_ROOT / action).read_text())
    steps = [step for step in doc["runs"]["steps"] if "run" in step]
    assert steps, f"{action}: no inline `run:` bodies found — did the schema move?"
    # `-s bash` below is a claim about the body, not a default: a step that
    # pinned `shell: sh` would have its bashisms checked as valid.
    not_bash = [s.get("name") for s in steps if "bash" not in s.get("shell", "")]
    assert not not_bash, f"{action}: not shellcheck-able as bash: {not_bash}"

    findings = []
    for step in steps:
        name, body = step.get("name", "<unnamed>"), step["run"]
        result = subprocess.run(
            [shellcheck, "-S", "warning", "-s", "bash", "-"],
            input=GHA_EXPR.sub("${_GHA_EXPR}", body),
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            findings.append(f"--- {action} :: {name}\n{result.stdout}")

    assert not findings, "\n".join(findings)


# Anchoring on `${{ … }}` would match the bare reference alone, letting
# `${{ inputs.x || '' }}` and `${{ format('{0}', inputs.x) }}` through. Any
# `inputs.<name>` in a `run:` body is necessarily a GHA expression — bash has no
# such syntax — so the unanchored match is both simpler and strictly broader.
# (`inputs['x']` index syntax is missed either way.)
INPUT_REF = re.compile(r"inputs\.([A-Za-z0-9_]+)")


@pytest.mark.parametrize("action", COMPOSITE_ACTIONS)
def test_inputs_reach_run_bodies_through_env(action: str) -> None:
    """An input must not be interpolated into an inline `run:` body.

    GitHub substitutes `${{ … }}` into the script *text* before bash parses it,
    so a value carrying a quote or `$(…)` stops being a string and becomes
    script executing as the runner user — which holds the real PAT and, under
    codex, the model key. Through `env:` the value is passed to the process,
    never to the parser. Nothing else catches this: shellcheck sees the
    placeholder the sibling test substitutes in, and actionlint does not read
    action.yaml at all.

    Every input already arrives this way, so the rule is a flat
    ban rather than a list of which values are secret enough to deserve it.
    """
    doc = YAML(typ="safe", pure=True).load((REPO_ROOT / action).read_text())

    inlined = [
        f"{step.get('name', '<unnamed>')} inlines inputs.{name}"
        for step in doc["runs"]["steps"]
        if "run" in step
        for name in sorted(set(INPUT_REF.findall(step["run"])))
    ]
    assert not inlined, (
        f"{action}: pass these through the step's `env:` instead of `${{{{ }}}}` "
        f"in the body: {inlined}"
    )


def test_codex_refresher_keeps_the_secret_writer_pat_out_of_the_model_step() -> None:
    doc = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / "codex" / "refresh" / "action.yaml").read_text()
    )
    steps = {step["name"]: step for step in doc["runs"]["steps"]}

    run = steps["Run Codex refresh"]
    assert run["continue-on-error"] is True
    assert set(run["env"]) == {"CODEX_HOME"}
    publish = steps["Publish refreshed auth"]
    assert publish["if"].startswith("always()")
    assert publish["env"]["GH_TOKEN"] == "${{ inputs.refresh_pat }}"
    assert publish["env"]["CODEX_OUTCOME"] == "${{ steps.codex.outcome }}"


def test_bundled_runner_instructions_never_return_with_cd_dash() -> None:
    """`cd -` cannot bring a session back to where a recipe started.

    It restores `$OLDPWD`, which is whatever the last `cd` left — after a
    recipe's second `cd` that is the first `cd`'s target, not the checkout.
    The worktree recipes end by deleting the directory they moved into, so a
    session that followed one is left with no working directory and every
    later command fails. A recipe that has to change directory does it in a
    subshell, which never moves the session's own cwd.
    """
    runner = REPO_ROOT / "plugins" / "tend-ci-runner"
    cd_dash = re.compile(r"(?<![\w-])cd\s+-(?![\w-])")
    offenders = sorted(
        f"{path.relative_to(REPO_ROOT)}:{number}"
        for path in runner.rglob("*")
        if path.suffix in {".md", ".py", ".sh"}
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if cd_dash.search(line)
    )

    assert offenders == []


def test_review_reviewers_sweeps_only_known_consumers() -> None:
    """The matrix is a hand-picked subset — the consumers nobody here
    maintains — so nothing enforces that it covers `consumers.json`. What it
    must not carry is a repo that is no longer a consumer at all: that leg
    fails remotely, on a missing `.config/tend.yaml`, rather than here.
    """
    workflow = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / ".github" / "workflows" / "review-reviewers.yaml").read_text()
    )
    matrix = workflow["jobs"]["review-reviewers"]["strategy"]["matrix"]["repo"]
    consumers = {
        entry["repo"]
        for entry in json.loads((REPO_ROOT / "data" / "consumers.json").read_text())
    }

    unknown = sorted(set(matrix) - consumers)
    assert not unknown, f"review-reviewers targets are not consumers: {unknown}"


def test_every_workflow_pins_the_same_tend_release() -> None:
    """`init` rewrites only the generated `tend-*.yaml` files.

    Every other workflow keeps whatever `max-sixty/tend/...` ref it was last
    given by hand, so each release leaves it a version behind until someone
    restamps it. The nightly sweep does the restamping; this is what decides
    whether it is needed.
    """
    refs = {
        ref
        for path in (REPO_ROOT / ".github" / "workflows").glob("*.y*ml")
        for ref in re.findall(r"max-sixty/tend/[\w./-]+@[^\s\"']+", path.read_text())
    }
    assert refs

    assert len({ref.split("@")[1] for ref in refs}) == 1, (
        f"workflows pin more than one tend release: {sorted(refs)}. "
        "Restamp the hand-maintained workflows onto the generated files' ref."
    )


# A bundled skill invoked as a slash command, or named by the system prompt's
# `${SKILL:<name>}` placeholder, which `_prompt.py` renders into that same
# invocation for whichever harness is running. `<name>` and `NAME` placeholders
# don't match, so prose about the citation form isn't read as a citation.
PLUGIN_SKILL = re.compile(r"(?:/tend-ci-runner:|\$\{SKILL:)(?P<skill>[a-z0-9-]+)")


def test_plugin_skill_citations_resolve() -> None:
    """Every `/tend-ci-runner:<name>` a shipped file cites exists.

    The skill listing every session carries is the plugin's index of its
    per-action skills, and a citation is how the text that needs one reaches it
    from the step that acts. A citation left behind by a rename resolves to
    nothing: the session loads no skill and goes ahead without the rules, with
    nothing failing. `CHANGELOG.md` is excluded — its entries are published
    release notes and name the skills as they stood at the time.
    """
    names = {
        path.parent.name
        for path in (REPO_ROOT / "plugins" / "tend-ci-runner" / "skills").glob(
            "*/SKILL.md"
        )
    }
    cited, broken = 0, []

    paths = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "*.md"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\0")
    for filename in sorted(set(paths) - {""}):
        path = REPO_ROOT / filename
        if path.name == "CHANGELOG.md" or not path.is_file():
            continue
        for match in PLUGIN_SKILL.finditer(path.read_text()):
            cited += 1
            if match.group("skill") not in names:
                broken.append(f"{path.relative_to(REPO_ROOT)}: {match.group()}")

    assert cited, "no plugin-skill citations found — did the skill layout move?"
    assert not broken, "skills cited but absent:\n" + "\n".join(broken)


# A conservative description cap for crowded Codex skill listings. Re-measured
# with Codex 0.160.0 and both plugins at SKILLS_MEASURED_AT: every shipped
# description appeared intact. Keep this cap for consumer installations that
# also carry other skills. The count spans both plugins; a listing with fewer
# skills shares the same budget among fewer, so only adding a skill past the
# count calls for checking the installed listing.
#
# To re-measure, install both plugins from this checkout into a throwaway Codex
# home and run any prompt:
#
#     export CODEX_HOME=$(mktemp -d)
#     codex login
#     codex plugin marketplace add "$PWD"
#     codex plugin add tend-ci-runner@tend; codex plugin add install-tend@tend
#     codex exec --skip-git-repo-check -s read-only "Quote your skills listing."
#     rm -rf "$CODEX_HOME"
#
# Log in afresh or derive access-only auth with
# `tend.runtime.codex.codex_subscription_auth.consumer_auth`. Copying the full
# `~/.codex/auth.json` lets a refresh inside the throwaway home rotate the
# refresh-token chain your own login depends on.
#
# Codex does not say when it shortens a description: 0.156.0 removed the
# "Skill descriptions were shortened to fit the skills context budget" warning,
# and the budget path cuts at a character index with no ellipsis. So the listing
# the model quotes back is the whole signal — a description that stops
# mid-sentence was cut, and its length is the share each one gets. Tighten the
# descriptions and re-run until none is cut. Codex still warns when a skill is
# left out of the listing entirely, which is the budget exhausted rather than
# shared thin.
DESCRIPTION_BUDGET = 130
SKILLS_MEASURED_AT = 27


def test_skill_frontmatter_is_loadable() -> None:
    """Installed skill frontmatter parses and fits the discovery listing.

    The harness reads `name` and `description` out of this block to build the
    listing that is the plugin's index. An unquoted `: ` inside a description
    makes the block invalid YAML, and a description over the budget is truncated
    in the listing — either way the skill stops being findable at the moment it
    is needed, with nothing failing. Only bundled CI skills must be internal.
    """
    yaml = YAML(typ="safe", pure=True)
    broken = []
    installed = sorted((REPO_ROOT / "plugins").glob("*/skills/*/SKILL.md"))
    assert len(installed) <= SKILLS_MEASURED_AT, (
        f"{len(installed)} skills across both plugins, more than the "
        f"{SKILLS_MEASURED_AT} the budget was measured at — re-measure the "
        "installed listing before updating the count and description cap"
    )

    for path in installed:
        name = path.relative_to(REPO_ROOT)
        head, _, _ = path.read_text().removeprefix("---\n").partition("\n---\n")
        try:
            front = yaml.load(head)
        except YAMLError as error:
            broken.append(
                f"{name}: frontmatter is not YAML ({error.__class__.__name__})"
            )
            continue
        if not isinstance(front, dict):
            broken.append(f"{name}: no `---` frontmatter block above the body")
            continue
        if front.get("name") != path.parent.name:
            broken.append(f"{name}: `name: {front.get('name')}` isn't the directory")
        if "tend-ci-runner" in path.parts and not (front.get("metadata") or {}).get(
            "internal"
        ):
            broken.append(f"{name}: bundled skills are `metadata: internal: true`")
        description = front.get("description", "")
        if not description:
            broken.append(f"{name}: no description, so the listing carries no trigger")
        elif len(description) > DESCRIPTION_BUDGET:
            broken.append(
                f"{name}: description is {len(description)} chars, over the "
                f"{DESCRIPTION_BUDGET} character cap"
            )

    assert not broken, "unloadable skill frontmatter:\n" + "\n".join(broken)


def test_every_workflow_prompt_names_a_skill_that_exists() -> None:
    """A prompt's first line invokes a skill; a rename leaves it pointing nowhere.

    `/<plugin>:<name>` resolves in that bundled plugin and `/<name>` in this
    repo's own `.claude/skills/`. Codex's `$<name>` resolves against installed
    plugins or `.agents/skills/`, including the repo-local `review-reviewers`.
    The invocation syntax must match the workflow's harness action.
    Committed workflows track the published release. Its mention prompt can
    still open with an expression; generation's harness-parametrized mention
    test checks that the new prompt names its workflow skill.
    """
    yaml = YAML(typ="safe", pure=True)
    checked = []
    marketplace = json.loads(
        (REPO_ROOT / ".agents/plugins/marketplace.json").read_text()
    )
    codex_skill_roots = [REPO_ROOT / ".agents/skills"] + [
        REPO_ROOT / plugin["source"]["path"] / "skills"
        for plugin in marketplace["plugins"]
    ]

    for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.y*ml")):
        workflow = yaml.load(path.read_text())
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                prompt = step.get("with", {}).get("prompt")
                if not prompt:
                    continue
                first = prompt.strip().split()[0]
                if first.startswith("${{"):
                    continue
                codex = step["uses"].startswith("max-sixty/tend/codex@")
                prefix = "$" if codex else "/"
                assert first.startswith(prefix), (
                    f"{path.name}'s {step['uses']} prompt opens with `{first}`, "
                    f"expected a `{prefix}` skill invocation"
                )
                if codex:
                    skill = first.removeprefix("$")
                    targets = [root / skill for root in codex_skill_roots]
                else:
                    plugin, _, skill = first.lstrip("/").rpartition(":")
                    targets = [
                        REPO_ROOT / "plugins" / plugin / "skills" / skill
                        if plugin
                        else REPO_ROOT / ".claude" / "skills" / skill
                    ]
                assert any((target / "SKILL.md").is_file() for target in targets), (
                    f"{path.name} invokes `{first}`, which is not a skill in "
                    f"{[str(target.relative_to(REPO_ROOT)) for target in targets]}"
                )
                checked.append(skill)

    assert "review-reviewers" in checked, (
        "review-reviewers.yaml stopped naming its skill"
    )


def test_skill_prefixes_match_the_generator() -> None:
    """One mapping from skill name to invocation, asserted across two deliverables.

    The runtime prompt renderer and generator defaults must select the same
    skill invocation syntax for each harness.
    """
    for harness, prefix in prompt.SKILL_PREFIX.items():
        cfg = Config(
            bot_name="bot",
            default_branch="main",
            protected_branches=[],
            harness=harness,
            model="opus",
            effort="",
            setup=[],
            workflows={},
        )
        assert cfg.default_prompt("run-tend") == f"{prefix}run-tend"
    assert set(prompt.SKILL_PREFIX) == KNOWN_HARNESSES


def test_shipped_prompt_skill_tokens_resolve_to_a_bundled_skill() -> None:
    """Neither way of naming the wrong skill fails until a session is running.

    A token that renames or misspells a skill stays well-formed, renders in both
    syntaxes, and opens every shipped session with a load of something that does
    not exist — so resolve the name on disk, as
    `test_every_workflow_prompt_names_a_skill_that_exists` does for the
    generator's half. A token malformed enough to miss the pattern survives
    rendering instead, reaching the model verbatim.
    """
    files = [REPO_ROOT / "shared/system-prompt.md", REPO_ROOT / "codex/agents-tail.md"]

    for path in files:
        text = path.read_text()
        for name in prompt.SKILL_REF.findall(text):
            skill = REPO_ROOT / "plugins/tend-ci-runner/skills" / name / "SKILL.md"
            assert skill.is_file(), (
                f"{path.relative_to(REPO_ROOT)} invokes `{name}`, which is not "
                f"a skill at {skill.relative_to(REPO_ROOT)}"
            )
        for harness in prompt.SKILL_PREFIX:
            rendered = prompt.render(
                text,
                bot_name="bot",
                merge="restricted",
                ci_wait_off=False,
                harness=harness,
            )
            assert "${SKILL" not in rendered, (
                f"{path.relative_to(REPO_ROOT)} has a malformed skill token; "
                "it must read ${SKILL:<lowercase-skill-name>}"
            )


@pytest.mark.parametrize("harness", sorted(KNOWN_HARNESSES))
def test_report_failure_is_told_the_running_version(harness: str) -> None:
    """`report_failure.py` cannot read the pin it is running at.

    `github.action_ref` and `github.action_repository` resolve in a composite
    step's `env:` and not inside its `run:` body, where they expand to the
    empty string rather than failing (actions/runner#2473). So dropping either
    from either harness leaves the outage tracker silently unable to name a
    stale pin as the remedy, with nothing else red.
    """
    action = YAML(typ="safe", pure=True).load(
        (REPO_ROOT / harness / "action.yaml").read_text()
    )
    steps = {step["name"]: step for step in action["runs"]["steps"]}
    env = steps["Report failure"]["env"]

    assert env["TEND_ACTION_REF"] == "${{ github.action_ref }}"
    assert env["TEND_ACTION_REPOSITORY"] == "${{ github.action_repository }}"


def test_run_tend_names_every_pinned_instruction_path() -> None:
    """`run-tend`'s restore list covers every path the restore actually pins.

    The dangerous direction is a pinned path the skill omits: the session reads
    the worktree as the PR's own version, and the "never stage one of these"
    rule doesn't reach it, so a `git add` commits the base content back over
    the PR's edit. Nothing else pairs the two — the restore is code, the rule
    is prose.
    """
    from tend.runtime.shared.event_checkout import INSTRUCTION_PATHSPECS

    pinned = {
        spec.removeprefix(":(glob)**/").removesuffix("/**")
        for spec in INSTRUCTION_PATHSPECS
    }

    skill = (REPO_ROOT / "plugins/tend-ci-runner/skills/run-tend/SKILL.md").read_text()
    heading = "## Instruction paths read as the base version on a PR"
    assert heading in skill, f"{heading!r} was renamed — repoint this test"
    section = skill.split(heading, 1)[1].split("\n## ", 1)[0]

    missing = sorted(
        name
        for name in pinned
        if f"`{name}`" not in section and f"`{name}/`" not in section
    )
    assert not missing, (
        "pinned by event_checkout but absent from the skill's "
        f"list, so a session stages the base version over the PR's: {missing}"
    )


def test_checked_subprocesses_keep_their_stderr() -> None:
    """A `check=True` run never captures stderr.

    `CalledProcessError` reports only the command and its exit code, and its
    captured `stderr` reaches neither the traceback nor `_common.run`'s error
    line, so a capture there discards the one line that says why the command
    failed. Capture `stdout=subprocess.PIPE` alone, or capture both with
    `check=False` and report `stderr` on failure.
    """
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "*.py"],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout.split("\0")
    offenders = []
    for name in filter(None, tracked):
        path = REPO_ROOT / name
        if path.name.startswith("test_") or path.name == "conftest.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(), name)):
            if not isinstance(node, ast.Call):
                continue
            keywords = {
                keyword.arg: ast.unparse(keyword.value) for keyword in node.keywords
            }
            if keywords.get("check") == "True" and (
                keywords.get("capture_output") == "True"
                or keywords.get("stderr") == "subprocess.PIPE"
            ):
                offenders.append(f"{name}:{node.lineno}")

    assert offenders == []
