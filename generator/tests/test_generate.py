"""Smoke tests for workflow generation."""

from __future__ import annotations

import importlib.resources
import json
import re
from pathlib import Path
from textwrap import dedent

import click
import pytest
from click.testing import CliRunner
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
    Config,
    WorkflowConfig,
)
from tend.runtime.shared import ci_failure_report
from tend.workflows import (
    CODEOWNERS_BEGIN,
    CODEOWNERS_END,
    TEND_ENABLED_CONDITION,
    GeneratedWorkflow,
    _deep_merge,
    _render_standard,
    codeowners_config,
    control_plane_block,
    generate_all,
    generate_codex_auth_refresh,
    generate_install_test,
    generate_mention_relay,
    release,
)

from tests import ACTION_VERSION, agent_prompt, without_relay
from tests import _yaml as yaml


def _minimal_config(tmp_path: Path, extra: str = "") -> Path:
    cfg = tmp_path / ".config" / "tend.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(f"bot_name: test-bot\n{extra}")
    return cfg


def _standard(cfg: Config, name: str) -> GeneratedWorkflow:
    return _render_standard(cfg, name, cfg.workflows.get(name, WorkflowConfig()))


def _every_workflow(
    tmp_path: Path,
    harness: str = "codex",
    *,
    repo_owner: str = "",
    extra: str = "",
    workflows: str = "",
    with_install_test: bool = False,
) -> list[GeneratedWorkflow]:
    """Every workflow the generator emits for *harness*: the corpus for the
    invariants that must hold on all of them.

    Each workflow generated only under a config precondition is switched on: a
    watched workflow adds ci-failures, yolo with the review's CI wait off adds
    land, and the Codex harness adds its credential refresher. The result must
    match the fork-guard lists exactly, so a workflow behind a new precondition
    fails here until it is added to the config below and to one of those lists.
    *extra* is top-level config; *workflows* is more entries under `workflows:`.
    """
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            f"harness: {harness}\nmerge: yolo\n{extra}"
            "workflows:\n"
            "  review:\n"
            "    await_ci: false\n"
            "  ci-failures:\n"
            "    watched_workflows: [ci]\n"
            f"{workflows}",
        )
    )
    cfg.repo_owner = repo_owner
    generated = generate_all(cfg, with_install_test=with_install_test)
    expected = set(_GUARDED_WORKFLOWS + _UNGUARDED_WORKFLOWS)
    if harness != "codex":
        expected.discard("tend-codex-auth-refresh.yaml")
    if with_install_test:
        expected.add("tend-install-test.yaml")
    assert sorted(wf.filename for wf in generated) == sorted(expected)
    return generated


@pytest.mark.parametrize("ref", ["main", "0.2", "0.2.9.1", "v0.2.9", "1.².3", ""])
def test_a_ref_that_is_not_a_release_is_unordered(ref: str) -> None:
    """Every non-release ref returns ``None`` rather than raising.

    ``1.².3`` is the one that needs the strict predicate: ``str.isdigit`` is
    true for it and ``int`` is not, so a laxer guard raises inside the failure
    reporter's step, which is already red and still owes the run its row.
    """
    assert release(ref) is None


def test_codeowners_block_is_final_and_idempotent() -> None:
    existing = dedent(f"""\
        *.py @python-team

        {CODEOWNERS_BEGIN}
        /.github/** @old-owner
        /.config/tend.yaml @old-owner
        {CODEOWNERS_END}

        * @fallback
        """)

    updated = codeowners_config(existing, "@alice @bob")

    assert updated == dedent(f"""\
        *.py @python-team


        * @fallback

        {CODEOWNERS_BEGIN}
        /.github/** @alice @bob
        /.config/tend.yaml @alice @bob
        /CODEOWNERS @alice @bob
        /docs/CODEOWNERS @alice @bob
        **/CLAUDE.md @alice @bob
        **/CLAUDE.local.md @alice @bob
        **/AGENTS.md @alice @bob
        **/AGENTS.override.md @alice @bob
        **/.claude @alice @bob
        **/.claude/** @alice @bob
        **/.agents @alice @bob
        **/.agents/** @alice @bob
        {CODEOWNERS_END}
        """)
    assert codeowners_config(updated, "@alice @bob") is None


def test_control_plane_block_requires_independent_owners_on_every_path() -> None:
    content = codeowners_config(None, "@alice @bob")
    assert content is not None
    assert control_plane_block(content, "tend-bot") is not None
    assert (
        control_plane_block(
            content.replace("/.github/** @alice @bob", "/.github/** @alice @tend-bot"),
            "tend-bot",
        )
        is None
    )
    assert (
        control_plane_block(
            content.replace(
                "/.config/tend.yaml @alice @bob", "/.config/tend.yaml @org/team"
            ),
            "tend-bot",
        )
        is None
    )
    assert (
        control_plane_block(
            content.replace("/CODEOWNERS @alice @bob", "/CODEOWNERS"),
            "tend-bot",
        )
        is None
    )


def test_codeowners_rejects_a_malformed_managed_block() -> None:
    with pytest.raises(click.ClickException, match="malformed tend control-plane"):
        codeowners_config(f"{CODEOWNERS_BEGIN}\n/.github/** @owner\n", "@owner")


def test_codeowners_block_is_removed_when_yolo_is_disabled() -> None:
    existing = (
        "*.py @python\n\n"
        f"{CODEOWNERS_BEGIN}\n"
        "/.github/** @security\n"
        "/.config/tend.yaml @security\n"
        "/CODEOWNERS @security\n"
        "/docs/CODEOWNERS @security\n"
        "**/CLAUDE.md @security\n"
        "**/CLAUDE.local.md @security\n"
        "**/AGENTS.md @security\n"
        "**/AGENTS.override.md @security\n"
        "**/.claude @security\n"
        "**/.claude/** @security\n"
        "**/.agents @security\n"
        "**/.agents/** @security\n"
        f"{CODEOWNERS_END}\n"
    )

    assert codeowners_config(existing, None) == "*.py @python\n"


def test_restricted_mode_leaves_an_unmanaged_codeowners_file_byte_stable() -> None:
    assert codeowners_config("*.py @python", None) is None


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_generated_runtime_calls_have_a_pinned_bootstrap(
    tmp_path: Path, harness: str
) -> None:
    for workflow in _every_workflow(tmp_path, harness, with_install_test=True):
        for job in yaml.safe_load(workflow.content)["jobs"].values():
            steps = job.get("steps", [])
            for index, step in enumerate(steps):
                uses = step.get("uses", "")
                needs_runtime = step.get("run", "").startswith("tend runtime ") or (
                    uses.startswith("max-sixty/tend/")
                    and not uses.startswith(
                        (
                            "max-sixty/tend/setup-runtime@",
                            "max-sixty/tend/report-failure@",
                        )
                    )
                )
                if needs_runtime:
                    assert any(
                        earlier.get("uses")
                        == f"max-sixty/tend/setup-runtime@{ACTION_VERSION}"
                        for earlier in steps[:index]
                    ), (workflow.filename, step)


def test_minimal_config_generates_eight_workflows(tmp_path: Path) -> None:
    """ci-failures requires watched_workflows, so minimal config produces eight."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = generate_all(cfg)
    assert len(workflows) == 8
    names = {wf.filename for wf in workflows}
    assert names == {
        "tend-review.yaml",
        "tend-mention.yaml",
        "tend-mention-relay.yaml",
        "tend-triage.yaml",
        "tend-nightly.yaml",
        "tend-weekly.yaml",
        "tend-notifications.yaml",
        "tend-review-runs.yaml",
    }


def test_generated_yaml_is_valid(tmp_path: Path) -> None:
    cfg = Config.load(_minimal_config(tmp_path))
    for wf in generate_all(cfg):
        data = yaml.safe_load(wf.content)
        assert isinstance(data, dict), f"{wf.filename} did not parse as dict"
        assert "name" in data, f"{wf.filename} missing name"
        assert "jobs" in data, f"{wf.filename} missing jobs"


def test_disabled_workflow_not_generated(tmp_path: Path) -> None:
    cfg = Config.load(
        _minimal_config(tmp_path, "workflows:\n  weekly:\n    enabled: false\n")
    )
    workflows = generate_all(cfg)
    names = {wf.filename for wf in workflows}
    assert "tend-weekly.yaml" not in names
    assert len(workflows) == 7


def test_disabling_mention_drops_its_relay(tmp_path: Path) -> None:
    """The relay feeds only tend-mention, so it goes when mention does."""
    cfg = Config.load(
        _minimal_config(tmp_path, "workflows:\n  mention:\n    enabled: false\n")
    )
    names = {wf.filename for wf in generate_all(cfg)}
    assert "tend-mention.yaml" not in names
    assert "tend-mention-relay.yaml" not in names


@pytest.mark.parametrize("merge", ["restricted", "yolo"])
def test_setup_steps_rendered(tmp_path: Path, merge: str) -> None:
    extra = dedent("""\
        setup:
          - uses: ./.github/actions/my-setup
          - run: echo FOO=bar >> $GITHUB_ENV
    """)
    if merge == "yolo":
        extra += "merge: yolo\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    for wf in without_relay(generate_all(cfg)):
        assert "./.github/actions/my-setup" in wf.content, (
            f"{wf.filename} missing uses step"
        )
        assert "echo FOO=bar >> $GITHUB_ENV" in wf.content, (
            f"{wf.filename} missing run step"
        )
        jobs = yaml.safe_load(wf.content)["jobs"]
        checkouts = [
            step
            for job in jobs.values()
            for step in job.get("steps", [])
            if str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        assert checkouts
        if merge == "yolo":
            assert all(
                step["with"]["persist-credentials"] is False for step in checkouts
            )
        else:
            assert all("persist-credentials" not in step["with"] for step in checkouts)


def test_full_history_checkouts_abort_stalled_fetches(tmp_path: Path) -> None:
    """A fetch that stops sending bytes fails fast so checkout's retry runs."""
    cfg = Config.load(_minimal_config(tmp_path))
    for wf in generate_all(cfg):
        jobs = yaml.safe_load(wf.content)["jobs"]
        for job in jobs.values():
            for step in job.get("steps", []):
                if not str(step.get("uses", "")).startswith("actions/checkout@"):
                    continue
                if step.get("with", {}).get("fetch-depth") != 0:
                    continue
                assert step.get("env") == {
                    "GIT_HTTP_LOW_SPEED_LIMIT": "1000",
                    "GIT_HTTP_LOW_SPEED_TIME": "60",
                }, wf.filename


def test_full_history_checkouts_are_blobless(tmp_path: Path) -> None:
    """Full-history checkouts skip historical blobs; commits and trees stay."""
    cfg = Config.load(_minimal_config(tmp_path))
    for wf in generate_all(cfg):
        jobs = yaml.safe_load(wf.content)["jobs"]
        for job in jobs.values():
            for step in job.get("steps", []):
                if not str(step.get("uses", "")).startswith("actions/checkout@"):
                    continue
                if step.get("with", {}).get("fetch-depth") != 0:
                    continue
                assert step["with"].get("filter") == "blob:none", wf.filename


def _eyes_steps(steps: list[dict[str, object]]) -> list[dict[str, object]]:
    """The steps that put the eyes reaction on and take it off, in order."""
    return [s for s in steps if "runtime reaction " in str(s.get("run", ""))]


@pytest.mark.parametrize(("name", "job"), [("review", "review"), ("mention", "handle")])
def test_local_setup_action_keeps_runner_checkout_stable(
    tmp_path: Path, name: str, job: str
) -> None:
    """PR topology is selected only inside the harness's sandbox."""
    extra = "setup:\n  - uses: ./.github/actions/tend-setup\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    steps = yaml.safe_load(_standard(cfg, name).content)["jobs"][job]["steps"]
    checkouts = [
        step
        for step in steps
        if str(step.get("uses", "")).startswith("actions/checkout")
    ]
    assert len(checkouts) == 1
    assert all("gh pr checkout" not in str(step.get("run", "")) for step in steps)
    agent = next(
        step
        for step in steps
        if str(step.get("uses", "")).startswith(
            ("max-sixty/tend/claude@", "max-sixty/tend/codex@")
        )
    )
    assert agent["with"]["checkout_mode"] == name


@pytest.mark.parametrize("harness", ["claude", "codex"])
@pytest.mark.parametrize(
    "extra", ["", "setup:\n  - uses: ./.github/actions/tend-setup\n"]
)
def test_generated_workflows_survive_the_whitespace_hooks(
    tmp_path: Path, extra: str, harness: str
) -> None:
    """Whitespace a consumer's pre-commit rewrites is pure churn in the regen
    diff: the file it commits can never match what `init` emits, and the PR the
    nightly opens over that difference fails its own lint job. Both hooks the
    repo runs are covered — end-of-file-fixer on the last line, and
    trailing-whitespace on every line.

    A prompt is the only consumer-supplied text that lands in a block scalar, so
    the nightly's carries the blank lines that a Jinja `indent()` pads: interior
    ones under `blank=True`, and a leading one even without it. Its last line is
    whitespace-only, which reaches the end-of-file hook rather than this one.
    """
    workflows = _every_workflow(
        tmp_path,
        harness,
        extra=extra,
        workflows='  nightly:\n    prompt: "\\n\\nsweep the repo\\n\\nthen stop\\n\\n   \\n"\n',
        with_install_test=True,
    )
    for wf in workflows:
        assert wf.content.endswith("\n"), f"{wf.filename}: no trailing newline"
        assert not wf.content.endswith("\n\n"), f"{wf.filename}: trailing blank line"
        for n, line in enumerate(wf.content.splitlines(), 1):
            assert line == line.rstrip(), f"{wf.filename}:{n}: trailing whitespace"


