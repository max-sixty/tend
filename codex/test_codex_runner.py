"""Tests for the Codex harness's credential-isolated runner commands."""

from __future__ import annotations

import itertools
import json
import subprocess
import time
import tomllib
from pathlib import Path

import pytest
from tend.runtime.codex import codex_surface
from tend.runtime.codex import runner as codex_runner
from tend.runtime.shared import supervise


def _result(args: list[str], *, stdout: str = "", returncode: int = 0):
    return subprocess.CompletedProcess(args, returncode, stdout, "")


def _fake_supervise(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[list[str], dict[str, object]]],
    exit_code: int | None,
) -> None:
    """Record the supervised launch alongside the runner's other commands."""

    def fake(argv: list[str], **kwargs: object) -> supervise.Supervised:
        calls.append((argv, kwargs))
        return supervise.Supervised(exit_code, 1)

    monkeypatch.setattr(supervise, "supervise", fake)


def _set_sandbox_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path]:
    action = tmp_path / "repo/codex"
    action.mkdir(parents=True)
    (action.parent / ".agents").mkdir()
    (action.parent / "plugins").mkdir()
    agent_home = tmp_path / "sandbox-home"
    agent_home.mkdir()
    agent_env = tmp_path / "agent-env"
    agent_env.write_text(
        f"HOME={agent_home}\n"
        "PATH=/usr/bin\n"
        "GH_TOKEN=ghp_tendproxydummy\n"
        "GITHUB_TOKEN=ghp_tendproxydummy\n"
    )
    monkeypatch.setenv("ACTION_PATH", str(action))
    monkeypatch.setenv("AGENT_HOME", str(agent_home))
    monkeypatch.setenv("AGENT_ENV_FILE", str(agent_env))
    monkeypatch.setenv("SANDBOX", "tend-sandbox")
    monkeypatch.setenv("CODEX_BIN", "/opt/codex/bin/codex")
    monkeypatch.setenv("TEND_TIMEOUT_SEC", "900")
    # The two the runner refuses to start without, cleared rather than set: a
    # test that wants them sets them itself, and the suite run inside a tend
    # session would otherwise inherit the live lifecycle's own values.
    monkeypatch.delenv("TEND_INSIDE_SANDBOX", raising=False)
    monkeypatch.delenv("AUTH_MODE", raising=False)
    monkeypatch.delenv("TEND_AUTO_MEMORY_DIRECTORY", raising=False)
    return action, agent_home, agent_env


def test_install_plugins_in_the_sandbox_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, agent_home, _ = _set_sandbox_env(tmp_path, monkeypatch)
    calls: list[tuple[list[str], dict[str, object]]] = []

    def run(args: list[str], **kwargs: object):
        calls.append((args, kwargs))
        return _result(args)

    monkeypatch.setattr(codex_runner, "_run", run)

    assert codex_runner.install_plugin() == 0
    marketplace = agent_home / "tend-marketplace"
    assert calls[0][0] == [
        "sudo",
        "rm",
        "-rf",
        "--",
        str(marketplace),
    ]
    codex_calls = [args for args, _ in calls if "/opt/codex/bin/codex" in args]
    assert len(codex_calls) == 3
    assert all(
        args[:5] == ["sudo", "-u", "tend-sandbox", "env", f"HOME={agent_home}"]
        for args in codex_calls
    )
    assert codex_calls[0][-5:] == [
        "/opt/codex/bin/codex",
        "plugin",
        "marketplace",
        "add",
        str(marketplace),
    ]
    assert codex_calls[1][-3:] == ["plugin", "add", "install-tend@tend"]
    assert codex_calls[2][-3:] == ["plugin", "add", "tend-ci-runner@tend"]


@pytest.mark.parametrize("memory_enabled", [False, True])
def test_stage_agents_writes_as_the_sandbox_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_enabled: bool
) -> None:
    action, agent_home, _ = _set_sandbox_env(tmp_path, monkeypatch)
    shared = action.parent / "shared"
    shared.mkdir()
    (shared / "system-prompt.md").write_text(
        "Act as ${BOT_NAME} under ${TEND_MERGE}.${TEND_CI_WAIT} Keep $GH_TOKEN. "
        "Read ${SKILL:run-tend}.\n"
    )
    (action / "agents-tail.md").write_text("Look up $BOT_NAME.\n")
    if memory_enabled:
        (action / "memory.md").write_text(
            (Path(__file__).parent / "memory.md").read_text()
        )
        monkeypatch.setenv(
            "TEND_AUTO_MEMORY_DIRECTORY", "/var/tmp/tend-auto-memory.test"
        )
    monkeypatch.setenv("BOT_NAME", "tend-bot")
    monkeypatch.setenv("TEND_MERGE", "restricted")
    monkeypatch.setenv("TEND_AWAIT_CI", "false")
    calls: list[tuple[list[str], dict[str, object]]] = []

    def run(args: list[str], **kwargs: object):
        calls.append((args, kwargs))
        return _result(args)

    monkeypatch.setattr(codex_runner, "_run", run)

    assert codex_runner.stage_agents() == 0

    agents = agent_home / ".codex/AGENTS.md"
    assert calls[0][0] == [
        "sudo",
        "-u",
        "tend-sandbox",
        "tee",
        str(agents),
    ]
    expected = (
        "# Tend CI instructions (Codex harness)\n\n"
        "Act as tend-bot under restricted. The review's CI wait is off "
        "(`await_ci: false`). Keep $GH_TOKEN. Read $run-tend.\n\n"
        "Look up tend-bot.\n"
    )
    if memory_enabled:
        expected += "\n" + (action / "memory.md").read_text().replace(
            "${TEND_AUTO_MEMORY_DIRECTORY}", "/var/tmp/tend-auto-memory.test"
        )
    assert calls[0][1]["input"] == expected


