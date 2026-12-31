"""Unit coverage for sandbox setup policy that does not need a second UID."""

from __future__ import annotations

import os
import pwd
from pathlib import Path

import pytest
import setup_sandbox


def _paths(tmp_path: Path) -> setup_sandbox.Paths:
    runner_home = tmp_path / "runner"
    workspace = runner_home / "work/repo/repo"
    workspace.mkdir(parents=True)
    runner_temp = runner_home / "work/_temp"
    runner_temp.mkdir(parents=True)
    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    private_dir = runtime_root / "private"
    private_dir.mkdir(mode=0o700)
    action = tmp_path / "action"
    action.mkdir()
    uv = tmp_path / "uv"
    uv.mkdir()
    return setup_sandbox.Paths(
        workspace=workspace.resolve(),
        runner_temp=runner_temp.resolve(),
        runtime_root=runtime_root.resolve(),
        private_dir=private_dir.resolve(),
        action_path=action.resolve(),
        tend_uv_dir=uv.resolve(),
        github_env=tmp_path / "github-env",
        runner_home=runner_home.resolve(),
    )


@pytest.mark.parametrize(
    "job_path",
    [
        "/home/runner/.cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "/consumer/tools",
    ],
)
def test_agent_path_carries_the_job_path_entry_for_entry(job_path: str) -> None:
    assert setup_sandbox.agent_path(job_path) == [
        *job_path.split(os.pathsep),
        # Last, so consumer tools and system paths stay ahead of anything in
        # the sandbox user's home.
        str(setup_sandbox.AGENT_HOME / ".local/bin"),
        str(setup_sandbox.TEND_AGENT_UV_DIR),
    ]


def test_agent_path_never_repeats_an_entry() -> None:
    entries = setup_sandbox.agent_path("/usr/bin:/usr/bin:/bin")

    assert entries.count("/usr/bin") == 1


def test_agent_state_stays_out_of_the_view() -> None:
    """Tend reads these back after the reap, so they cannot follow `HOME`."""
    assignments = setup_sandbox.base_agent_env("/usr/bin", None)

    assert f"HOME={setup_sandbox.AGENT_HOME}" in assignments
    assert f"CLAUDE_CONFIG_DIR={setup_sandbox.CLAUDE_CONFIG_DIR}" in assignments
    assert f"CODEX_HOME={setup_sandbox.CODEX_HOME}" in assignments
    assert f"TMPDIR={setup_sandbox.AGENT_TMP_DIR}" in assignments
    assert f"XDG_RUNTIME_DIR={setup_sandbox.AGENT_RUNTIME_DIR}" in assignments
    assert setup_sandbox.CLAUDE_CONFIG_DIR.is_relative_to(setup_sandbox.AGENT_HOME)
    assert setup_sandbox.CODEX_HOME.is_relative_to(setup_sandbox.AGENT_HOME)
    assert setup_sandbox.TEND_RUN_DIR.is_relative_to(setup_sandbox.AGENT_HOME)
    assert setup_sandbox.AGENT_RUNTIME_DIR.is_relative_to(setup_sandbox.AGENT_HOME)


def test_github_only_agent_environment_has_no_model_credential() -> None:
    assignments = setup_sandbox.base_agent_env("/usr/bin", None)

    assert not any(
        line.startswith(("ANTHROPIC_API_KEY=", "CLAUDE_CODE_OAUTH_TOKEN="))
        for line in assignments
    )
    # The job's own, so the agent's checkout is the one the workflow made.
    assert not any(line.startswith("GITHUB_WORKSPACE=") for line in assignments)
    assert "NO_PROXY=localhost,127.0.0.1,::1" in assignments


def test_tend_secrets_never_live_where_the_agent_can_read_them(
    tmp_path: Path,
) -> None:
    """The proxy's confdir holds its CA private key; the agent reads the
    runner's home as the runner."""
    paths = _paths(tmp_path)

    for path in (paths.confdir, paths.proxy_log):
        assert path.is_relative_to(paths.private_dir)
        assert not path.is_relative_to(paths.runner_home)