def _agent_step_inputs(content: str) -> list[set[str]]:
    """The `with:` keys of each operational agent action in a workflow.

    Structural rather than a substring search over the file, so workflow
    comments naming a config key don't read as the input being threaded.
    """
    data = yaml.safe_load(content)
    return [
        set(step.get("with", {}))
        for job in data["jobs"].values()
        for step in job.get("steps", [])
        if step.get("uses", "").split("@", 1)[0]
        in {"max-sixty/tend/claude", "max-sixty/tend/codex"}
    ]


@pytest.mark.parametrize("harness, model", [("claude", "opus"), ("codex", "gpt-5.5")])
def test_memory_gist_is_an_explicit_agent_input(
    tmp_path: Path,
    harness: str,
    model: str,
) -> None:
    harness_config = (
        f"harness: {harness}\nmodel: {model}\n"
        "workflows:\n  ci-failures:\n    watched_workflows: [ci]\n"
    )
    disabled = Config.load(_minimal_config(tmp_path, harness_config))
    for wf in generate_all(disabled):
        for inputs in _agent_step_inputs(wf.content):
            assert "memory_gist" not in inputs
            assert "memory_gist_id" not in inputs

    enabled = Config.load(
        _minimal_config(tmp_path, harness_config + "memory_gist: true\n")
    )
    agent_workflows = set()
    for wf in generate_all(enabled):
        data = yaml.safe_load(wf.content)
        agent_steps = [
            step
            for job in data["jobs"].values()
            for step in job.get("steps", [])
            if step.get("uses", "").startswith(f"max-sixty/tend/{harness}@")
        ]
        if agent_steps:
            agent_workflows.add(wf.filename)
        else:
            for job in data["jobs"].values():
                for step in job.get("steps", []):
                    assert "memory_gist" not in step.get("with", {})
                    assert "memory_gist_id" not in step.get("with", {})
        for step in agent_steps:
            assert step["with"]["memory_gist"] == "true"
            assert step["with"]["memory_gist_id"] == (
                f"${{{{ secrets.{MEMORY_GIST_SECRET} }}}}"
            )
    assert agent_workflows == {
        "tend-review.yaml",
        "tend-mention.yaml",
        "tend-triage.yaml",
        "tend-nightly.yaml",
        "tend-weekly.yaml",
        "tend-notifications.yaml",
        "tend-review-runs.yaml",
    }


@pytest.mark.parametrize(
    "harness, model, override_harness, override_model",
    [("codex", "gpt-5.5", "claude", "opus"), ("claude", "opus", "codex", "gpt-5.5")],
)
def test_memory_gist_applies_to_mixed_workflow_harnesses(
    tmp_path: Path,
    harness: str,
    model: str,
    override_harness: str,
    override_model: str,
) -> None:
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            dedent(f"""\
            harness: {harness}
            model: {model}
            memory_gist: true
            workflows:
              nightly:
                harness: {override_harness}
                model: {override_model}
        """),
        )
    )
    workflows = {wf.filename: wf.content for wf in generate_all(cfg)}
    assert "memory_gist:" in workflows["tend-nightly.yaml"]
    assert "memory_gist:" in workflows["tend-review.yaml"]