@pytest.mark.parametrize("memory_enabled", [False, True])
@pytest.mark.parametrize("effort", ["none", 'future"level', "future-𝚡"])
def test_run_withholds_runner_credentials_and_preserves_message_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    memory_enabled: bool,
    effort: str,
) -> None:
    _, agent_home, _ = _set_sandbox_env(tmp_path, monkeypatch)
    run_dir = agent_home / "run"
    run_dir.mkdir()
    stale_output = run_dir / "codex-final-message.md"
    stale_output.write_text("stale message")
    monkeypatch.setenv("GITHUB_TOKEN", "real-github-token")
    monkeypatch.setenv("GITHUB_ENV", "/runner/github-env")
    monkeypatch.setenv("GITHUB_ACTOR", "octocat")
    monkeypatch.setenv("OPENAI_API_KEY", "real-openai-key")
    monkeypatch.setenv("TEND_RUN_DIR", str(run_dir))
    monkeypatch.setenv("CODEX_PROXY_URL", "http://127.0.0.1:1234")
    monkeypatch.setenv("MODEL", "gpt-test")
    monkeypatch.setenv("EFFORT", effort)
    monkeypatch.setenv(
        "EXTRA_ARGS", "--skip-git-repo-check\n--config\nproject_doc_max_bytes=8192"
    )
    monkeypatch.setenv("PROMPT", "Review this")
    monkeypatch.setenv("BOT_NAME", "tend-bot")
    monkeypatch.setenv("BOT_ID", "123")
    monkeypatch.setenv("AUTH_MODE", "api-key")
    monkeypatch.setenv("TEND_INSIDE_SANDBOX", "1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    if memory_enabled:
        monkeypatch.setenv(
            "TEND_AUTO_MEMORY_DIRECTORY", "/var/tmp/tend-auto-memory.test"
        )
    calls: list[tuple[list[str], dict[str, object]]] = []
    _fake_supervise(monkeypatch, calls, 7)

    assert codex_runner.run_codex() == 7
    assert not stale_output.exists()
    [(launch, kwargs)] = calls
    assert kwargs["timeout_sec"] == 900
    child_env = kwargs["env"]
    assert isinstance(child_env, dict)
    assert child_env["BOT_NAME"] == "tend-bot"
    assert child_env["BOT_ID"] == "123"
    assert child_env["NO_PROXY"] == ""
    assert child_env["no_proxy"] == ""
    effort_config = next(
        arg for arg in launch if arg.startswith("model_reasoning_effort=")
    )
    assert tomllib.loads(effort_config)["model_reasoning_effort"] == effort
    assert launch == [
        "/opt/codex/bin/codex",
        "exec",
        "--skip-git-repo-check",
        "--config",
        "project_doc_max_bytes=8192",
        "--model",
        "gpt-test",
        "--dangerously-bypass-approvals-and-sandbox",
        "--trust",
        "--output-last-message",
        str(run_dir / "codex-final-message.md"),
        "--config",
        (
            "model_providers.tend-openai={ name = 'Tend OpenAI proxy', "
            "base_url = 'http://127.0.0.1:1234/v1', wire_api = 'responses' }"
        ),
        "--config",
        'model_provider="tend-openai"',
        "--config",
        'shell_environment_policy.set.NO_PROXY="127.0.0.1,localhost"',
        "--config",
        'shell_environment_policy.set.no_proxy="localhost,127.0.0.1"',
        "--config",
        'cli_auth_credentials_store="file"',
        "--config",
        "agents.max_concurrent_threads_per_session=9223372036854775807",
        "--config",
        "background_terminal_max_timeout=900000",
        *(["--config", "features.memories=false"] if memory_enabled else []),
        "--config",
        f"model_reasoning_effort={json.dumps(effort, ensure_ascii=False)}",
        "Review this",
    ]


def test_the_surface_probe_covers_every_option_the_launch_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`check-cli` is the only gate on a Codex CLI bump. An option the launch
    passes that it doesn't probe can be renamed with CI still green."""
    _, agent_home, _ = _set_sandbox_env(tmp_path, monkeypatch)
    monkeypatch.setenv("TEND_RUN_DIR", str(agent_home))
    monkeypatch.setenv("CODEX_PROXY_URL", "http://127.0.0.1:1234")
    monkeypatch.setenv("MODEL", "gpt-test")
    monkeypatch.setenv("EFFORT", "high")
    monkeypatch.setenv("AUTH_MODE", "api-key")
    monkeypatch.setenv("TEND_INSIDE_SANDBOX", "1")
    monkeypatch.setenv("TEND_AUTO_MEMORY_DIRECTORY", "/var/tmp/tend-auto-memory")
    calls: list[tuple[list[str], dict[str, object]]] = []
    _fake_supervise(monkeypatch, calls, 0)

    codex_runner.run_codex()

    [(launch, _)] = calls
    options = {arg for arg in launch if arg.startswith("--")}
    probed = {*codex_surface.REQUIRED_EXEC_FLAGS, *codex_surface.REQUIRED_EXEC_SWITCHES}
    assert options <= probed
    keys = {
        value.split("=", 1)[0]
        for flag, value in itertools.pairwise(launch)
        if flag == "--config"
    }
    assert keys <= {entry.split("=", 1)[0] for entry in codex_surface.REQUIRED_CONFIG}


@pytest.mark.parametrize("memory_enabled", [False, True])
def test_run_uses_staged_subscription_auth_without_responses_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_enabled: bool
) -> None:
    _, agent_home, _ = _set_sandbox_env(tmp_path, monkeypatch)
    run_dir = agent_home / "run"
    run_dir.mkdir()
    monkeypatch.setenv("TEND_RUN_DIR", str(run_dir))
    monkeypatch.delenv("MODEL", raising=False)
    monkeypatch.setenv("PROMPT", "Review this")
    monkeypatch.setenv("AUTH_MODE", "subscription")
    monkeypatch.setenv("TEND_INSIDE_SANDBOX", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "also-configured")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    if memory_enabled:
        monkeypatch.setenv(
            "TEND_AUTO_MEMORY_DIRECTORY", "/var/tmp/tend-auto-memory.test"
        )
    calls: list[tuple[list[str], dict[str, object]]] = []
    _fake_supervise(monkeypatch, calls, 0)

    assert codex_runner.run_codex() == 0
    [(launch, kwargs)] = calls
    assert kwargs["timeout_sec"] == 900
    child_env = kwargs["env"]
    assert isinstance(child_env, dict)
    assert child_env["NO_PROXY"] == "127.0.0.1,localhost"
    assert child_env["no_proxy"] == "localhost,127.0.0.1"
    assert launch == [
        "/opt/codex/bin/codex",
        "exec",
        "--dangerously-bypass-approvals-and-sandbox",
        "--trust",
        "--output-last-message",
        str(run_dir / "codex-final-message.md"),
        "--config",
        'cli_auth_credentials_store="file"',
        "--config",
        "agents.max_concurrent_threads_per_session=9223372036854775807",
        "--config",
        "background_terminal_max_timeout=900000",
        *(["--config", "features.memories=false"] if memory_enabled else []),
        "Review this",
    ]


