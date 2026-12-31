"""Prepare the non-sudo agent user and its credential-injecting proxy.

This program runs as the privileged Actions runner. It creates the
``tend-sandbox`` account, composes the environment the agent launches with, and
starts mitmproxy holding the real GitHub credential and, for Claude, the real
model credential. The agent receives only dummies. The proxy's confdir holds
its CA private key, so it lives under ``TEND_PRIVATE_DIR``, outside the home
the agent sees through the view.
"""

from __future__ import annotations

import os
import pwd
import re
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

SANDBOX = "tend-sandbox"
AGENT_HOME = Path(f"/home/{SANDBOX}")
PROXY_PORT = 8899
PROXY_URL = f"http://127.0.0.1:{PROXY_PORT}"
#: The agent's loopback is its own network namespace's, so a server it starts
#: there is reached directly and never through the proxy.
NO_PROXY = "localhost,127.0.0.1,::1"
PROXY_CA_CERT = Path("/usr/local/share/ca-certificates/tend-proxy.crt")
TEND_RUN_DIR = AGENT_HOME / "run"
AGENT_TMP_DIR = AGENT_HOME / "tmp"
#: The runner's own ``XDG_RUNTIME_DIR`` is a ``0700`` directory the sandbox
#: user cannot open; tools such as the .NET SDK refuse any other mode.
AGENT_RUNTIME_DIR = AGENT_HOME / "xdg-runtime"
TEND_AGENT_UV_DIR = AGENT_HOME / ".tend-uv/bin"
#: Harness state stays in the sandbox's own home: runner-side steps stage it
#: before the view exists and read the session log after it is gone.
CLAUDE_CONFIG_DIR = AGENT_HOME / ".claude"
CODEX_HOME = AGENT_HOME / ".codex"
ALLOW_HOSTS = (
    r"^((api\.|codeload\.|uploads\.)?github\.com|raw\.githubusercontent\.com|"
    r"api\.anthropic\.com)(:[0-9]+)?$"
)
GITHUB_DUMMY = "ghp_tendproxydummy000000000000000000000"
OAUTH_DUMMY = "sk-ant-oat01-tendproxydummy0000000000000000000000000000"
API_KEY_DUMMY = "sk-ant-api03-tendproxydummy0000000000000000000000000000"


def log(message: str) -> None:
    print(f"[setup-sandbox] {message}", flush=True)


def error(message: str) -> int:
    print(f"::error::{message}", flush=True)
    return 1