def test_setup_uses_with_parameters_gets_if_guard(tmp_path: Path) -> None:
    """An action setup step keeps its inputs and the no-work guard."""
    extra = dedent("""\
        setup:
          - uses: actions/setup-node@v4
            with:
              node-version-file: .node-version
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    notifications = yaml.safe_load(workflows["tend-notifications.yaml"].content)
    steps = notifications["jobs"]["notifications"]["steps"]
    setup_node = next(s for s in steps if s.get("uses") == "actions/setup-node@v4")
    assert setup_node["with"] == {"node-version-file": ".node-version"}
    assert "if" in setup_node


def test_setup_step_passthrough_fields(tmp_path: Path) -> None:
    """Any GitHub step field (env, name, shell, working-directory, etc.) flows
    through on a structured step, so users don't need `raw` just to pass them.
    """
    extra = dedent("""\
        setup:
          - uses: actions/setup-node@v4
            name: Setup Node
            with:
              node-version-file: .node-version
            env:
              FORCE_COLOR: "1"
          - run: cargo build --release
            name: Build release
            shell: bash
            working-directory: ./crates/core
            env:
              RUSTFLAGS: -D warnings
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    review = workflows["tend-review.yaml"]
    data = yaml.safe_load(review.content)

    steps = data["jobs"]["review"]["steps"]
    node = next(s for s in steps if s.get("uses") == "actions/setup-node@v4")
    assert node["name"] == "Setup Node"
    assert node["with"] == {"node-version-file": ".node-version"}
    assert node["env"] == {"FORCE_COLOR": "1"}

    build = next(s for s in steps if s.get("run") == "cargo build --release")
    assert build["name"] == "Build release"
    assert build["shell"] == "bash"
    assert build["working-directory"] == "./crates/core"
    assert build["env"] == {"RUSTFLAGS": "-D warnings"}


def test_setup_step_long_expression_stays_on_one_line(tmp_path: Path) -> None:
    """A gated secret's expression can run past any fold width. Folded, it
    would break with a trailing space and read differently from the config."""
    events = " || ".join(f"github.event_name == 'event_{i}'" for i in range(12))
    expression = f"${{{{ ({events}) && secrets.MY_TOKEN || '' }}}}"
    extra = dedent(f"""\
        setup:
          - run: echo "MY_TOKEN=$MY_TOKEN" >> "$GITHUB_ENV"
            env:
              MY_TOKEN: "{expression}"
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    for wf in without_relay(generate_all(cfg)):
        assert f"MY_TOKEN: {expression}\n" in wf.content, wf.filename


@pytest.mark.parametrize(
    "condition",
    ["runner.os == 'Linux'", "${{ runner.os == 'Linux' }}"],
)
def test_setup_step_user_if_narrows_notifications_guard(
    tmp_path: Path, condition: str
) -> None:
    extra = dedent(f"""\
        setup:
          - run: ./flaky.sh
            if: "{condition}"
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}

    notifications = workflows["tend-notifications.yaml"]
    data = yaml.safe_load(notifications.content)
    step = next(
        s
        for s in data["jobs"]["notifications"]["steps"]
        if s.get("run") == "./flaky.sh"
    )
    assert step["if"] == (
        "(steps.check.outputs.count != '0' || "
        "steps.check.outputs.conflict_count != '0' || "
        "github.event_name == 'workflow_dispatch') && (runner.os == 'Linux')"
    )


def test_setup_step_passes_through_other_fields(tmp_path: Path) -> None:
    """Step keys Tend doesn't interpret reach the rendered step unchanged, so a
    field GitHub adds (here `background`) works without a Tend release."""
    extra = dedent("""\
        setup:
          - run: ./install-browsers.sh
            background: true
            name: Install browsers
            id: browsers
          - wait: browsers
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-triage.yaml"].content)
    steps = [
        s
        for job in data["jobs"].values()
        for s in job.get("steps", [])
        if s.get("run") == "./install-browsers.sh"
    ]
    assert steps
    assert all(s["background"] is True for s in steps)
    assert list(steps[0]) == ["run", "name", "id", "background"]
    triage_steps = [s for job in data["jobs"].values() for s in job.get("steps", [])]
    assert {"wait": "browsers"} in triage_steps


def test_setup_wait_step_stays_ungated_in_guarded_workflows(tmp_path: Path) -> None:
    """GitHub rejects `if:` on `wait` steps, so the notifications and land
    guards gate only the steps that do work."""
    extra = dedent("""\
        merge: yolo
        workflows:
          review:
            await_ci: false
        setup:
          - run: ./install-browsers.sh
            background: true
            id: browsers
          - wait: browsers
          - parallel:
              - run: ./build-a.sh
              - run: ./build-b.sh
                if: ${{ runner.os == 'Linux' }}
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    for filename in ("tend-notifications.yaml", "tend-land.yaml"):
        data = yaml.safe_load(workflows[filename].content)
        steps = [s for job in data["jobs"].values() for s in job.get("steps", [])]
        assert {"wait": "browsers"} in steps, filename
        background = [s for s in steps if s.get("run") == "./install-browsers.sh"]
        assert background and all("if" in s for s in background), filename
        # GitHub rejects `if:` on a `parallel` group; its steps carry the guard.
        groups = [s for s in steps if "parallel" in s]
        assert groups and all("if" not in g for g in groups), filename
        for group in groups:
            build_a, build_b = group["parallel"]
            guard = build_a["if"]
            assert build_b["if"] == f"({guard}) && (runner.os == 'Linux')", filename


def test_empty_setup_no_blank_lines(tmp_path: Path) -> None:
    cfg = Config.load(_minimal_config(tmp_path))
    for wf in generate_all(cfg):
        assert "\n\n\n" not in wf.content, f"{wf.filename} has triple blank lines"


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_workflows_read_only_the_operational_secrets(
    tmp_path: Path, harness: str
) -> None:
    """Every stored secret a workflow reads is one `tend check` verifies.

    The names are fixed constants shared by the templates and the checks, so
    the failure this guards is a template naming a secret that nothing
    provisions — which surfaces only as an empty token at run time. The set
    is per harness because the checks are: `check_claude_auth` verifies the
    Claude pair and `check_codex_auth` the API/subscription set, so a Claude workflow
    reading `secrets.OPENAI_API_KEY` is unprovisioned as surely as one
    reading a name nothing defines. `secrets.GITHUB_TOKEN` is
    workflow-scoped rather than stored, so it is outside the set."""
    verified = {BOT_TOKEN_SECRET} | (
        {CLAUDE_TOKEN_SECRET, ANTHROPIC_API_KEY_SECRET}
        if harness == "claude"
        else {
            OPENAI_KEY_SECRET,
            CODEX_AUTH_SECRET,
            CODEX_REFRESH_AUTH_SECRET,
            CODEX_REFRESH_PAT_SECRET,
        }
    )
    cfg = Config.load(_minimal_config(tmp_path, f"harness: {harness}\n"))
    for wf in generate_all(cfg):
        read = set(re.findall(r"secrets\.([A-Za-z0-9_]+)", wf.content))
        assert read - {"GITHUB_TOKEN"} <= verified, (
            f"{wf.filename} reads a secret the {harness} harness does not "
            f"provision: {sorted(read - {'GITHUB_TOKEN'} - verified)}"
        )
        if wf.filename not in {
            "tend-codex-auth-refresh.yaml",
            "tend-mention-relay.yaml",
        }:
            assert BOT_TOKEN_SECRET in read, f"{wf.filename} missing the bot token"


def test_claude_workflows_emit_both_auth_inputs(tmp_path: Path) -> None:
    """Claude agent step references both OAuth token and API key secrets."""
    cfg = Config.load(_minimal_config(tmp_path))
    for wf in without_relay(generate_all(cfg)):
        assert (
            "claude_code_oauth_token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}"
            in wf.content
        ), f"{wf.filename} missing claude_code_oauth_token input"
        assert "anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}" in wf.content, (
            f"{wf.filename} missing anthropic_api_key input"
        )
        assert "openai_api_key" not in wf.content, (
            f"{wf.filename} should not reference openai_api_key under claude"
        )


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_operational_secrets_imply_environment(tmp_path: Path, harness: str) -> None:
    """A job names the environment exactly when it reads an operational secret.

    The environment's deployment branch policy is what keeps a pushed workflow
    from reading the secrets out of its own run, so a secret-bearing job that
    forgets to name it reopens that hole. The converse matters too: a job
    holding no secret (mention's relay) must not name it, or it loses the refs
    the policy excludes for nothing — and for the relay those refs are the
    whole point. `secrets.GITHUB_TOKEN` is workflow-scoped, not stored, so it
    doesn't count. install-test is included: it runs on `pull_request`, whose
    merge ref the policy refuses, so it may neither read a secret nor name
    the environment. The Codex refresher's `refresh` job reads its credentials
    from the separate refresh environment instead. The corpus is every
    workflow (`_every_workflow`): a workflow the generator skips under this
    config is one this invariant silently stops covering."""

    def _strings(x: object) -> list[str]:
        if isinstance(x, str):
            return [x]
        if isinstance(x, dict):
            return [s for v in x.values() for s in _strings(v)]
        if isinstance(x, list):
            return [s for v in x for s in _strings(v)]
        return []

    generated = _every_workflow(tmp_path, harness, with_install_test=True)
    for wf in generated:
        data = yaml.safe_load(wf.content)
        for job_name, job in data["jobs"].items():
            reads_secret = any(
                ref != "secrets.GITHUB_TOKEN"
                for s in _strings(job)
                for ref in re.findall(r"secrets\.[A-Za-z0-9_]+", s)
            )
            # `deployment: false` is part of the asserted shape, not just the
            # name: dropping it leaves the gate working and costs only a
            # deployment record per run, which GitHub posts as a "<bot>
            # deployed to tend" line on every PR the run belongs to. Nothing
            # else would fail, so this is where it gets caught.
            environment = (
                CODEX_REFRESH_ENVIRONMENT
                if (wf.filename, job_name)
                == ("tend-codex-auth-refresh.yaml", "refresh")
                else "tend"
            )
            names_environment = job.get("environment") == {
                "name": environment,
                "deployment": False,
            }
            assert names_environment == reads_secret, f"{wf.filename}:{job_name} " + (
                "reads an operational secret without naming the environment "
                f"as `{{name: {environment}, deployment: false}}`"
                if reads_secret
                else "names the environment but holds no secret"
            )


def test_custom_prompt(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          triage:
            prompt: "Custom triage: {issue_number}"
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    triage = workflows["tend-triage.yaml"]
    assert "Custom triage:" in triage.content


# Every workflow that takes a configurable `prompt:`, and the GitHub Actions
# expression its placeholder resolves to. `mention` is the one omission: it
# composes its prompt from the triggering event, and `Config.load` refuses an
# override rather than accepting a key that renders nowhere.
_PROMPT_WORKFLOWS = {
    "review": ("{pr_number}", "${{ github.event.pull_request.number }}"),
    "triage": ("{issue_number}", "${{ matrix.issue }}"),
    "nightly": ("", ""),
    "weekly": ("", ""),
    "review-runs": ("", ""),
    "notifications": ("", ""),
}


def test_prompt_workflow_matrix_covers_every_generator() -> None:
    """Only mention composes its prompt entirely from the triggering event."""
    assert set(_PROMPT_WORKFLOWS) == set(STANDARD_WORKFLOWS) - {"mention"}


def test_mention_rejects_a_prompt_override(tmp_path: Path) -> None:
    """`mention` renders no consumer prompt, so accepting the key would drop it
    silently — the config's own docs promise otherwise."""
    extra = 'workflows:\n  mention:\n    prompt: "do something else"\n'
    with pytest.raises(click.ClickException, match="mention composes its prompt"):
        Config.load(_minimal_config(tmp_path, extra))


def test_non_string_prompt_is_rejected(tmp_path: Path) -> None:
    """Every other config field is type-checked; a bare `AttributeError`
    traceback out of the renderer is not a usable error message."""
    extra = "workflows:\n  triage:\n    prompt: 42\n"
    with pytest.raises(click.ClickException, match="prompt must be a string"):
        Config.load(_minimal_config(tmp_path, extra))


@pytest.mark.parametrize(
    ("extra", "told"),
    [
        ("", False),
        ("workflows:\n  review:\n    await_ci: true\n", False),
        ("workflows:\n  review:\n    await_ci: false\n", True),
        ("workflows:\n  review:\n    enabled: false\n    await_ci: false\n", False),
        # A custom review prompt doesn't change who is told.
        (
            (
                "merge: yolo\nworkflows:\n  review:\n"
                '    await_ci: false\n    prompt: "/my-review {pr_number}"\n'
                "  ci-failures:\n    watched_workflows: [ci]\n"
            ),
            True,
        ),
    ],
)
def test_every_session_is_told_when_the_ci_wait_is_off(
    tmp_path: Path, extra: str, told: bool
) -> None:
    """Any session can push to a PR, so the fact reaches every agent step, by
    the action input that puts it in the system prompt."""
    cfg = Config.load(_minimal_config(tmp_path, extra))
    agent_steps = [
        step
        for wf in generate_all(cfg)
        for job in yaml.safe_load(wf.content)["jobs"].values()
        for step in job.get("steps", [])
        if str(step.get("uses", "")).startswith("max-sixty/tend/claude@")
    ]
    assert agent_steps
    assert all(
        (step["with"].get("await_ci") == "false") is told for step in agent_steps
    )


_WATCHED = "  ci-failures:\n    watched_workflows: [ci, lint]\n"


@pytest.mark.parametrize(
    ("extra", "lands"),
    [
        (f"merge: yolo\nworkflows:\n{_WATCHED}", False),
        (f"merge: yolo\nworkflows:\n  review:\n    await_ci: true\n{_WATCHED}", False),
        (f"workflows:\n  review:\n    await_ci: false\n{_WATCHED}", False),
        (
            (
                "merge: yolo\nworkflows:\n  review:\n    enabled: false\n"
                f"    await_ci: false\n{_WATCHED}"
            ),
            False,
        ),
        (f"merge: yolo\nworkflows:\n  review:\n    await_ci: false\n{_WATCHED}", True),
    ],
)
def test_tend_land_exists_where_a_review_leaves_landing_to_it(
    tmp_path: Path, extra: str, lands: bool
) -> None:
    """Only a yolo review with its CI wait off ends before CI and records the
    head; everywhere else a review or a maintainer lands, and tend-land would
    find no record to act on."""
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    assert ("tend-land.yaml" in workflows) is lands


def _land_prompts(content: str) -> dict[str, str]:
    """Each agent job's prompt in tend-land, by job."""
    jobs = yaml.safe_load(content)["jobs"]
    return {
        name: step["with"]["prompt"]
        for name, job in jobs.items()
        for step in job["steps"]
        if "prompt" in step.get("with", {})
    }


def test_tend_land_wakes_on_whatever_its_gate_reads(tmp_path: Path) -> None:
    """The check waits on every check on the commit, so anything that can
    finish one wakes it: every workflow but Tend's own, a commit status, and
    another app's check suite. A gate wider than its wake-up strands a
    recorded head whose last check comes from outside it."""
    extra = "merge: yolo\nworkflows:\n  review:\n    await_ci: false\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    land = {wf.filename: wf for wf in generate_all(cfg)}["tend-land.yaml"]
    data = yaml.safe_load(land.content)

    assert data["on"]["workflow_run"] == {
        "workflows": ["**", "!tend-*"],
        "types": ["completed"],
    }
    assert "status" in data["on"]
    assert data["on"]["check_suite"] == {"types": ["completed"]}
    check = data["jobs"]["check"]
    # Near-free wake-up: events that can't land or repair anything are
    # filtered before a runner is allocated, and one check runs per commit.
    for skipped in (
        "github.event.state != 'pending'",
        "github.event.context != 'tend/land/repair'",
        "github.event.workflow_run.pull_requests[0] != null",
        "github.event.check_suite.pull_requests[0] != null",
    ):
        assert skipped in check["if"]
    assert check["concurrency"]["cancel-in-progress"] is False
    assert "head_sha" in check["concurrency"]["group"]
    assert check["steps"][-1]["uses"] == f"max-sixty/tend/land@{ACTION_VERSION}"
    assert check["permissions"] == {"contents": "read"}
    # A fork's PR run lists no PR, so a run from another repository passes;
    # only a run in this one with no PR behind it is skipped.
    assert (
        "github.event.workflow_run.head_repository.full_name != github.repository"
        in check["if"]
    )


def test_tend_lands_check_reads_outputs_the_action_and_script_produce(
    tmp_path: Path,
) -> None:
    """The workflow reads the check's outputs through the composite action,
    which maps the ones `land_pr.py check` writes (`test_land_pr.py` pins
    those); a name either drops leaves both sessions unstarted with every
    check green."""
    extra = "merge: yolo\nworkflows:\n  review:\n    await_ci: false\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    land = {wf.filename: wf for wf in generate_all(cfg)}["tend-land.yaml"]
    read = set(re.findall(r"steps\.check\.outputs\.(\w+)", land.content))
    repo = Path(__file__).resolve().parents[2]
    action = yaml.safe_load((repo / "land" / "action.yaml").read_text())
    assert read == set(action["outputs"]) == {"land_prs", "red_prs"}
    for name in action["outputs"]:
        assert action["outputs"][name]["value"] == (
            f"${{{{ steps.check.outputs.{name} }}}}"
        )


def test_tend_land_starts_a_session_per_pr_in_the_reviews_group(
    tmp_path: Path,
) -> None:
    """Every PR the check names gets its own session, named for the PR so
    ownership lookups find it, and queued in the review's group for that PR
    so it never runs beside a review of the same PR."""
    extra = "merge: yolo\nworkflows:\n  review:\n    await_ci: false\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    generated = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(generated["tend-land.yaml"].content)
    review = yaml.safe_load(generated["tend-review.yaml"].content)

    review_group = review["jobs"]["review"]["concurrency"]["group"]
    assert review_group.startswith("${{ github.workflow }}-")
    for job, output in (("land", "land_prs"), ("repair", "red_prs")):
        spec = data["jobs"][job]
        assert spec["strategy"]["matrix"]["pr"] == (
            f"${{{{ fromJSON(needs.check.outputs.{output}) }}}}"
        )
        assert spec["name"] == f"{job} #${{{{ matrix.pr }}}}"
        assert spec["concurrency"] == {
            "group": "tend-review-${{ matrix.pr }}",
            "queue": "max",
            "cancel-in-progress": False,
        }
    # A session queued behind one that already moved the head ends before
    # `setup:` or the agent costs anything. The outage report runs only on a
    # failure, including one that left `current` unset.
    for job in ("land", "repair"):
        steps = data["jobs"][job]["steps"]
        assert steps[0]["uses"] == f"max-sixty/tend/setup-runtime@{ACTION_VERSION}"
        assert steps[1]["id"] == "current"
        assert all(
            step.get("if") == "steps.current.outputs.current == 'true'"
            or "steps.current.outputs.current == 'true'" in str(step.get("if"))
            for step in steps[2:]
            if not step.get("uses", "").startswith("max-sixty/tend/report-failure@")
        )
    prompts = _land_prompts(generated["tend-land.yaml"].content)
    assert prompts["land"].startswith("/tend-ci-runner:merge-pr ${{ matrix.pr }}")
    assert prompts["repair"].startswith("/tend-ci-runner:continue-pr ${{ matrix.pr }}")


def test_tend_lands_sessions_run_on_the_reviews_harness(tmp_path: Path) -> None:
    """Landing and repair continue the review, and the install provisions
    credentials for the harnesses its enabled workflows use, not for the
    top-level one."""
    extra = (
        "merge: yolo\nworkflows:\n  review:\n    await_ci: false\n"
        "    harness: codex\n"
        "  ci-failures:\n    enabled: false\n    watched_workflows: [ci]\n"
    )
    cfg = Config.load(_minimal_config(tmp_path, extra))
    land = {wf.filename: wf for wf in generate_all(cfg)}["tend-land.yaml"]
    assert f"max-sixty/tend/codex@{ACTION_VERSION}" in land.content
    assert "max-sixty/tend/claude@" not in land.content
    prompts = _land_prompts(land.content)
    assert prompts["land"].startswith("$merge-pr ")
    assert prompts["repair"].startswith("$continue-pr ")


@pytest.mark.parametrize(
    ("extra", "match"),
    [
        ("workflows:\n  review:\n    await_ci: no\n", "must be true or false"),
        ("workflows:\n  mention:\n    await_ci: false\n", "only the review"),
    ],
)
def test_await_ci_is_a_review_boolean(tmp_path: Path, extra: str, match: str) -> None:
    with pytest.raises(click.ClickException, match=match):
        Config.load(_minimal_config(tmp_path, extra))


@pytest.mark.parametrize(
    "workflow,placeholder,expression",
    [(name, *pair) for name, pair in sorted(_PROMPT_WORKFLOWS.items())],
)
@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_multi_line_prompt_generates_parseable_yaml(
    tmp_path: Path, workflow: str, placeholder: str, expression: str, harness: str
) -> None:
    """A prompt spanning lines is a documented knob, and `init` never parses what
    it writes — so nothing but this catches a prompt shape that can only hold
    one line. Three shapes could not: review's was a `format('...')` expression,
    where a newline ended the GitHub Actions string literal; another was a
    block scalar a template indented by hand, which only indented the first
    line; and the shared block-scalar macro itself let YAML infer the block's
    indent from the first line, so an indented first line made every later line
    look like the end of the scalar. Each wrote a file GitHub rejects from a
    config that is valid YAML in the consumer's hands, and the consumer found out
    from GitHub.

    The braces double as a check that nothing escapes them any more: they are
    the consumer's text, and only the workflow's own placeholder is substituted,
    to the one expression that names this workflow's event.
    """
    body = f"  Do the thing for {placeholder}.\n\nSkip files matching {{generated}}.\n"
    extra = (
        f"harness: {harness}\nworkflows:\n  {workflow}:\n"
        f"    prompt: {json.dumps(body)}\n"
    )
    content = {
        wf.filename: wf.content
        for wf in generate_all(Config.load(_minimal_config(tmp_path, extra)))
    }[f"tend-{workflow}.yaml"]
    prompt = agent_prompt(content)
    assert prompt.startswith("  "), "the consumer's own leading indent was eaten"
    assert "Skip files matching {generated}." in prompt
    assert "{{generated}}" not in prompt
    assert "format(" not in prompt
    if placeholder:
        assert placeholder not in prompt, f"{placeholder} was not substituted"
        assert expression in prompt, f"{placeholder} resolved to the wrong event"
    else:
        assert "${{ github.event." not in prompt


def test_multi_line_prompt_survives_the_override_round_trip(tmp_path: Path) -> None:
    """A workflow carrying `workflow_extra`/`jobs` overrides is re-serialised by
    ruamel rather than emitted by the template, so the block scalar is written a
    second time by different code. The regtest for that path uses the one-line
    default prompt, which cannot show an indent bug.
    """
    body = "  Review it.\n\nBe brief.\n"
    extra = (
        "workflows:\n  review:\n"
        f"    prompt: {json.dumps(body)}\n"
        "    jobs:\n      review:\n        timeout-minutes: 240\n"
    )
    workflows = {
        wf.filename: wf.content
        for wf in generate_all(Config.load(_minimal_config(tmp_path, extra)))
    }
    assert "timeout-minutes: 240" in workflows["tend-review.yaml"], "overrides skipped"
    assert agent_prompt(workflows["tend-review.yaml"]) == body


@pytest.mark.parametrize("blank", ["", '""', '"   \\n  \\n"'])
def test_blank_prompt_is_rejected(tmp_path: Path, blank: str) -> None:
    """The three blank shapes don't fail alike, which is why the config refuses
    all three rather than leaving it to what happens next. A whitespace-only
    value is truthy, so it beats the default and leaves the agent step with no
    instructions — the Claude action fails on the empty input, the Codex action
    runs `codex exec` with it. `""` and a bare `prompt:` are falsy and reach the
    default instead, silently ignoring what the consumer wrote.
    """
    extra = f"workflows:\n  triage:\n    prompt: {blank}\n"
    with pytest.raises(click.ClickException, match="prompt is blank"):
        Config.load(_minimal_config(tmp_path, extra))


def test_watched_workflows(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          ci-failures:
            watched_workflows: ["build", "test", "lint"]
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    report = workflows["tend-ci-failures.yaml"]
    assert '"build"' in report.content
    assert '"test"' in report.content
    assert '"lint"' in report.content
    assert 'branches: ["main"]' in report.content


def test_ci_failures_custom_branches(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          ci-failures:
            watched_workflows: ["ci"]
            branches: ["main", "release"]
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    report = workflows["tend-ci-failures.yaml"]
    assert 'branches: ["main", "release"]' in report.content


def test_ci_failures_admits_exactly_the_reports_verdicts(tmp_path: Path) -> None:
    """The job's `if:` and the report script turn away the same conclusions.

    A conclusion the `if:` admits but the script doesn't count would never
    supersede an older run; one the script counts but the `if:` skips would
    never reach it.
    """
    cfg = Config.load(_minimal_config(tmp_path, _extra_for("ci-failures")))
    generated = next(
        wf for wf in generate_all(cfg) if wf.filename == "tend-ci-failures.yaml"
    )
    condition = yaml.safe_load(generated.content)["jobs"]["report"]["if"]
    refused = re.findall(
        r"github\.event\.workflow_run\.conclusion != '(\w+)'", condition
    )
    assert refused == list(ci_failure_report.NOT_VERDICTS)
    # A run with no conclusion yet is no verdict either.
    assert "&& github.event.workflow_run.conclusion &&" in condition
    assert "conclusion ==" not in condition
    assert condition.startswith(f"{TEND_ENABLED_CONDITION} && ")


def test_ci_failures_skips_fork_runs(tmp_path: Path) -> None:
    """A fork PR from the fork's own `main` reports `head_branch: main`.

    It passes the `workflow_run` branch filter, so only the head repository
    tells it from this repository's `main`; without the check it would file and
    close this lane's report, from a run the fork's author controls.
    """
    cfg = Config.load(_minimal_config(tmp_path, _extra_for("ci-failures")))
    cfg.repo_owner = "test-owner"
    generated = next(
        wf for wf in generate_all(cfg) if wf.filename == "tend-ci-failures.yaml"
    )
    condition = yaml.safe_load(generated.content)["jobs"]["report"]["if"]
    clauses = [clause.strip() for clause in condition.split(" && ")]
    assert (
        "github.event.workflow_run.head_repository.full_name == github.repository"
        in clauses
    )


def test_ci_failures_serializes_per_lane(tmp_path: Path) -> None:
    """One writer per report, which is one lane: workflow, event and branch.

    Two writers on one lane could each find no open report and file two. The
    watched workflow and the run's event are lanes of their own, since each has
    its own report: a scheduled suite can fail on tests push CI never runs.
    """
    extra = dedent("""\
        workflows:
          ci-failures:
            watched_workflows: ["ci", "publish-site"]
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    doc = yaml.safe_load(workflows["tend-ci-failures.yaml"].content)
    job = doc["jobs"]["report"]

    assert job["concurrency"]["group"] == (
        "${{ github.workflow }}-${{ github.event.workflow_run.name }}"
        "-${{ github.event.workflow_run.event }}"
        "-${{ github.event.workflow_run.head_branch }}"
    )
    # Cancelling a writer midway can leave a report filed and its row unposted.
    assert job["concurrency"]["cancel-in-progress"] is False
    # Job-level, not workflow-level: the `if` skips the cancelled runs that make
    # up most completions on a busy branch, and a skipped job never enters the
    # group, so it never replaces a pending verdict.
    assert "concurrency" not in doc
    # The bot token makes a new report trigger the normal issues workflow.
    [step] = [s for s in job["steps"] if "GH_TOKEN" in s.get("env", {})]
    assert step["env"]["GH_TOKEN"] == "${{ secrets." + BOT_TOKEN_SECRET + " }}"
    assert job["environment"] == {"name": "tend", "deployment": False}
    assert job["permissions"] == {}


@pytest.mark.parametrize("triage", [True, False])
def test_ci_failures_reporting_is_independent_of_triage(
    tmp_path: Path, triage: bool
) -> None:
    """Report creation uses issue events; it never dispatches a workflow."""
    extra = _extra_for("ci-failures") + ("" if triage else "  triage: false\n")
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    job = yaml.safe_load(workflows["tend-ci-failures.yaml"].content)["jobs"]["report"]
    [step] = [s for s in job["steps"] if "GH_TOKEN" in s.get("env", {})]
    assert "TRIAGE_WORKFLOW" not in step["env"]
    assert "/dispatches" not in step["run"]
    assert ("tend-triage.yaml" in workflows) == triage


@pytest.mark.parametrize("limit", [None, 1, 10, 256])
def test_triage_gives_each_issue_a_group_and_limits_batch_jobs(
    tmp_path: Path, limit
) -> None:
    extra = (
        "" if limit is None else f"workflows:\n  triage:\n    max_parallel: {limit}\n"
    )
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    doc = yaml.safe_load(workflows["tend-triage.yaml"].content)
    job = doc["jobs"]["triage"]
    # An issue runs once at a time, whichever run started it; no run waits on another.
    assert "concurrency" not in doc
    assert job["concurrency"] == {
        "group": "tend-thread-${{ matrix.issue }}",
        "cancel-in-progress": False,
    }
    assert job["strategy"] == {
        "fail-fast": False,
        "max-parallel": limit or 5,
        "matrix": {"issue": "${{ fromJSON(needs.select.outputs.issues) }}"},
    }
    select = doc["jobs"]["select"]
    assert (
        select["steps"][0]["uses"] == f"max-sixty/tend/setup-runtime@{ACTION_VERSION}"
    )
    assert select["steps"][-1]["run"].strip() == ("tend runtime triage-batch select")
    assert job["needs"] == "select"
    assert job["if"] == "needs.select.outputs.issues != '[]'"
    assert job["env"]["TEND_ISSUE_NUMBER"] == "${{ matrix.issue }}"
    assert job["name"] == "triage #${{ matrix.issue }}"
    assert set(doc["jobs"]) == {"select", "triage"}
    assert doc["on"]["issues"]["types"] == ["opened", "reopened"]
    assert set(doc["on"]["workflow_dispatch"]["inputs"]) == {"issues"}
    # This wire format names ownership before matrix jobs exist.
    assert doc["run-name"] == (
        "triage ${{ inputs.issues || format('[{0}]', github.event.issue.number) }}"
    )


@pytest.mark.parametrize("value", ["0", "-1", "257", "true", "1.5", "null", "'5'"])
def test_triage_rejects_invalid_parallel_limit(tmp_path: Path, value: str) -> None:
    path = _minimal_config(
        tmp_path, f"workflows:\n  triage:\n    max_parallel: {value}\n"
    )
    with pytest.raises(click.ClickException, match="max_parallel must be an integer"):
        Config.load(path)


def test_parallel_limit_is_only_a_triage_option(tmp_path: Path) -> None:
    path = _minimal_config(tmp_path, "workflows:\n  review:\n    max_parallel: 5\n")
    with pytest.raises(click.ClickException, match="only supported for triage"):
        Config.load(path)


def test_cli_init_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _minimal_config(tmp_path, "setup:\n  - run: echo setup\n")
    workflow_dir = tmp_path / ".github" / "workflows"
    workflow_dir.mkdir(parents=True)
    (workflow_dir / "tend-review.yaml").write_text("existing workflow\n")
    monkeypatch.chdir(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    runner = CliRunner()
    result = runner.invoke(main, ["init", "--dry-run"])
    assert result.exit_code == 0
    assert "tend-review.yaml" in result.output
    assert "echo setup" in result.output
    assert {
        path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()
    } == before


@pytest.mark.parametrize(
    "args",
    [
        ["init"],
        ["init", "--dry-run"],
        ["check"],
        ["init", "--config", ".config/tend.toml"],
    ],
)
def test_cli_refuses_toml_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    config_dir = tmp_path / ".config"
    config_dir.mkdir()
    legacy = config_dir / "tend.toml"
    legacy.write_text('bot_name = "test-bot"\n')
    if "--config" in args:
        (config_dir / "tend.yaml").write_text("bot_name: existing-bot\n")
    workflow_dir = tmp_path / ".github" / "workflows"
    workflow_dir.mkdir(parents=True)
    (workflow_dir / "tend-review.yaml").write_text("existing workflow\n")
    monkeypatch.chdir(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    result = CliRunner().invoke(main, args)
    assert result.exit_code != 0
    assert "Unsupported config format" in result.output
    assert "YAML" in result.output
    assert {
        path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()
    } == before


def test_cli_init_writes_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _minimal_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(main, ["init"])
    assert result.exit_code == 0
    assert "Generated 8 workflow files" in result.output
    wf_dir = tmp_path / ".github" / "workflows"
    assert wf_dir.exists()
    assert len(list(wf_dir.glob("tend-*.yaml"))) == 8


def test_review_delegates_pr_topology_to_the_sandbox(tmp_path: Path) -> None:
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    steps = data["jobs"]["review"]["steps"]
    assert (
        sum(str(s.get("uses", "")).startswith("actions/checkout@") for s in steps) == 1
    )
    assert all(s.get("id") != "pr_ref" for s in steps)
    agent = next(
        s
        for s in steps
        if str(s.get("uses", "")).startswith(
            ("max-sixty/tend/claude@", "max-sixty/tend/codex@")
        )
    )
    assert agent["with"]["checkout_mode"] == "review"
    assert agent["with"]["base_branch"] == "${{ github.event.pull_request.base.ref }}"


def test_setup_runs_on_stable_base_tree_in_review(tmp_path: Path) -> None:
    extra = "setup:\n  - uses: ./.github/actions/my-setup\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    steps = data["jobs"]["review"]["steps"]

    base_idx = next(
        i
        for i, s in enumerate(steps)
        if str(s.get("uses", "")).startswith("actions/checkout@")
    )
    setup_idx = next(
        i for i, s in enumerate(steps) if s.get("uses") == "./.github/actions/my-setup"
    )
    agent_idx = next(
        i
        for i, s in enumerate(steps)
        if str(s.get("uses", "")).startswith(
            ("max-sixty/tend/claude@", "max-sixty/tend/codex@")
        )
    )

    assert base_idx < setup_idx < agent_idx
    assert (
        sum(str(s.get("uses", "")).startswith("actions/checkout@") for s in steps) == 1
    )
    assert "ref" not in steps[base_idx].get("with", {}), (
        "the pre-setup checkout must take the event's base ref, not a fork ref"
    )


def test_review_without_setup_checks_out_once(tmp_path: Path) -> None:
    """The one runner checkout is always the trusted base tree."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    steps = data["jobs"]["review"]["steps"]

    checkouts = [
        s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkouts) == 1
    assert "ref" not in checkouts[0]["with"]
    assert "clean" not in checkouts[0]["with"]


def test_review_preserves_pending_events_without_an_examined_status(
    tmp_path: Path,
) -> None:
    """Every event waits for the current session, including ready-for-review."""
    extra = "setup:\n  - run: npm ci\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    content = workflows["tend-review.yaml"].content
    data = yaml.safe_load(content)
    job = data["jobs"]["review"]

    assert job["concurrency"]["cancel-in-progress"] is False
    assert job["concurrency"]["queue"] == "max"
    assert "must set\n      # `queue: null`" in content
    assert all(step.get("id") != "gate" for step in job["steps"])
    assert "steps.gate" not in content
    assert "tend-review/" not in content


def test_issue_and_pr_acknowledged_with_eyes(tmp_path: Path) -> None:
    """An issue or PR the bot takes up carries an eyes reaction before the agent
    boots: the session takes minutes to reach its first comment, and until then
    the author has nothing telling them the bot picked the event up.

    So the reaction goes on wherever a session starts, not only on the first
    one — a push mid-review that boots its own session earns its own eyes.
    """
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}

    triage = yaml.safe_load(workflows["tend-triage.yaml"].content)
    react = _eyes_steps(triage["jobs"]["triage"]["steps"])[0]
    assert react["env"]["TARGET"] == ("issues/${{ matrix.issue }}")
    assert "if" not in react

    review = yaml.safe_load(workflows["tend-review.yaml"].content)
    react = _eyes_steps(review["jobs"]["review"]["steps"])[0]
    assert react["env"]["TARGET"] == "issues/${{ github.event.pull_request.number }}"
    # Every review run boots a session, so each one gets a reaction.
    assert "if" not in react


@pytest.mark.parametrize(
    ("name", "job"),
    [("triage", "triage"), ("review", "review"), ("mention", "handle")],
)
def test_eyes_come_off_when_the_session_ends(
    tmp_path: Path, name: str, job: str
) -> None:
    """👀 means a session is working on this right now, so every workflow that
    puts it on takes it off again — under `always()`, so a failed or cancelled
    run doesn't strand it.

    Both halves live in the *same* job, which is what makes `always()` mean
    anything: a job cancelled while still queued never allocates a runner, so
    none of its steps execute — `always()` governs execution within a job that
    started. React in one job and unreact in another and every route where the
    second job never starts leaves the eyes on with no session behind them.
    For jobs with the default one-pending-run queue, `cancel-in-progress: false`
    doesn't close that: it holds a *running* job while GitHub can still evict a
    *pending* one. Review's `queue: max` prevents ordinary eviction, but keeping
    both halves in one job preserves the same lifecycle invariant.

    Both halves also have to name the same reaction target; one that drifted
    would leave the eyes on every comment the bot ever answered."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    jobs = yaml.safe_load(workflows[f"tend-{name}.yaml"].content)["jobs"]

    reacting = {j for j, spec in jobs.items() if _eyes_steps(spec["steps"])}
    assert reacting == {job}, f"{name}: the eyes are split across {reacting}"

    eyes = _eyes_steps(jobs[job]["steps"])
    react, unreact = eyes[0], eyes[-1]
    assert "runtime reaction remove" in unreact["run"]
    assert unreact["if"].startswith("always()"), (
        f"{name}: a failed session has to release the reaction too"
    )
    assert unreact["env"]["TARGET"] == react["env"]["TARGET"]
    assert unreact["env"]["BOT_NAME"] == "test-bot"


def test_setup_raw_rejected_with_migration_hint(tmp_path: Path) -> None:
    """`raw` was removed in favor of structured steps — the error message
    must point users at the two supported paths so they can migrate."""
    extra = dedent("""\
        setup:
          - raw: |
              - uses: Swatinem/rust-cache@v2
                with:
                  save-if: false
    """)
    with pytest.raises(click.ClickException, match="composite action"):
        Config.load(_minimal_config(tmp_path, extra))


def test_mention_handles_pull_request_review(tmp_path: Path) -> None:
    """A submitted review must still reach the bot on an engaged PR — via
    tend-mention-relay, which re-enters the event as a repository_dispatch so
    the run holding the secrets carries a ref their environment admits.

    GitHub lists every job of a review event's run among the PR's checks,
    skipped or not, so the review events belong to a workflow whose one job is
    the relay: in tend-mention, verify and handle added two skipped rows to
    every review."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-mention.yaml"].content)
    relay_wf = yaml.safe_load(workflows["tend-mention-relay.yaml"].content)

    assert set(relay_wf["on"]) == {"pull_request_review", "pull_request_review_comment"}
    # A run is named for its subject's number, relayed or not, so ownership
    # checks see which subject it holds whatever its title becomes.
    assert data["run-name"] == (
        "#${{ github.event.client_payload.pr || github.event.issue.number }}"
        " ${{ github.event.client_payload.title || github.event.issue.title }}"
    )
    assert relay_wf["on"]["pull_request_review"] == {"types": ["submitted"]}
    assert set(relay_wf["jobs"]) == {"relay"}
    assert set(data["on"]) == {"issues", "issue_comment", "repository_dispatch"}
    assert data["on"]["repository_dispatch"] == {"types": ["tend-mention-review"]}

    relay = relay_wf["jobs"]["relay"]
    # The relay holds no secrets, so it is where the fork filter lives.
    assert "pull_request.head.repo.full_name" in relay["if"]
    assert "environment" not in relay, (
        "the relay must stay outside the secrets' environment — naming it "
        "would block the very refs it exists to accept"
    )
    # `contents: write` is what POST /dispatches requires — probed: an
    # identical same-repo run with `contents: read` is refused 403, which
    # would leave every review mention unanswered. Pinned as the whole set,
    # so a scope added here has to be argued for.
    assert relay["permissions"] == {"contents": "write"}
    # Identifiers, and the PR title that only names the run: verify re-reads
    # the review from the API, so nothing judged downstream comes from the
    # forgeable dispatch payload.
    relay_step = relay["steps"][-1]
    relay_run = relay_step["run"]
    assert "client_payload[kind]" in relay_run
    assert "client_payload[pr]" in relay_run
    assert "client_payload[id]" in relay_run
    assert "client_payload[url]" not in relay_run
    assert "event_type=tend-mention-review" in relay_run
    # The title reaches the shell through env, never interpolated into it.
    assert relay_step["env"]["PR_TITLE"] == "${{ github.event.pull_request.title }}"
    assert '"client_payload[title]=$PR_TITLE"' in relay_run

    # The harness selects the PR branch only inside its sandbox.
    handle_steps = data["jobs"]["handle"]["steps"]

    # Prompt keeps the review-kind and mention/participation branches apart,
    # keyed on the payload's kind and verify's judged reason — never on a
    # reason the payload itself claims.
    tend_step = next(
        s
        for s in handle_steps
        if s.get("uses", "").startswith("max-sixty/tend/claude@")
    )
    assert tend_step["with"]["checkout_mode"] == "mention"
    assert all(s.get("name") != "Check out PR branch" for s in handle_steps)
    prompt = tend_step["with"]["prompt"]
    assert "needs.verify.outputs.reason == 'mention'" in prompt
    assert "needs.verify.outputs.url" in prompt
    assert "client_payload.kind == 'pull_request_review'" in prompt
    assert "client_payload.reason" not in prompt


def test_mention_review_comment_listens_only_for_edits(tmp_path: Path) -> None:
    """pull_request_review_comment must subscribe to `edited` only, not `created`.

    GitHub fires pull_request_review as well for every newly-created inline
    comment (verified across the standalone POST /pulls/{n}/comments endpoint,
    the /replies endpoint, the "Add single comment" UI button, and reviews
    submitted with inline comments), so `created` would relay each comment
    twice and boot a second session for it. Edits have no sibling event, so
    `edited` stays to catch "@bot" added to an existing comment."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-mention-relay.yaml"].content)
    assert data["on"]["pull_request_review_comment"] == {"types": ["edited"]}, (
        "pull_request_review_comment must subscribe to ['edited'] only — see "
        "the trigger comment in the mention-relay template for the dedup rationale"
    )


def test_mention_verify_wires_every_variable_the_gate_reads(tmp_path: Path) -> None:
    """The gate's own decisions are exercised by running it (test_mention_verify);
    what generation owns is the wiring, and an unwired variable is invisible
    there. A name the workflow forgets is
    simply empty at runtime: the gate then answers on a blank — a missing
    COMMENT_AUTHOR reads as "not the bot", a missing PR_URL as "an issue, not a
    PR" — silently, on a green job."""
    cfg = Config.load(_minimal_config(tmp_path))
    data = yaml.safe_load(_standard(cfg, "mention").content)
    check_step = next(
        s for s in data["jobs"]["verify"]["steps"] if s.get("id") == "check"
    )

    assert check_step["env"] == {
        "GITHUB_TOKEN": f"${{{{ secrets.{BOT_TOKEN_SECRET} }}}}",
        "BOT_NAME": "test-bot",
        "EVENT_NAME": "${{ github.event_name }}",
        "COMMENT_BODY": "${{ github.event.comment.body }}",
        "COMMENT_AUTHOR": "${{ github.event.comment.user.login }}",
        # The public-API discriminator between a Bot account and a User.
        "COMMENT_AUTHOR_TYPE": "${{ github.event.comment.user.type }}",
        "ISSUE_BODY": "${{ github.event.issue.body }}",
        "ISSUE_OR_PR_NUMBER": "${{ github.event.issue.number }}",
        "ISSUE_AUTHOR": "${{ github.event.issue.user.login }}",
        # Present only on comments that live on a PR, which is how the gate
        # tells an issue thread from a PR one.
        "PR_URL": "${{ github.event.issue.pull_request.url }}",
        # A relayed review arrives as identifiers only; the gate resolves them
        # against the API before judging anything.
        "PAYLOAD_KIND": "${{ github.event.client_payload.kind }}",
        "PAYLOAD_PR": "${{ github.event.client_payload.pr }}",
        "PAYLOAD_ID": "${{ github.event.client_payload.id }}",
    }

    # And the mapping is complete: every name the script reads without first
    # assigning it is either wired above or supplied by the runner.
    source = (
        importlib.resources.files("tend") / "runtime" / "shared" / "mention_verify.py"
    ).read_text()
    read = set(re.findall(r'env\.get\("([A-Z][A-Z0-9_]*)"', source))
    read |= set(re.findall(r'os\.environ\["([A-Z][A-Z0-9_]*)"\]', source))
    supplied = set(check_step["env"]) | {"GITHUB_OUTPUT", "GITHUB_REPOSITORY"}
    assert read <= supplied, (
        f"the gate reads {sorted(read - supplied)}, which nothing sets"
    )


def test_mention_verify_no_concurrency(tmp_path: Path) -> None:
    """verify job must not have concurrency — a non-mention comment can cancel
    an explicit @bot mention if both arrive on the same PR within seconds (#93)."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    mention = workflows["tend-mention.yaml"]
    data = yaml.safe_load(mention.content)
    verify = data["jobs"]["verify"]
    assert "concurrency" not in verify, (
        "verify job must not have concurrency — rapid comments on the same PR "
        "can cancel an explicit @bot mention (#93)"
    )


def test_mention_handle_job_queues_not_cancels(tmp_path: Path) -> None:
    """The handle job must queue (not cancel) to avoid dropping mentions (#93)."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    mention = workflows["tend-mention.yaml"]
    data = yaml.safe_load(mention.content)
    handle = data["jobs"]["handle"]
    assert "concurrency" in handle, (
        "handle job must have concurrency to prevent duplicate runs"
    )
    assert handle["concurrency"]["cancel-in-progress"] is False, (
        "handle must queue (cancel-in-progress: false) so mentions aren't dropped"
    )


def test_mention_and_triage_share_a_group_per_thread(tmp_path: Path) -> None:
    """A maintainer's comment-and-reopen fires `issue_comment` and
    `issues: reopened` together. Mention and triage queue in one group per
    thread, so the second session starts after the first has acted and finds
    its PR rather than racing it to an identical one."""
    cfg = Config.load(_minimal_config(tmp_path))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    handle = yaml.safe_load(workflows["tend-mention.yaml"].content)["jobs"]["handle"]
    triage = yaml.safe_load(workflows["tend-triage.yaml"].content)["jobs"]["triage"]
    thread = "${{ github.event.issue.number || github.event.client_payload.pr }}"
    assert handle["concurrency"]["group"] == f"tend-thread-{thread}"
    assert triage["concurrency"]["group"] == "tend-thread-${{ matrix.issue }}"


def test_setup_before_pr_checkout_in_mention(tmp_path: Path) -> None:
    """Setup and POST remain on the default-branch runner checkout."""
    extra = "setup:\n  - uses: ./.github/actions/my-setup\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    mention = workflows["tend-mention.yaml"]
    initial_checkout_idx = mention.content.index("actions/checkout@")
    setup_idx = mention.content.index("./.github/actions/my-setup")
    agent_idx = mention.content.index(f"max-sixty/tend/claude@{ACTION_VERSION}")
    assert initial_checkout_idx < setup_idx < agent_idx
    assert "Check out PR branch" not in mention.content


def test_mention_handle_has_queue_delay(tmp_path: Path) -> None:
    """Handle job computes queue delay so the prompt can detect stale triggers."""
    cfg = Config.load(_minimal_config(tmp_path, "setup:\n  - run: sleep 0\n"))
    mention = _standard(cfg, "mention")
    handle_steps = yaml.safe_load(mention.content)["jobs"]["handle"]["steps"]
    delay_steps = [s for s in handle_steps if s.get("id") == "delay"]
    assert len(delay_steps) == 1, "handle job must have a queue delay step"
    assert "steps.delay.outputs.seconds" in mention.content, (
        "prompt must reference queue delay"
    )
    # Ahead of checkout and `setup:`: the delay measures the wait for the job
    # to start, and anything before it reaches the agent as queue time.
    delay_idx = handle_steps.index(delay_steps[0])
    checkout_idx = next(
        i
        for i, s in enumerate(handle_steps)
        if s.get("uses", "").startswith("actions/checkout@")
    )
    setup_idx = next(i for i, s in enumerate(handle_steps) if s.get("run") == "sleep 0")
    assert delay_idx < checkout_idx, "delay step must precede checkout"
    assert delay_idx < setup_idx, "delay step must precede setup"


def test_mention_queue_delay_captures_job_start_before_bootstrap(
    tmp_path: Path,
) -> None:
    cfg = Config.load(_minimal_config(tmp_path))
    steps = yaml.safe_load(_standard(cfg, "mention").content)["jobs"]["handle"]["steps"]
    assert steps[0]["run"] == 'echo "TEND_JOB_STARTED_AT=$(date +%s)" >> "$GITHUB_ENV"'
    assert steps[1]["uses"] == f"max-sixty/tend/setup-runtime@{ACTION_VERSION}"
    delay = next(step for step in steps if step.get("id") == "delay")
    assert delay["run"].strip() == "tend runtime queue-delay"


def test_mention_prompt_omits_delay_when_empty(tmp_path: Path) -> None:
    """Prompt preamble must not hardcode delay text — it should be conditional
    so an empty seconds output doesn't produce broken prose like 's after'."""
    cfg = Config.load(_minimal_config(tmp_path))
    prompt = agent_prompt(_standard(cfg, "mention").content)
    # The delay text must be inside a format() conditional, not hardcoded
    assert "${{ steps.delay.outputs.seconds && format('This job started {0}s" in (
        " ".join(prompt.split())
    ), "delay preamble must use conditional format()"
    assert "This job started" not in re.sub(
        r"\$\{\{.*?\}\}", "", prompt, flags=re.DOTALL
    )
    # Workflow behavior lives in the named skill, independent of delay metadata.
    assert prompt.startswith("/tend-ci-runner:mention")


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_mention_invokes_its_workflow_skill(tmp_path: Path, harness: str) -> None:
    """Event metadata must reach a named workflow, which owns task completion.

    Inline instructions that treated a response as completion stranded partial
    repairs. Both harnesses must load the workflow that interprets the event.
    """
    cfg = Config.load(_minimal_config(tmp_path, f"harness: {harness}\n"))
    prompt = agent_prompt(_standard(cfg, "mention").content)
    assert prompt.startswith(cfg.default_prompt("mention"))


# ---------------------------------------------------------------------------
# Fork guard
# ---------------------------------------------------------------------------


# Workflows whose triggers can fire from a fork's own Actions once Actions is
# enabled there (`schedule`, `workflow_dispatch`, `workflow_run`, `issues`,
# `status`, `check_suite`). Without the guard, the `tend` action step fails
# noisily because the bot/Claude secrets are empty in the fork's secret store.
_GUARDED_WORKFLOWS = [
    "tend-codex-auth-refresh.yaml",
    "tend-ci-failures.yaml",
    "tend-land.yaml",
    "tend-nightly.yaml",
    "tend-weekly.yaml",
    "tend-review-runs.yaml",
    "tend-notifications.yaml",
    "tend-triage.yaml",
]
# tend-review uses pull_request_target (base repo only); tend-mention-relay
# already filters forks, and `issues`/`issue_comment` events are unguarded by
# design (forks rarely enable Issues, and gating here would silently drop
# legitimate same-repo activity if the owner is misconfigured).
_UNGUARDED_WORKFLOWS = [
    "tend-review.yaml",
    "tend-mention.yaml",
    "tend-mention-relay.yaml",
]


def test_fork_guard_present_when_repo_owner_set(tmp_path: Path) -> None:
    """Each fork-exposed workflow must skip on owner mismatch.

    `cli.init` injects `repo_owner` from the local git remote; here we set it
    on the loaded Config to mirror that injection in a unit-test context.
    """
    # `_every_workflow` fails on a workflow in neither list: one nobody
    # decided about.
    workflows = {
        wf.filename: yaml.safe_load(wf.content)
        for wf in _every_workflow(tmp_path, repo_owner="test-owner")
    }
    unguarded = [
        filename
        for filename in _GUARDED_WORKFLOWS
        if not any(
            "github.repository_owner == 'test-owner'" in job.get("if", "")
            for job in workflows[filename]["jobs"].values()
        )
    ]
    assert not unguarded, f"no job carries the fork guard in: {unguarded}"


@pytest.mark.parametrize("filename", _UNGUARDED_WORKFLOWS)
def test_fork_guard_absent_for_unguarded(tmp_path: Path, filename: str) -> None:
    """tend-review (pull_request_target) and tend-mention with its relay (own
    filtering) must not get a job-level repo_owner guard — adding one would
    drop legitimate activity on those workflows if owner is misconfigured."""
    cfg = Config.load(_minimal_config(tmp_path))
    cfg.repo_owner = "test-owner"
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows[filename].content)
    for job_name, job in data["jobs"].items():
        cond = job.get("if", "")
        assert "github.repository_owner" not in cond, (
            f"{filename} job '{job_name}' must not contain a repository_owner guard"
        )


def test_fork_guard_omitted_when_repo_owner_empty(tmp_path: Path) -> None:
    """When auto-detection fails (non-github remote, no remote, etc.), no
    guard is rendered and workflows behave as they did pre-change."""
    # repo_owner is "" by default — Config.load does not auto-detect.
    workflows = {
        wf.filename: yaml.safe_load(wf.content) for wf in _every_workflow(tmp_path)
    }
    for filename, data in workflows.items():
        for job_name, job in data["jobs"].items():
            assert "github.repository_owner" not in job.get("if", ""), (
                f"{filename} job '{job_name}' must not contain the guard "
                "when repo_owner is unset"
            )
    # ci-failures' conclusion check must survive even without the guard.
    condition = workflows["tend-ci-failures.yaml"]["jobs"]["report"]["if"]
    assert condition.startswith(f"{TEND_ENABLED_CONDITION} && ")
    assert "github.event.workflow_run.conclusion != 'cancelled'" in condition


@pytest.mark.parametrize(
    "workflow_name,job_name,user_if,extra_workflow_keys",
    [
        # Triage selection: clobbering drops the fork guard and bookkeeping skip.
        (
            "triage",
            "select",
            (
                f"{TEND_ENABLED_CONDITION} && "
                "github.event.issue.author_association != 'NONE'"
            ),
            {},
        ),
        # ci-failures: the rendered if is `<guard> && <pause> && <verdicts>`.
        # Clobbering removes the guard and the verdict check — so a cancelled
        # run would also take the lane's pending slot. More interesting than
        # triage because runtime semantics change beyond just the fork guard.
        (
            "ci-failures",
            "report",
            f"{TEND_ENABLED_CONDITION} && github.actor == 'tend-agent'",
            {"watched_workflows": ["ci"]},
        ),
    ],
)
def test_user_job_if_extra_replaces_fork_guard(
    tmp_path: Path,
    workflow_name: str,
    job_name: str,
    user_if: str,
    extra_workflow_keys: dict,
) -> None:
    """A user-supplied job-level `if:` replaces the rendered job-level if via
    RFC 7396 scalar replacement — this includes the fork guard *and* any other
    conditions tend composed with it (ci-failures' verdict check, future
    combined ifs).

    Pins current behavior so a future merge-strategy change is a deliberate
    choice, not an accident. If we ever decide to compose user extras with
    the rendered conditions instead of letting them clobber, this test fails
    loudly and docs/tend.example.yaml should be updated alongside.
    """
    wf_block = {
        **extra_workflow_keys,
        "jobs": {job_name: {"if": user_if}},
    }
    extra = yaml.safe_dump({"workflows": {workflow_name: wf_block}})
    cfg = Config.load(_minimal_config(tmp_path, extra))
    cfg.repo_owner = "test-owner"
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows[f"tend-{workflow_name}.yaml"].content)
    rendered_if = data["jobs"][job_name]["if"]
    # User condition wins outright — no `&&`, no guard, no other conditions.
    assert rendered_if == user_if
    assert "github.repository_owner" not in rendered_if


@pytest.mark.parametrize(
    "wf_block",
    [
        {"jobs": {"select": {"if": "github.actor == 'tend-agent'"}}},
        {"jobs": {"select": {"if": None}}},
        {"workflow_extra": {"jobs": {"select": {"if": "github.actor == 'x'"}}}},
    ],
)
def test_if_override_must_keep_the_pause_check(tmp_path: Path, wf_block: dict) -> None:
    """Replacing or deleting an agent job's `if:` without the TEND_ENABLED
    check, through either override path, would keep that job running while
    tend is paused."""
    extra = yaml.safe_dump({"workflows": {"triage": wf_block}})
    cfg = Config.load(_minimal_config(tmp_path, extra))
    with pytest.raises(click.ClickException, match="pause check"):
        generate_all(cfg)


@pytest.mark.parametrize("filename", _GUARDED_WORKFLOWS)
def test_fork_guard_rendered_shape_regtest(
    regtest: object, tmp_path: Path, filename: str
) -> None:
    """Snapshot the production rendered shape (with the guard line) for every
    fork-exposed workflow, so indentation or structural drift in the rendered
    `if:` line is caught — the `_minimal_config`-based regtests above only
    cover the no-guard fallback."""
    name = filename.removeprefix("tend-").removesuffix(".yaml")
    cfg = Config.load(_minimal_config(tmp_path, _extra_for(name)))
    cfg.repo_owner = "test-owner"
    wf = next(w for w in generate_all(cfg) if w.filename == filename)
    print(wf.content, end="", file=regtest)  # type: ignore[arg-type]


def test_tend_enabled_variable_guards_every_agent_job(tmp_path: Path) -> None:
    """Every job that can boot the agent checks the TEND_ENABLED variable
    before a runner starts, itself or through a job it `needs`, as do the
    relay that only feeds one and the CI failure reporter, so a paused tend
    files nothing; the other workflows that run no agent carry none."""
    no_agent = {
        "tend-codex-auth-refresh.yaml",
        "tend-install-test.yaml",
    }
    for wf in _every_workflow(
        tmp_path, repo_owner="test-owner", with_install_test=True
    ):
        jobs = yaml.safe_load(wf.content)["jobs"]
        for job_name, job in jobs.items():
            needs = job.get("needs", [])
            upstream = [needs] if isinstance(needs, str) else needs
            guarded = any(
                TEND_ENABLED_CONDITION in jobs[name].get("if", "")
                for name in [job_name, *upstream]
            )
            assert guarded == (wf.filename not in no_agent), (
                f"{wf.filename} job '{job_name}'"
            )


# ---------------------------------------------------------------------------
# Pass-through extras (workflow_extra / jobs)
# ---------------------------------------------------------------------------


def test_deep_merge_rfc7396() -> None:
    """RFC 7396: mappings deep-merge, scalars/lists replace, None deletes."""
    base = {"a": 1, "b": {"c": 2, "d": 3}, "e": [1, 2]}
    override = {"b": {"c": 99, "x": 10}, "e": [3], "f": 4}
    assert _deep_merge(base, override) == {
        "a": 1,
        "b": {"c": 99, "d": 3, "x": 10},
        "e": [3],
        "f": 4,
    }
    # None deletes
    assert _deep_merge({"a": 1, "b": 2}, {"b": None}) == {"a": 1}


def test_job_extras_add_key(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          review:
            jobs:
              review:
                timeout-minutes: 240
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    assert data["jobs"]["review"]["timeout-minutes"] == 240
    # Original keys preserved
    assert data["jobs"]["review"]["runs-on"] == "ubuntu-24.04"


def test_job_extras_deep_merge_permissions(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          review:
            jobs:
              review:
                permissions:
                  packages: read
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    perms = data["jobs"]["review"]["permissions"]
    assert perms["contents"] == "write"
    assert perms["pull-requests"] == "write"
    assert perms["packages"] == "read"


def test_workflow_extras_add_env(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          review:
            workflow_extra:
              env:
                MY_VAR: hello
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    assert data["env"]["MY_VAR"] == "hello"
    # Other workflows unaffected
    triage = yaml.safe_load(workflows["tend-triage.yaml"].content)
    assert "env" not in triage


def test_mention_job_extras_target_specific_job(tmp_path: Path) -> None:
    """Multi-job workflow: extras target only the named job."""
    extra = dedent("""\
        workflows:
          mention:
            jobs:
              handle:
                timeout-minutes: 180
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-mention.yaml"].content)
    assert data["jobs"]["handle"]["timeout-minutes"] == 180
    assert "timeout-minutes" not in data["jobs"]["verify"]


def test_extras_preserve_header(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          review:
            jobs:
              review:
                timeout-minutes: 240
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    content = workflows["tend-review.yaml"].content
    assert content.startswith("# Generated by tend ")


def test_extras_produce_valid_yaml(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          review:
            jobs:
              review:
                timeout-minutes: 240
            workflow_extra:
              env:
                FOO: bar
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    for wf in generate_all(cfg):
        data = yaml.safe_load(wf.content)
        assert isinstance(data, dict), f"{wf.filename} did not parse as dict"
        assert "jobs" in data, f"{wf.filename} missing jobs"


def test_no_extras_output_unchanged(tmp_path: Path) -> None:
    """Without extras, generate_all() output matches direct generator output."""
    cfg = Config.load(_minimal_config(tmp_path))
    via_all = {wf.filename: wf.content for wf in generate_all(cfg)}
    for name in STANDARD_WORKFLOWS:
        wf = _standard(cfg, name)
        assert via_all[wf.filename] == wf.content, (
            f"{wf.filename}: generate_all() changed output without extras"
        )


def test_job_extras_replace_if_for_skip_review_label(tmp_path: Path) -> None:
    """Override `if:` on the review job to skip PRs with a dismissal label.

    Documented in docs/tend.example.yaml and the install-tend skill as the
    canonical way to opt out of re-reviews after the initial pass, replacing
    post-regeneration patching scripts.
    """
    skip_if = (
        f"{TEND_ENABLED_CONDITION} && "
        "!contains(github.event.pull_request.labels.*.name, 'tend:dismissed')"
    )
    extra = yaml.safe_dump(
        {"workflows": {"review": {"jobs": {"review": {"if": skip_if}}}}}
    )
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    assert data["jobs"]["review"]["if"] == skip_if
    # Other review-job keys are preserved (deep merge of the job mapping).
    assert data["jobs"]["review"]["runs-on"] == "ubuntu-24.04"
    assert "permissions" in data["jobs"]["review"]
    assert "steps" in data["jobs"]["review"]


def test_null_drops_top_level_key(tmp_path: Path) -> None:
    """YAML-native `null` in workflow_extra removes the targeted key under
    RFC 7396 Merge Patch semantics. The motivating case: keep nightly's
    `workflow_dispatch` trigger but drop the cron schedule."""
    extra = dedent("""\
        workflows:
          nightly:
            workflow_extra:
              on:
                schedule: null
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-nightly.yaml"].content)
    triggers = data["on"]
    assert "schedule" not in triggers
    assert "workflow_dispatch" in triggers


def test_null_drops_nested_key(tmp_path: Path) -> None:
    """`null` works at any depth inside a job override."""
    extra = dedent("""\
        workflows:
          review:
            jobs:
              review:
                permissions:
                  issues: null
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    perms = yaml.safe_load(workflows["tend-review.yaml"].content)["jobs"]["review"][
        "permissions"
    ]
    assert "issues" not in perms
    assert perms["contents"] == "write"


def test_null_drops_missing_key_is_noop(tmp_path: Path) -> None:
    """Deleting a key that doesn't exist is silently a no-op (RFC 7396)."""
    extra = dedent("""\
        workflows:
          review:
            workflow_extra:
              nonexistent: null
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    data = yaml.safe_load(workflows["tend-review.yaml"].content)
    assert "nonexistent" not in data


def test_unknown_job_warns(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    extra = dedent("""\
        workflows:
          review:
            jobs:
              nonexistent:
                timeout-minutes: 240
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    generate_all(cfg)
    captured = capsys.readouterr()
    assert "nonexistent" in captured.err


# ---------------------------------------------------------------------------
# Regtest snapshots — full YAML output for every workflow
# ---------------------------------------------------------------------------


def _extra_for(name: str) -> str:
    """Return extra config needed for a specific workflow (e.g. ci-failures)."""
    if name == "codex-auth-refresh":
        return "harness: codex\n"
    if name == "ci-failures":
        return 'workflows:\n  ci-failures:\n    watched_workflows: ["ci"]\n'
    if name == "land":
        return "merge: yolo\nworkflows:\n  review:\n    await_ci: false\n"
    return ""


@pytest.mark.parametrize("name", STANDARD_WORKFLOWS)
def test_workflow_minimal_regtest(regtest: object, tmp_path: Path, name: str) -> None:
    """Snapshot each workflow's full YAML with minimal config."""
    cfg = Config.load(_minimal_config(tmp_path, _extra_for(name)))
    wf = _standard(cfg, name)
    print(wf.content, end="", file=regtest)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", STANDARD_WORKFLOWS)
def test_workflow_with_setup_regtest(
    regtest: object, tmp_path: Path, name: str
) -> None:
    """Snapshot each workflow's full YAML with a setup step."""
    extra = "setup:\n  - uses: astral-sh/setup-uv@v6\n"
    extra_cfg = _extra_for(name)
    if extra_cfg:
        extra += extra_cfg
    cfg = Config.load(_minimal_config(tmp_path, extra))
    wf = _standard(cfg, name)
    print(wf.content, end="", file=regtest)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["review", "mention"])
def test_workflow_with_local_setup_regtest(
    regtest: object, tmp_path: Path, name: str
) -> None:
    """Local setup composites keep one stable runner checkout through POST."""
    extra = "setup:\n  - uses: ./.github/actions/tend-setup\n"
    cfg = Config.load(_minimal_config(tmp_path, extra))
    wf = _standard(cfg, name)
    print(wf.content, end="", file=regtest)  # type: ignore[arg-type]


def test_mention_relay_regtest(regtest: object, tmp_path: Path) -> None:
    """Snapshot tend-mention-relay, which is not in `STANDARD_WORKFLOWS`."""
    cfg = Config.load(_minimal_config(tmp_path))
    print(generate_mention_relay(cfg).content, end="", file=regtest)  # type: ignore[arg-type]


def test_overrides_change_only_what_they_name(tmp_path: Path) -> None:
    """Applying an override re-serializes the whole workflow, which must not
    refold its long scalars: a refolded `>-` block gains line breaks in its
    value. Mention's are the longest the templates render."""

    def mention(extra: str = "") -> dict:
        cfg = Config.load(_minimal_config(tmp_path, extra))
        wf = next(wf for wf in generate_all(cfg) if wf.filename == "tend-mention.yaml")
        return yaml.safe_load(wf.content)

    plain = mention()
    overridden = mention(
        "workflows:\n  mention:\n    jobs:\n      handle:\n        env: {X: '1'}\n"
    )
    assert overridden["jobs"]["handle"].pop("env") == {"X": "1"}
    assert overridden == plain


def test_extras_apply_path_regtest(regtest: object, tmp_path: Path) -> None:
    """Snapshot the workflow with both `workflow_extra` and per-job overrides
    applied — exercises the `_apply_extras` round-trip path that the other
    regtests skip. Catches renderer drift (lost quoting, indent changes,
    duplicated headers, key-order churn) on any change to the ruamel.yaml
    dumper config or `_deep_merge` semantics."""
    extra = dedent("""\
        workflows:
          review:
            workflow_extra:
              env:
                FOO: bar
            jobs:
              review:
                timeout-minutes: 240
                permissions:
                  packages: read
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    print(workflows["tend-review.yaml"].content, end="", file=regtest)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Codex harness
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", STANDARD_WORKFLOWS)
def test_workflow_minimal_codex_regtest(
    regtest: object, tmp_path: Path, name: str
) -> None:
    """Snapshot the Codex-harness variant of every workflow."""
    extra = "harness: codex\n" + _extra_for(name)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    wf = _standard(cfg, name)
    print(wf.content, end="", file=regtest)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Install test workflow (not in STANDARD_WORKFLOWS — only generated via --with-install-test)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_install_test_workflow_regtest(
    regtest: object, tmp_path: Path, harness: str
) -> None:
    """Snapshot the install-test workflow YAML for every harness."""
    extra = f"harness: {harness}\n" if harness != "claude" else ""
    cfg = Config.load(_minimal_config(tmp_path, extra))
    wf = generate_install_test(cfg)
    print(wf.content, end="", file=regtest)  # type: ignore[arg-type]


def test_install_test_honors_workflow_extras(tmp_path: Path) -> None:
    """install-test goes through `_apply_extras`, so `workflow_extra` and
    per-job overrides from .config/tend.yaml take effect (e.g. injecting
    proxy env vars or pinning runs-on for a self-hosted runner)."""
    extra = dedent("""\
        workflows:
          install-test:
            workflow_extra:
              env:
                HTTPS_PROXY: http://proxy.corp:8080
            jobs:
              install-test:
                runs-on: ubuntu-22.04-large
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg, with_install_test=True)}
    data = yaml.safe_load(workflows["tend-install-test.yaml"].content)
    assert data["env"]["HTTPS_PROXY"] == "http://proxy.corp:8080"
    assert data["jobs"]["install-test"]["runs-on"] == "ubuntu-22.04-large"


def test_codex_action_ref(tmp_path: Path) -> None:
    """Codex workflows reference max-sixty/tend/codex@<release tag>."""
    cfg = Config.load(_minimal_config(tmp_path, "harness: codex"))
    for wf in without_relay(generate_all(cfg)):
        action = (
            "max-sixty/tend/codex/refresh"
            if wf.filename == "tend-codex-auth-refresh.yaml"
            else "max-sixty/tend/codex"
        )
        assert f"{action}@{ACTION_VERSION}" in wf.content, (
            f"{wf.filename} missing codex action ref"
        )
        assert f"max-sixty/tend/claude@{ACTION_VERSION}" not in wf.content, (
            f"{wf.filename} should not reference the claude action ref"
        )


def test_codex_workflows_use_openai_secrets_not_claude(tmp_path: Path) -> None:
    """Codex consumers receive API-key and access-only subscription paths."""
    cfg = Config.load(_minimal_config(tmp_path, "harness: codex"))
    for wf in without_relay(generate_all(cfg)):
        if wf.filename == "tend-codex-auth-refresh.yaml":
            continue
        assert "openai_api_key: ${{ secrets.OPENAI_API_KEY }}" in wf.content, (
            f"{wf.filename} missing openai_api_key input"
        )
        assert "codex_auth_json: ${{ secrets.CODEX_AUTH_JSON }}" in wf.content, (
            f"{wf.filename} missing access-only subscription input"
        )
        assert "claude_code_oauth_token" not in wf.content, (
            f"{wf.filename} should not reference claude_code_oauth_token under codex"
        )


def test_codex_generates_one_serialized_weekly_auth_refresher(tmp_path: Path) -> None:
    cfg = Config.load(_minimal_config(tmp_path, "harness: codex"))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}

    refresh = yaml.safe_load(workflows["tend-codex-auth-refresh.yaml"].content)
    assert refresh["on"]["schedule"] == [{"cron": "17 3 * * 0"}]
    assert refresh["concurrency"] == {
        "group": "tend-codex-auth-refresh",
        "cancel-in-progress": False,
    }
    step = refresh["jobs"]["refresh"]["steps"][-1]
    assert refresh["jobs"]["refresh"]["environment"] == {
        "name": "tend-codex-refresh",
        "deployment": False,
    }
    assert refresh["jobs"]["subscription"]["environment"] == {
        "name": "tend",
        "deployment": False,
    }
    assert refresh["jobs"]["subscription"]["steps"][0]["env"] == {
        "CONFIGURED": "${{ secrets.CODEX_AUTH_JSON != '' }}"
    }
    assert refresh["jobs"]["refresh"]["needs"] == "subscription"
    assert step["with"] == {
        "consumer_auth_configured": "${{ needs.subscription.outputs.configured }}",
        "codex_refresh_auth_json": "${{ secrets.CODEX_REFRESH_AUTH_JSON }}",
        "refresh_pat": "${{ secrets.CODEX_REFRESH_PAT }}",
    }


def test_codex_auth_refresher_honors_workflow_config(tmp_path: Path) -> None:
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            dedent("""\
                harness: codex
                workflows:
                  codex-auth-refresh:
                    jobs:
                      refresh:
                        runs-on: ubuntu-22.04
            """),
        )
    )

    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    refresh = yaml.safe_load(workflows["tend-codex-auth-refresh.yaml"].content)
    assert refresh["jobs"]["refresh"]["runs-on"] == "ubuntu-22.04"


def test_codex_external_auth_omits_the_refresher(tmp_path: Path) -> None:
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            "harness: codex\ncodex:\n  auth_refresh: false\n",
        )
    )

    assert "tend-codex-auth-refresh.yaml" not in {
        wf.filename for wf in generate_all(cfg)
    }


def test_codex_auth_refresh_regtest(regtest: object, tmp_path: Path) -> None:
    cfg = Config.load(_minimal_config(tmp_path, "harness: codex"))
    print(generate_codex_auth_refresh(cfg).content, end="", file=regtest)  # type: ignore[arg-type]


def test_claude_does_not_generate_codex_auth_refresher(tmp_path: Path) -> None:
    cfg = Config.load(_minimal_config(tmp_path))
    assert "tend-codex-auth-refresh.yaml" not in {
        wf.filename for wf in generate_all(cfg)
    }


def test_codex_auth_refresher_follows_a_per_workflow_override(tmp_path: Path) -> None:
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            dedent("""\
                workflows:
                  nightly:
                    harness: codex
                    model: gpt-5.5
            """),
        )
    )

    names = {wf.filename for wf in generate_all(cfg)}
    assert "tend-codex-auth-refresh.yaml" in names