def test_proxy_runs_the_locked_closure_isolated_from_consumer_configuration(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    command = setup_sandbox.mitmdump_command(paths, ["--version"])

    assert command == [
        str(paths.tend_uv_dir / "uv"),
        "run",
        "--no-config",
        "--no-python-downloads",
        "--python",
        "/usr/bin/python3",
        "--project",
        str(paths.action_path),
        "--frozen",
        "--no-build",
        "--only-group",
        "proxy",
        "mitmdump",
        "--version",
    ]


def test_proxy_uses_its_cache_without_consumer_uv_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    monkeypatch.setenv("UV_NO_SYNC", "1")
    monkeypatch.setenv("UV_PYTHON", "consumer-python")
    monkeypatch.setenv("UV_CACHE_DIR", "/runner/tend-proxy-uv")
    monkeypatch.setenv("PATH", "/consumer/bin:/usr/bin")
    monkeypatch.setenv("TEND_GH_TOKEN", "test-token")

    environment = setup_sandbox.proxy_environment(paths)

    assert {k: v for k, v in environment.items() if k.startswith("UV_")} == {
        "UV_CACHE_DIR": "/runner/tend-proxy-uv",
        # The installed closure stays where the agent can't reach it.
        "UV_PROJECT_ENVIRONMENT": str(paths.private_dir / "tend-proxy-venv"),
    }
    assert environment["PATH"] == "/consumer/bin:/usr/bin"
    assert environment["TEND_GH_TOKEN"] == "test-token"


def test_a_checkout_outside_the_runner_home_is_refused_by_name(
    tmp_path: Path,
) -> None:
    """The view covers the home; a self-hosted work folder elsewhere is not."""
    inside = _paths(tmp_path)
    setup_sandbox.require_checkout_in_view(inside)

    elsewhere = tmp_path / "opt/actions-runner/_work/repo/repo"
    elsewhere.mkdir(parents=True)
    outside = setup_sandbox.Paths(**{**vars(inside), "workspace": elsewhere.resolve()})
    with pytest.raises(ValueError) as refused:
        setup_sandbox.require_checkout_in_view(outside)
    assert str(elsewhere.resolve()) in str(refused.value)
    assert str(inside.runner_home) in str(refused.value)
    assert "self-hosted" in str(refused.value)


def test_runner_home_does_not_trust_an_empty_environment_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", "")

    assert (
        setup_sandbox.runner_home() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    )


def _git(workspace: Path, *args: str) -> str:
    return setup_sandbox.command(
        ["git", "-C", str(workspace), *args], capture=True
    ).stdout


def _persist_checkout_credentials(paths: setup_sandbox.Paths) -> Path:
    """Leave the credential state `actions/checkout` persists in a job."""
    _git(paths.workspace, "init", "-q")
    credentials = paths.runner_temp / "git-credentials-0123.config"
    credentials.write_text("[http]\n\textraheader = AUTHORIZATION: basic dummy\n")
    config = ["config", "--local"]
    _git(
        paths.workspace,
        *config,
        "http.https://github.com/.extraheader",
        "AUTHORIZATION: basic dummy",
    )
    # The same `includeIf` key can carry several values, one per checkout
    # that persisted credentials into this repository.
    key = f"includeIf.gitdir:{paths.workspace}/.git.path"
    _git(paths.workspace, *config, "--add", key, str(credentials))
    _git(paths.workspace, *config, "--add", key, str(credentials))
    _git(
        paths.workspace,
        *config,
        "includeIf.gitdir:/github/workspace/.git.path",
        str(credentials),
    )
    return credentials


def _sudo_as_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*args: str, **kwargs: object) -> object:
        kwargs.pop("user", None)
        return setup_sandbox.command(list(args), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(setup_sandbox, "sudo", run)


def test_checkout_credentials_are_stripped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent reads the runner's home, checkout included, through the view."""
    paths = _paths(tmp_path)
    credentials = _persist_checkout_credentials(paths)
    _sudo_as_runner(monkeypatch)

    assert setup_sandbox.strip_checkout_credentials(paths)

    listing = _git(paths.workspace, "config", "--local", "--list").lower()
    assert "extraheader" not in listing
    assert "includeif" not in listing
    assert not credentials.exists()


def test_a_credential_left_in_place_fails_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    _git(paths.workspace, "init", "-q")
    # Only github.com's header is unset; any other host's must stop setup
    # rather than reach the agent.
    _git(
        paths.workspace,
        "config",
        "--local",
        "http.https://ghe.example.com/.extraheader",
        "AUTHORIZATION: basic dummy",
    )
    _sudo_as_runner(monkeypatch)

    assert not setup_sandbox.strip_checkout_credentials(paths)


def test_the_sandbox_user_is_created_from_an_empty_skeleton(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hosted images seed /etc/skel with toolchains; copying them costs 20-30 s."""
    created: list[tuple[str, ...]] = []
    skeleton_contents: list[list[Path]] = []

    def command(argv: list[str], **_: object) -> object:
        return type("Done", (), {"returncode": 0 if created else 1, "stdout": "1002"})

    def sudo(*args: str, **_: object) -> None:
        created.append(args)
        skeleton = Path(args[args.index("-k") + 1])
        skeleton_contents.append(list(skeleton.iterdir()))

    monkeypatch.setattr(setup_sandbox, "command", command)
    monkeypatch.setattr(setup_sandbox, "sudo", sudo)
    setup_sandbox.ensure_sandbox_user()

    assert len(created) == 1
    assert created[0][0] == "useradd" and "-m" in created[0]
    assert skeleton_contents == [[]]