def test_run_refuses_to_create_a_second_execution_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Seeded because `_set_sandbox_env` clears them below: with them set the
    # runner would proceed past the refusal, so that clearing is what the
    # assertion tests — absent the seeds it is vacuous on a bare runner.
    monkeypatch.setenv("TEND_INSIDE_SANDBOX", "1")
    monkeypatch.setenv("AUTH_MODE", "api-key")
    _set_sandbox_env(tmp_path, monkeypatch)

    with pytest.raises(RuntimeError, match="only inside the sandbox lifecycle"):
        codex_runner.run_codex()


def _run_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, agent_home, _ = _set_sandbox_env(tmp_path, monkeypatch)
    run_dir = agent_home / "run"
    run_dir.mkdir()
    monkeypatch.setenv("TEND_RUN_DIR", str(run_dir))
    monkeypatch.setenv("PROMPT", "Review this")
    monkeypatch.setenv("AUTH_MODE", "subscription")
    monkeypatch.setenv("TEND_INSIDE_SANDBOX", "1")


def test_run_exports_when_the_bound_stops_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A CI poll reads ``TEND_DEADLINE`` to hand back before the bound."""
    _run_env(tmp_path, monkeypatch)
    calls: list[tuple[list[str], dict[str, object]]] = []
    _fake_supervise(monkeypatch, calls, 0)

    assert codex_runner.run_codex() == 0
    [(_launch, kwargs)] = calls
    child_env = kwargs["env"]
    assert isinstance(child_env, dict)
    assert -5 <= int(child_env["TEND_DEADLINE"]) - 900 - time.time() <= 1


def test_run_fails_when_the_bound_stops_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run_env(tmp_path, monkeypatch)
    _fake_supervise(monkeypatch, [], None)

    assert codex_runner.run_codex() == 1
    out = capsys.readouterr().out
    assert "Supervisor: status=timeout elapsed=1s codex_exit=none" in out
    assert "::error::Codex run exceeded 900s timeout" in out