HARNESS_ACTIONS = {"max-sixty/tend/claude", "max-sixty/tend/codex"}


@pytest.mark.parametrize("harness", ["claude", "codex"])
@pytest.mark.parametrize(
    ("yaml_effort", "effort"),
    [
        ('"none"', "none"),
        ('"null"', "null"),
        ('"high # extra"', "high # extra"),
        ('"future\\nlevel"', "future\nlevel"),
        ('"future-𝚡\\N"', "future-𝚡\x85"),
    ],
)
def test_effort_renders_for_both_harnesses(
    tmp_path: Path, harness: str, yaml_effort: str, effort: str
) -> None:
    cfg = Config.load(
        _minimal_config(tmp_path, f"harness: {harness}\neffort: {yaml_effort}")
    )
    for wf in generate_all(cfg):
        inputs = [
            step["with"]
            for job in yaml.safe_load(wf.content)["jobs"].values()
            for step in job.get("steps", [])
            if step.get("uses", "").partition("@")[0] in HARNESS_ACTIONS
        ]
        for action_inputs in inputs:
            assert action_inputs["effort"] == effort


def test_effort_is_omitted_at_the_harness_default(tmp_path: Path) -> None:
    for harness in ("claude", "codex"):
        cfg = Config.load(_minimal_config(tmp_path, f"harness: {harness}"))
        for wf in generate_all(cfg):
            assert "effort:" not in wf.content


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_args_render_as_exact_action_arguments(tmp_path: Path, harness: str) -> None:
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            dedent(f"""\
                harness: {harness}
                args:
                  - --max-turns
                  - "40"
                  - argument with spaces
            """),
        )
    )
    for wf in generate_all(cfg):
        for job in yaml.safe_load(wf.content)["jobs"].values():
            for step in job.get("steps", []):
                if step.get("uses", "").partition("@")[0] in HARNESS_ACTIONS:
                    assert step["with"]["args"] == (
                        "--max-turns\n40\nargument with spaces\n"
                    )