def command(
    argv: list[str],
    *,
    check: bool = True,
    capture: bool = False,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one trusted system command from an explicit argv."""
    return subprocess.run(
        argv,
        text=True,
        capture_output=capture,
        env=env,
        check=check,
    )


def sudo(
    *args: str,
    user: str | None = None,
    check: bool = True,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    argv = ["sudo"]
    if user:
        argv.extend(["-u", user])
    argv.extend(args)
    return command(argv, check=check, capture=capture)


def resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve(strict=False)


@dataclass(frozen=True)
class Paths:
    workspace: Path
    runner_temp: Path
    runtime_root: Path
    private_dir: Path
    action_path: Path
    tend_uv_dir: Path
    github_env: Path
    runner_home: Path

    @property
    def agent_env_file(self) -> Path:
        return self.runtime_root / "agent-env"

    @property
    def confdir(self) -> Path:
        return self.private_dir / "tend-proxy"

    @property
    def proxy_log(self) -> Path:
        return self.private_dir / "tend-proxy.log"


def agent_path(runner_tool_path: str) -> list[str]:
    """The sandbox PATH: the job's own, with Tend's sandbox-home dirs last."""
    # Last, so consumer tools and system paths take precedence over anything in
    # the sandbox user's home (which persists across jobs on self-hosted
    # runners).
    return list(
        dict.fromkeys(
            [
                *filter(None, runner_tool_path.split(os.pathsep)),
                str(AGENT_HOME / ".local/bin"),
                str(TEND_AGENT_UV_DIR),
            ]
        )
    )


def base_agent_env(path: str, anthropic_dummy: tuple[str, str] | None) -> list[str]:
    """Return the newline-delimited assignments laid over the job environment.

    ``HOME`` and ``XDG_*`` name the sandbox's own home, because the runner-side
    install steps hand these to ``sudo -u tend-sandbox`` before the view exists
    (and the runner's ``XDG_CONFIG_HOME`` would leak through ``sudo``). The
    supervisor points them at the job's home at the launch.
    """
    values = {
        "HOME": str(AGENT_HOME),
        "PATH": path,
        "CLAUDE_CONFIG_DIR": str(CLAUDE_CONFIG_DIR),
        "CODEX_HOME": str(CODEX_HOME),
        "XDG_CONFIG_HOME": str(AGENT_HOME / ".config"),
        "XDG_CACHE_HOME": str(AGENT_HOME / ".cache"),
        "XDG_DATA_HOME": str(AGENT_HOME / ".local/share"),
        "XDG_STATE_HOME": str(AGENT_HOME / ".local/state"),
        "XDG_RUNTIME_DIR": str(AGENT_RUNTIME_DIR),
        "HTTPS_PROXY": PROXY_URL,
        "HTTP_PROXY": PROXY_URL,
        "https_proxy": PROXY_URL,
        "http_proxy": PROXY_URL,
        "NO_PROXY": NO_PROXY,
        "no_proxy": NO_PROXY,
        "NODE_EXTRA_CA_CERTS": str(PROXY_CA_CERT),
        "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
        "REQUESTS_CA_BUNDLE": "/etc/ssl/certs/ca-certificates.crt",
        "GH_TOKEN": GITHUB_DUMMY,
        "GITHUB_TOKEN": GITHUB_DUMMY,
        "CLAUDE_CODE_REMOTE": "1",
        # The action installs a pinned `claude`; a background update would
        # swap a later invocation in the job onto whatever is newest.
        "DISABLE_AUTOUPDATER": "1",
        "TMPDIR": str(AGENT_TMP_DIR),
    }
    if anthropic_dummy:
        values[anthropic_dummy[0]] = anthropic_dummy[1]
    return [f"{name}={value}" for name, value in values.items()]


def write_agent_environment(
    *, paths: Paths, path_entries: list[str], anthropic_dummy: tuple[str, str] | None
) -> str:
    sandbox_path = os.pathsep.join(path_entries)
    assignments = base_agent_env(sandbox_path, anthropic_dummy)
    paths.agent_env_file.write_text("\n".join(assignments) + "\n", encoding="utf-8")
    exports = {
        "SANDBOX": SANDBOX,
        "AGENT_HOME": str(AGENT_HOME),
        "TEND_AGENT_UV_DIR": str(TEND_AGENT_UV_DIR),
        "TEND_PROXY_PORT": str(PROXY_PORT),
        "TEND_RUN_DIR": str(TEND_RUN_DIR),
        "TEND_AGENT_TMP_DIR": str(AGENT_TMP_DIR),
        "AGENT_ENV_FILE": str(paths.agent_env_file),
        "TEND_RUNNER_HOME": str(paths.runner_home),
    }
    with paths.github_env.open("a", encoding="utf-8") as stream:
        for name, value in exports.items():
            stream.write(f"{name}={value}\n")
    return sandbox_path


def ensure_sandbox_user() -> None:
    exists = command(["id", SANDBOX], check=False, capture=True).returncode == 0
    if not exists:
        log(f"creating user {SANDBOX}")
        # An empty skeleton: hosted runner images seed /etc/skel with
        # toolchains (~800 MB of .rustup, .dotnet, .cargo, .nvm), and copying
        # them from a cold disk takes 20-30 s. Nothing reads the copy: the
        # agent's HOME is the job's home, through the view.
        with tempfile.TemporaryDirectory() as skeleton:
            sudo(
                "useradd",
                "-m",
                "-k",
                skeleton,
                "-s",
                "/bin/bash",
                SANDBOX,
            )
    uid = command(["id", "-u", SANDBOX], capture=True).stdout.strip()
    log(f"user {SANDBOX} uid={uid}")


def prepare_agent_home() -> None:
    """Create the sandbox-owned directories outside the view."""
    for directory in (TEND_RUN_DIR, AGENT_TMP_DIR, CLAUDE_CONFIG_DIR, CODEX_HOME):
        sudo("mkdir", "-p", str(directory), user=SANDBOX)
    sudo("mkdir", "-p", "-m", "700", str(AGENT_RUNTIME_DIR), user=SANDBOX)
    log(f"run dir {TEND_RUN_DIR}")


def strip_checkout_credentials(paths: Paths) -> bool:
    """Remove every persisted checkout credential and verify none resolves."""
    git = ["git", "-C", str(paths.workspace), "config", "--local"]
    command(
        [*git, "--unset-all", "http.https://github.com/.extraheader"],
        check=False,
        capture=True,
    )
    includes = command(
        [*git, "--name-only", "--get-regexp", r"^includeif\."],
        check=False,
        capture=True,
    ).stdout.splitlines()
    for key in includes:
        if key:
            command([*git, "--unset-all", key], check=False, capture=True)
    sudo(
        "find",
        str(paths.runner_temp),
        "-maxdepth",
        "2",
        "-name",
        "git-credentials-*",
        "-delete",
        check=False,
        capture=True,
    )

    listing = command([*git, "--list"], check=False, capture=True).stdout
    residual = [
        line
        for line in listing.splitlines()
        if re.search(r"extraheader=|^includeif\.gitdir", line, re.IGNORECASE)
    ]
    if residual:
        error(
            "failed to neutralize the persisted git credential in "
            f"{paths.workspace}/.git/config"
        )
        print(*residual, sep="\n")
        return False
    log("neutralized persisted git credentials")
    return True


def _show_proxy_log(path: Path) -> None:
    try:
        sys.stdout.write(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        pass


def mitmdump_command(paths: Paths, args: list[str]) -> list[str]:
    """Run mitmdump from the proxy group's closure in the action's ``uv.lock``.

    ``--frozen`` installs the locked versions and checks every distribution
    against the lock's hashes, so nothing the process holding the real
    credentials imports is resolved at job time. ``--no-build`` refuses an sdist,
    whose build backend the lock doesn't pin.
    """
    return [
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
        *args,
    ]


def proxy_environment(paths: Paths) -> dict[str, str]:
    """Install the locked proxy independently of the consumer's uv settings.

    The action supplies ``UV_CACHE_DIR`` and places the venv in the private
    dir via ``UV_PROJECT_ENVIRONMENT`` (out of the agent's reach and gone with
    the runtime root); all other uv controls belong to the consumer's own
    commands.
    """
    return {
        **{
            name: value
            for name, value in os.environ.items()
            if not name.startswith("UV_") or name == "UV_CACHE_DIR"
        },
        "UV_PROJECT_ENVIRONMENT": str(paths.private_dir / "tend-proxy-venv"),
    }


def start_proxy(paths: Paths) -> bool:
    paths.confdir.mkdir(parents=True, exist_ok=True)
    paths.confdir.chmod(0o700)
    environment = proxy_environment(paths)
    command(mitmdump_command(paths, ["--version"]), env=environment)
    log("starting proxy")
    proxy_log = paths.proxy_log.open("wb")
    process = subprocess.Popen(
        mitmdump_command(
            paths,
            [
                "-s",
                str(paths.action_path / "proxy/inject_credentials.py"),
                "--listen-host",
                "127.0.0.1",
                "--listen-port",
                str(PROXY_PORT),
                "--set",
                f"confdir={paths.confdir}",
                "--allow-hosts",
                ALLOW_HOSTS,
            ],
        ),
        stdin=subprocess.DEVNULL,
        stdout=proxy_log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=environment,
    )
    proxy_log.close()

    ready = False
    for _ in range(60):
        if process.poll() is not None:
            break
        try:
            with socket.create_connection(("127.0.0.1", PROXY_PORT), timeout=0.2):
                ready = True
                break
        except OSError:
            time.sleep(0.5)
    if not ready:
        error(f"mitmdump never accepted a connection on {PROXY_PORT}")
        _show_proxy_log(paths.proxy_log)
        return False

    generated_ca = paths.confdir / "mitmproxy-ca-cert.pem"
    if not generated_ca.is_file():
        error("proxy CA not generated; mitmdump failed to start")
        _show_proxy_log(paths.proxy_log)
        return False
    sudo("cp", str(generated_ca), str(PROXY_CA_CERT))
    sudo("update-ca-certificates", capture=True)
    log(f"proxy up at {PROXY_URL}; CA trusted")
    return True


def required_path(name: str) -> Path:
    value = os.environ.get(name, "")
    if not value:
        raise ValueError(f"{name} is unset")
    return resolved(value)


def runner_home() -> Path:
    """Return the runner account's home without trusting the job environment."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


def require_checkout_in_view(paths: Paths) -> None:
    """Refuse a checkout the copy-on-write view cannot cover.

    The view is an overlay of the runner account's home, so a checkout outside
    it would be read-only to the agent, and the launch would fail later, in the
    sandbox, on a probe that cannot say why.
    """
    if not paths.workspace.is_relative_to(paths.runner_home):
        raise ValueError(
            f"the job's checkout ({paths.workspace}) is outside the runner "
            f"account's home ({paths.runner_home}). The agent works in the "
            "checkout through a copy-on-write view of that home, so a "
            "self-hosted runner whose work folder is elsewhere is not "
            "supported yet; configure the runner's work folder under its home"
        )


def main() -> int:
    if not os.environ.get("TEND_GH_TOKEN"):
        return error("TEND_GH_TOKEN is unset; cannot start the credential proxy")
    workspace_value = os.environ.get("GITHUB_WORKSPACE", "")
    if not workspace_value or not Path(workspace_value).is_dir():
        return error("GITHUB_WORKSPACE must name the job's checkout")

    try:
        paths = Paths(
            workspace=resolved(workspace_value),
            runner_temp=required_path("RUNNER_TEMP"),
            runtime_root=required_path("TEND_RUNTIME_ROOT"),
            private_dir=required_path("TEND_PRIVATE_DIR"),
            action_path=required_path("ACTION_PATH"),
            tend_uv_dir=required_path("TEND_UV_DIR"),
            github_env=required_path("GITHUB_ENV"),
            runner_home=runner_home(),
        )
        require_checkout_in_view(paths)
    except ValueError as problem:
        return error(str(problem))

    ensure_sandbox_user()
    prepare_agent_home()
    github_only = os.environ.get("TEND_GITHUB_ONLY") == "1"
    if github_only:
        os.environ.pop("TEND_ANTHROPIC_OAUTH_TOKEN", None)
        os.environ.pop("TEND_ANTHROPIC_API_KEY", None)
        anthropic_dummy = None
    elif os.environ.get("TEND_ANTHROPIC_OAUTH_TOKEN"):
        os.environ.pop("TEND_ANTHROPIC_API_KEY", None)
        anthropic_dummy = ("CLAUDE_CODE_OAUTH_TOKEN", OAUTH_DUMMY)
    else:
        anthropic_dummy = ("ANTHROPIC_API_KEY", API_KEY_DUMMY)

    sandbox_path = write_agent_environment(
        paths=paths,
        path_entries=agent_path(os.environ["PATH"]),
        anthropic_dummy=anthropic_dummy,
    )
    log(f"sandbox PATH: {sandbox_path}")

    if not strip_checkout_credentials(paths):
        return 1
    if not start_proxy(paths):
        return 1
    auth = "GitHub" if github_only else "GitHub + Anthropic"
    log(f"done; agent runs as {SANDBOX}, {auth} auth via the proxy")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as problem:
        if problem.stderr:
            sys.stderr.write(problem.stderr)
        raise SystemExit(problem.returncode or 1) from None
