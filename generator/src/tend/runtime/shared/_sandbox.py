"""Compose the environment at the single runner-to-sandbox boundary.

The outer supervisor crosses the UID boundary once, with exactly this environment
and nothing inherited, and every command inside the lifecycle inherits it
unchanged. Trusted preparation commands that run before the launch use
:func:`agent_env` and receive no GitHub context.

The agent gets the job's own environment, so whatever ``setup:`` exported
crosses without Tend naming it, except in the namespaces the runner owns.
:data:`WITHHELD_PREFIXES` drops ``ACTIONS_*`` (the runner's service channel) and
``INPUT_*`` (an action's inputs) outright. ``GITHUB_*`` crosses only for the
names in :data:`GITHUB_CONTEXT`, GitHub's documented default variables that
describe the run. That namespace also holds the real ``GITHUB_TOKEN`` and the
file-command paths through which a step reaches later ones, and GitHub extends
it, so a name nobody has reviewed stays out: a stale list costs the agent
context, never a credential. The agent env file comes after the job's, so its
proxy routing and dummy credentials win, and a ``GITHUB_*`` name it defines
crosses with its value.
"""

from __future__ import annotations

import os
from pathlib import Path

WITHHELD_PREFIXES = ("ACTIONS_", "INPUT_")

# GitHub's documented default variables that carry neither a credential nor a
# file-command path. GITHUB_TOKEN, GITHUB_ENV, GITHUB_PATH, GITHUB_OUTPUT,
# GITHUB_STATE and GITHUB_STEP_SUMMARY are the ones left out.
GITHUB_CONTEXT = frozenset(
    {
        "GITHUB_ACTION",
        "GITHUB_ACTION_PATH",
        "GITHUB_ACTION_REPOSITORY",
        "GITHUB_ACTIONS",
        "GITHUB_ACTOR",
        "GITHUB_ACTOR_ID",
        "GITHUB_API_URL",
        "GITHUB_BASE_REF",
        "GITHUB_EVENT_NAME",
        "GITHUB_EVENT_PATH",
        "GITHUB_GRAPHQL_URL",
        "GITHUB_HEAD_REF",
        "GITHUB_JOB",
        "GITHUB_REF",
        "GITHUB_REF_NAME",
        "GITHUB_REF_PROTECTED",
        "GITHUB_REF_TYPE",
        "GITHUB_REPOSITORY",
        "GITHUB_REPOSITORY_ID",
        "GITHUB_REPOSITORY_OWNER",
        "GITHUB_REPOSITORY_OWNER_ID",
        "GITHUB_RETENTION_DAYS",
        "GITHUB_RUN_ATTEMPT",
        "GITHUB_RUN_ID",
        "GITHUB_RUN_NUMBER",
        "GITHUB_SERVER_URL",
        "GITHUB_SHA",
        "GITHUB_TRIGGERING_ACTOR",
        "GITHUB_WORKFLOW",
        "GITHUB_WORKFLOW_REF",
        "GITHUB_WORKFLOW_SHA",
        "GITHUB_WORKSPACE",
    }
)


def _crosses(name: str) -> bool:
    """Whether the job's *name* reaches the agent's launch environment."""
    if name.startswith(WITHHELD_PREFIXES):
        return False
    if name.startswith("GITHUB_"):
        return name in GITHUB_CONTEXT
    return True


def agent_env(agent_env_file: str | os.PathLike[str]) -> list[str]:
    """Read the fixed sandbox environment as ``NAME=VALUE`` arguments."""
    # Split on newlines alone, and read without newline translation: the file
    # holds one assignment per \n, and a \r, \v or U+2028 in a value (the
    # job's PATH among them) belongs to that value. Split anywhere else, one
    # NAME=VALUE becomes two `env` arguments, and `env` execs a trailing
    # argument that is not an assignment as the command to run.
    with Path(agent_env_file).open(encoding="utf-8", newline="") as handle:
        lines = handle.read().split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def launch_env(agent_env_file: str | os.PathLike[str]) -> list[str]:
    """The ``NAME=VALUE`` entries for the agent's launch, file last.

    Reads the environment when called, so call it in the step that forwards it.
    """
    lines = agent_env(agent_env_file)
    # A name the file defines stays out of the job half, so the real value a
    # dummy replaces is never written into the launch environment file.
    defined = {line.split("=", 1)[0] for line in lines}
    return [
        f"{name}={value}"
        for name, value in os.environ.items()
        if name not in defined and _crosses(name)
    ] + lines
