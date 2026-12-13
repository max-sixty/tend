"""Verify the pinned Codex CLI contract used by Tend's composite action.

This credential-free CI probe covers the undocumented surfaces that can break
all Codex jobs during a version bump: access-only ChatGPT auth, ``codex exec``
flags and config, and installed plugin skills. Live model
behavior needs a separate authenticated integration test.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
from pathlib import Path

from tend.runtime.codex import codex_subscription_auth

REQUIRED_EXEC_FLAGS = (
    "--model",
    "--sandbox",
    "--output-last-message",
    "--config",
)
REQUIRED_EXEC_SWITCHES = (
    "--json",
    "--skip-git-repo-check",
    "--trust",
    "--dangerously-bypass-approvals-and-sandbox",
)
# Every `-c` key the agent launch passes, with the value it passes where that
# value is fixed. Codex rejects an unknown `-c` key before the session starts,
# so a key a CLI bump renames or retires fails every Codex job.
REQUIRED_CONFIG = (
    'model_reasoning_effort="low"',
    'cli_auth_credentials_store="file"',
    "agents.max_concurrent_threads_per_session=9223372036854775807",
    "background_terminal_max_timeout=1000",
    "features.memories=false",
    'model_provider="tend-openai"',
    (
        "model_providers.tend-openai={ name = 'probe', "
        "base_url = 'http://127.0.0.1:1/v1', wire_api = 'responses' }"
    ),
    'shell_environment_policy.set.NO_PROXY=""',
    'shell_environment_policy.set.no_proxy=""',
)
# Codex reports a `-c` key outside its accepted set with this, without the
# config-load prefix below.
UNKNOWN_CONFIG_ERROR = "unknown configuration field"
# Codex prefixes a config load failure, such as a wrong type, with this. A
# renamed key does not always read as unknown: `agents` flattens unknown keys
# into agent roles, so a renamed `agents.max_concurrent_threads_per_session`
# fails as a type error instead.
CONFIG_LOAD_ERROR = "Error loading config.toml:"
CONFIG_REJECTED = (UNKNOWN_CONFIG_ERROR, CONFIG_LOAD_ERROR)


class SurfaceError(RuntimeError):
    """The installed Codex CLI no longer satisfies Tend's contract."""


def _run(
    codex: str,
    *args: str,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
    stderr: int | None = subprocess.STDOUT,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [codex, *args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=stderr,
        text=True,
        check=False,
    )
    if check and result.returncode != 0:
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        command = " ".join(("codex", *args))
        raise SurfaceError(f"{command} exited {result.returncode}")
    return result


def _probe_consumer_auth(codex: str, codex_home: Path, env: dict[str, str]) -> None:
    payload = (
        base64.urlsafe_b64encode(
            json.dumps({"email": "probe@example.invalid"}).encode()
        )
        .decode()
        .rstrip("=")
    )
    consumer = codex_subscription_auth.consumer_auth(
        {
            "auth_mode": "chatgpt",
            "tokens": {
                "access_token": "access-only-probe",
                "refresh_token": "probe-refresh",
                "id_token": f"e30.{payload}.c2ln",
                "account_id": "probe-account",
            },
        }
    )
    auth_file = codex_home / "auth.json"
    codex_subscription_auth.prepare(
        codex_auth_json=json.dumps(consumer),
        openai_api_key="",
        destination=auth_file,
    )
    before = auth_file.read_bytes()
    output = _run(codex, "login", "status", env=env).stdout
    if "Logged in using ChatGPT" not in output:
        raise SurfaceError("codex login status did not load access-only ChatGPT auth")
    if auth_file.read_bytes() != before:
        raise SurfaceError("codex login status rewrote access-only ChatGPT auth")


def _probe_exec_flags(codex: str, env: dict[str, str]) -> None:
    help_text = _run(codex, "exec", "--help", env=env).stdout
    missing = [flag for flag in REQUIRED_EXEC_FLAGS if f"{flag} <" not in help_text]
    missing.extend(flag for flag in REQUIRED_EXEC_SWITCHES if flag not in help_text)
    if missing:
        raise SurfaceError(
            "codex exec is missing required options: " + ", ".join(missing)
        )


def _probe_plugin(codex: str, repository: Path, env: dict[str, str]) -> None:
    _run(codex, "plugin", "marketplace", "add", str(repository), env=env)
    # The probe uses the JSON report to inspect the installed skills. Codex's
    # warnings go to the log without contaminating that report.
    output = _run(
        codex, "plugin", "add", "--json", "tend-ci-runner@tend", env=env, stderr=None
    ).stdout
    print(output, end="" if output.endswith("\n") else "\n")
    try:
        root = Path(json.loads(output)["installedPath"])
    except (ValueError, KeyError, TypeError) as error:
        raise SurfaceError(
            "codex plugin add --json no longer reports installedPath"
        ) from error
    if not (root / "skills" / "triage" / "SKILL.md").is_file():
        raise SurfaceError("the installed tend-ci-runner plugin is incomplete")


def _probe_config(codex: str, env: dict[str, str]) -> None:
    # Without a rejected unknown key, the accepted-key loop below proves nothing.
    with tempfile.TemporaryDirectory() as directory:
        cwd = Path(directory)
        unknown = _run(
            codex,
            "exec",
            "-c",
            'model_reasoning_effortZZZ="low"',
            "x",
            cwd=cwd,
            env=env,
            check=False,
        ).stdout
        if UNKNOWN_CONFIG_ERROR not in unknown:
            raise SurfaceError("codex exec no longer rejects unknown -c keys")
        for key in REQUIRED_CONFIG:
            known = _run(
                codex,
                "exec",
                "-c",
                key,
                "x",
                cwd=cwd,
                env=env,
                check=False,
            ).stdout
            if any(marker in known for marker in CONFIG_REJECTED):
                raise SurfaceError(f"codex no longer accepts the {key} config key")


def verify(repository: Path, codex: str = "codex") -> None:
    """Run every credential-free compatibility probe against ``codex``."""
    with tempfile.TemporaryDirectory() as directory:
        codex_home = Path(directory)
        env = os.environ.copy()
        env["CODEX_HOME"] = directory
        env.pop("OPENAI_API_KEY", None)
        env.pop("CODEX_API_KEY", None)
        _probe_consumer_auth(codex, codex_home, env)
        _probe_exec_flags(codex, env)
        _probe_plugin(codex, repository, env)
        _probe_config(codex, env)


def main() -> int:
    try:
        verify(Path.cwd())
    except SurfaceError as exc:
        print(f"::error::{exc}")
        return 1
    return 0