def test_codex_default_model(tmp_path: Path) -> None:
    """Generated Codex workflows pin Tend's current Sol-tier default."""
    cfg = Config.load(_minimal_config(tmp_path, "harness: codex"))
    assert cfg.model == "gpt-6.2-sol"
    wf = next(w for w in generate_all(cfg) if w.filename == "tend-triage.yaml")
    assert "model: gpt-6.2-sol" in wf.content


def test_unknown_engine_rejected(tmp_path: Path) -> None:
    with pytest.raises(click.ClickException, match="harness 'gpt' is not recognized"):
        Config.load(_minimal_config(tmp_path, "harness: gpt"))


# ---------------------------------------------------------------------------
# Per-workflow harness override
# ---------------------------------------------------------------------------


def test_per_workflow_harness_override_targets_only_named_workflow(
    tmp_path: Path,
) -> None:
    """`workflows.<name>.harness` flips the action ref for that workflow
    only; sibling workflows keep the top-level harness. This is what lets
    a consumer trial codex on nightly without flipping their PR-review
    workflow."""
    extra = dedent("""\
        workflows:
          nightly:
            harness: codex
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}

    nightly = workflows["tend-nightly.yaml"]
    assert f"max-sixty/tend/codex@{ACTION_VERSION}" in nightly.content
    assert f"max-sixty/tend/claude@{ACTION_VERSION}" not in nightly.content
    # The override carries the harness's own secret shape, not the top level's.
    assert "openai_api_key" in nightly.content
    assert "claude_code_oauth_token" not in nightly.content
    assert "model: gpt-6.2-sol" in nightly.content

    # Sibling workflows still use the top-level claude harness.
    review = workflows["tend-review.yaml"]
    assert f"max-sixty/tend/claude@{ACTION_VERSION}" in review.content
    assert f"max-sixty/tend/codex@{ACTION_VERSION}" not in review.content


def test_per_workflow_harness_unknown_rejected(tmp_path: Path) -> None:
    extra = dedent("""\
        workflows:
          nightly:
            harness: gpt
    """)
    with pytest.raises(
        click.ClickException, match="workflows.nightly.harness 'gpt' is not recognized"
    ):
        Config.load(_minimal_config(tmp_path, extra))


def test_per_workflow_harness_change_uses_target_default_model(
    tmp_path: Path,
) -> None:
    """A harness change does not carry the other harness's model with it."""
    extra = dedent("""\
        harness: claude
        workflows:
          nightly:
            harness: codex
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    nightly = workflows["tend-nightly.yaml"]
    assert f"max-sixty/tend/codex@{ACTION_VERSION}" in nightly.content
    assert "model: gpt-6.2-sol" in nightly.content


def test_per_workflow_harness_change_uses_claude_default_model(
    tmp_path: Path,
) -> None:
    extra = dedent("""\
        harness: codex
        workflows:
          nightly:
            harness: claude
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    nightly = workflows["tend-nightly.yaml"]
    assert f"max-sixty/tend/claude@{ACTION_VERSION}" in nightly.content
    assert "model: opus" in nightly.content


def test_per_workflow_model_override_unblocks_cross_family(tmp_path: Path) -> None:
    """Cross-family override succeeds when paired with a per-workflow model."""
    extra = dedent("""\
        harness: claude
        workflows:
          nightly:
            harness: codex
            model: gpt-5.5
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    nightly = workflows["tend-nightly.yaml"]
    assert f"max-sixty/tend/codex@{ACTION_VERSION}" in nightly.content
    assert "model: gpt-5.5" in nightly.content
    # Sibling workflows still on claude with opus
    review = workflows["tend-review.yaml"]
    assert f"max-sixty/tend/claude@{ACTION_VERSION}" in review.content
    assert "model: opus" in review.content


@pytest.mark.parametrize("model", ["haiku", "claude-opus-5"])
def test_per_workflow_model_only_override(tmp_path: Path, model: str) -> None:
    """A `model:` override without a harness change reaches that workflow alone."""
    extra = dedent(f"""\
        workflows:
          nightly:
            model: {model}
    """)
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: wf for wf in generate_all(cfg)}
    assert f"model: {model}" in workflows["tend-nightly.yaml"].content
    assert "model: opus" in workflows["tend-review.yaml"].content


# Bare `model:` stays out: at workflow level it reads as inherit, as
# `prompt:` does, rather than as a value.
@pytest.mark.parametrize("model", ['"   "', "[opus]", "5"])
def test_per_workflow_model_must_be_a_non_empty_string(
    tmp_path: Path, model: str
) -> None:
    extra = dedent(f"""\
        workflows:
          nightly:
            model: {model}
    """)
    with pytest.raises(
        click.ClickException,
        match="workflows.nightly.model must be a non-empty string",
    ):
        Config.load(_minimal_config(tmp_path, extra))


@pytest.mark.parametrize(
    ("config", "model"),
    [
        ("harness: codex\nmodel: gpt-99-future", "gpt-99-future"),
        ("model: claude-opus-5", "claude-opus-5"),
        # Not even a mismatched family is caught here.
        ("harness: codex\nmodel: opus", "opus"),
    ],
)
def test_model_unrestricted(tmp_path: Path, config: str, model: str) -> None:
    """Neither harness enumerates models.

    Both catalogs churn, and both CLIs take an exact id as well as an alias,
    so an allowlist would refuse a pin the CLI accepts. `tend` forwards the
    string; the CLI errors on a name it does not know.
    """
    cfg = Config.load(_minimal_config(tmp_path, config))
    assert cfg.model == model


@pytest.mark.parametrize(
    "config",
    ["effort: [high]", "effort: 1", "effort: null", "effort: true"],
)
def test_effort_rejected_unless_a_string(tmp_path: Path, config: str) -> None:
    with pytest.raises(click.ClickException, match="effort must be a string"):
        Config.load(_minimal_config(tmp_path, config))


def test_effort_is_not_validated_against_the_model(tmp_path: Path) -> None:
    """Which models read `--effort` is the CLI's to know, so the pair renders."""
    cfg = Config.load(_minimal_config(tmp_path, "model: haiku\neffort: low"))
    workflows = {wf.filename: yaml.safe_load(wf.content) for wf in generate_all(cfg)}
    review = next(
        step
        for step in workflows["tend-review.yaml"]["jobs"]["review"]["steps"]
        if "/claude@" in step.get("uses", "")
    )
    assert review["with"]["model"] == "haiku"
    assert review["with"]["effort"] == "low"


@pytest.mark.parametrize(
    "config",
    [
        'args: "--max-turns 40"',
        'args: ["--max-turns", ""]',
        "args: [--max-turns, 40]",
    ],
)
def test_args_rejected_unless_each_list_item_is_one_argument(
    tmp_path: Path, config: str
) -> None:
    with pytest.raises(click.ClickException, match="args must be a list"):
        Config.load(_minimal_config(tmp_path, config))


def test_per_workflow_effort_and_args_override_the_top_level(tmp_path: Path) -> None:
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            dedent("""\
                effort: high
                args: [--max-turns, "40"]
                workflows:
                  nightly:
                    effort: max
                    args: []
            """),
        )
    )
    workflows = {wf.filename: yaml.safe_load(wf.content) for wf in generate_all(cfg)}

    nightly_steps = workflows["tend-nightly.yaml"]["jobs"]["nightly"]["steps"]
    nightly = next(step for step in nightly_steps if "/claude@" in step.get("uses", ""))
    assert nightly["with"]["effort"] == "max"
    assert "args" not in nightly["with"]

    weekly_steps = workflows["tend-weekly.yaml"]["jobs"]["weekly"]["steps"]
    weekly = next(step for step in weekly_steps if "/claude@" in step.get("uses", ""))
    assert weekly["with"]["effort"] == "high"
    assert weekly["with"]["args"] == "--max-turns\n40\n"


@pytest.mark.parametrize("override", [None, "minimal", ""])
def test_cross_harness_effort_inheritance_and_override(
    tmp_path: Path, override: str | None
) -> None:
    extra = dedent("""\
        effort: future-level
        workflows:
          nightly:
            harness: codex
    """)
    if override is not None:
        extra += f'    effort: "{override}"\n'
    cfg = Config.load(_minimal_config(tmp_path, extra))
    workflows = {wf.filename: yaml.safe_load(wf.content) for wf in generate_all(cfg)}
    nightly = next(
        step
        for step in workflows["tend-nightly.yaml"]["jobs"]["nightly"]["steps"]
        if "/codex@" in step.get("uses", "")
    )
    expected = "future-level" if override is None else override
    assert nightly["with"].get("effort", "") == expected


def test_per_workflow_effort_rejects_malformed_value(tmp_path: Path) -> None:
    with pytest.raises(
        click.ClickException, match=r"workflows\.nightly\.effort must be a string"
    ):
        Config.load(
            _minimal_config(
                tmp_path,
                dedent("""\
                    workflows:
                      nightly:
                        harness: codex
                        effort: [high]
                """),
            )
        )


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_every_harness_step_is_followed_by_a_runtime_free_outage_report(
    tmp_path: Path, harness: str
) -> None:
    """A failed step ahead of the harness skips the harness's own report, so
    each agent job reports that failure itself, and only that one: a harness
    that ran reports its own, and excludes the security preflight."""
    cfg = Config.load(
        _minimal_config(
            tmp_path,
            f"harness: {harness}\nworkflows:\n"
            "  ci-failures:\n    watched_workflows: [ci]\n",
        )
    )
    harness_uses = f"max-sixty/tend/{harness}@{ACTION_VERSION}"
    seen = 0
    for workflow in generate_all(cfg):
        for job in yaml.safe_load(workflow.content)["jobs"].values():
            steps = job.get("steps", [])
            for index, step in enumerate(steps):
                if step.get("uses") != harness_uses:
                    continue
                seen += 1
                assert step["id"] == "harness", workflow.filename
                report = steps[index + 1]
                assert report == {
                    "uses": f"max-sixty/tend/report-failure@{ACTION_VERSION}",
                    "if": "failure() && steps.harness.outcome == 'skipped'",
                    "with": {"github_token": "${{ secrets.TEND_BOT_TOKEN }}"},
                }, workflow.filename
    assert seen >= 7
