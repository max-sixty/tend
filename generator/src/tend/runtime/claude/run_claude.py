"""Runs the agent and decides the step's verdict.

Inside the shared sandbox lifecycle, composes the agent's settings and launch env,
supervises it to exit or timeout, then turns the finished stream-json into the
step's exit code and ``::error::`` annotation.

Reads (env): ``AGENT_HOME``, ``TEND_RUN_DIR``,
``GITHUB_WORKSPACE``, ``TEND_MODEL``,
``TEND_EFFORT``, ``TEND_ARGS``, ``TEND_ALLOWED_TOOLS``,
``TEND_SYSTEM_PROMPT``, ``TEND_PROMPT``, ``TEND_TIMEOUT_SEC``,
``SHOW_FULL_OUTPUT``, ``BOT_NAME``, ``BOT_ID``, optional
``TEND_AUTO_MEMORY_SETTINGS``, ``CLAUDE_CODE_SUBPROCESS_ENV_SCRUB``, plus the
``GITHUB_*`` context from Actions. ``GITHUB_STEP_SUMMARY`` is read only when
rendering the transcript.
The trusted outer supervisor reaps the sandbox UID, copies the fixed
``TEND_RUN_DIR/tend-stream.json`` and ``tend-claude-stderr.log`` files through
no-follow bounded reads, and publishes the stream's runner-owned path plus
``sandbox_reaped``.

Decisions this module owns:

* **The supervisor times the run, so nothing infers the bound from an exit
  code.** Waiting with a timeout raises on the bound, which is the answer; a
  code cannot give it, since a killed agent and a crashing one both land on the
  same numbers and the agent may return them itself.
* **A zero exit does NOT mean the turn succeeded.** ``claude -p`` exits 0 on
  rate limits, max turns, auth failures and a failed final model request, and
  ``is_error: true`` occurs even on subtype ``success``. The last ``result``
  event decides; a turn with no result event never completed.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from tend.runtime.shared import _common, supervise

#: Transcript lines rendered to the job summary, so a long session cannot flood it.
TRANSCRIPT_MAX_LINES = 400

#: Stderr lines quoted on a failure, read from the last this many bytes.
STDERR_TAIL_LINES = 20
STDERR_TAIL_BYTES = 64 * 1024

#: Characters of the agent's own reason quoted in the failure annotation.
#: The reason is a whole assistant text block, which can be the agent's entire
#: final answer, and ``enrich_tend_outage_issues.py`` pastes these annotations
#: into one batched issue comment under a 64 KiB cap — so an unbounded reason
#: crowds out the other runs' rows.
REASON_MAX_CHARS = 500


def settings(allowed_tools: str) -> dict[str, Any]:
    """``.claude/settings.local.json`` for the run.

    ``permissions.allow`` is built from the comma-separated ``allowed_tools``
    input. The mode itself comes from ``--permission-mode`` on argv, not from
    here: Claude Code 2.1.257 ignores ``defaultMode: bypassPermissions`` in a
    project ``settings.json``/``settings.local.json`` and names the flag as the
    way to set it. The key is left in place as the declaration of intent that
    the flag carries out; the allow list is what a user- or managed-settings
    layer would still narrow against.

    ``skipDangerousModePermissionPrompt`` pre-accepts the one-time bypass-mode
    "I accept the risks" disclaimer — the key the dialog's accept button writes,
    read from any settings layer. No Stop/StopFailure hooks: headless detects
    completion from the process exit plus the result event. ``attribution``
    (which supersedes the deprecated ``includeCoAuthoredBy``) empties Claude
    Code's ``Co-Authored-By: Claude`` trailer and ``Generated with Claude Code``
    PR footer, so the bot's commits and PRs are attributed to the bot alone.

    ``syncClaudeAiSkills``/``syncClaudeAiPlugins``/``disableClaudeAiConnectors``
    keep the skills, plugins and MCP connectors enabled on the bot's claude.ai
    account out of the session. The account is a surface nobody reviews
    per-repo — a skill or connector enabled there would otherwise load into
    every consumer's CI session, in a process that pushes commits and posts as
    the bot. The session's instructions and tools come from the plugin and the
    repo, so what the account would add is unreviewed by construction. The sync
    keys are honored from ``.claude/settings.local.json`` and ``--settings`` for
    that workspace or invocation (not from project ``settings.json``), and only
    ``false`` is honored — the feature turns on server-side per account, so this
    has to be written ahead of that rather than in response to it.
    ``disableClaudeAiConnectors`` is honored true from any source, and covers
    the auto-fetched connectors only; nothing here passes one explicitly.
    """
    return {
        "permissions": {
            "defaultMode": "bypassPermissions",
            "allow": [tool.strip() for tool in allowed_tools.split(",")],
        },
        "skipDangerousModePermissionPrompt": True,
        "attribution": {"commit": "", "pr": ""},
        "syncClaudeAiSkills": False,
        "syncClaudeAiPlugins": False,
        "disableClaudeAiConnectors": True,
    }


def launch_argv(
    *,
    claude_bin: str,
    model: str,
    effort: str = "",
    extra_args: str = "",
    allowed_tools: str,
    system_prompt: str,
    prompt: str,
    settings_file: str = "",
) -> list[str]:
    """The command that launches the agent inside the existing sandbox.

    The model, tools and prompts are argv rather than environment: nothing on
    the far side reads them, and ``--permission-mode`` is what actually sets
    the mode — a project ``settings.local.json`` cannot, since Claude Code
    2.1.257 ignores ``defaultMode: bypassPermissions`` there.
    """
    argv = [
        claude_bin,
        "-p",
        *(arg for arg in extra_args.split("\n") if arg),
        "--model",
        model,
        "--permission-mode",
        "bypassPermissions",
        "--allowedTools",
        allowed_tools,
        "--append-system-prompt",
        system_prompt,
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    if effort:
        argv.extend(["--effort", effort])
    if settings_file:
        argv.extend(["--settings", settings_file])
    argv.append(prompt)
    return argv


def stream_events(stream_json: Path) -> Iterator[dict[str, Any]]:
    """The run's events, streamed. A stream that was never written has none.

    Never a list: a session runs for hours with every tool result in this file,
    and each consumer below needs only one pass. Call it again for a second.
    """
    if not stream_json.exists():
        return iter(())
    return _common.read_ndjson(stream_json)


def _assistant_blocks(events: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """The content blocks of the assistant events, whatever else the stream holds.

    A truncated or synthetic event can carry a null ``message`` or a
    non-list ``content``; the verdict is the last thing that may die on one, so
    a shape this does not recognise contributes nothing rather than raising.
    """
    for event in events:
        if event.get("type") != "assistant":
            continue
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            yield from (block for block in content if isinstance(block, dict))


def failure_reason(events: Iterable[dict[str, Any]]) -> str:
    """The last non-blank assistant text, capped at :data:`REASON_MAX_CHARS`.

    A session-limit exit is non-zero and emits a ``<synthetic>`` assistant
    message ("You've hit your session limit · resets 8:30am (UTC)"), so the last
    assistant text names the cause; ``enrich_tend_outage_issues.py`` carries the
    annotation into the tend-outage issue. A ``tool_use`` block is not text and
    a tool name is not a failure cause, so only ``text`` blocks are considered,
    and a blank one is no reason at all.

    The cap is here rather than at the annotation because this is where the
    agent's own text enters: the block that names the cause is the same block
    that can be the agent's whole closing answer, and everything downstream
    quotes what this returns.
    """
    reason = ""
    for block in _assistant_blocks(events):
        if block.get("type") != "text":
            continue
        text = str(block.get("text", "")).strip()
        if text:
            reason = text
    if len(reason) > REASON_MAX_CHARS:
        return reason[:REASON_MAX_CHARS] + "…"
    return reason


def turn_outcome(events: Iterable[dict[str, Any]]) -> str | None:
    """Why the turn failed despite a zero exit, or None if it succeeded."""
    # A turn can emit more than one; the last is the turn's outcome.
    last: dict[str, Any] | None = None
    for event in events:
        if event.get("type") == "result":
            last = event
    if last is None:
        return "produced no result event — the turn did not complete"
    subtype = last.get("subtype")
    if last.get("is_error") is True or subtype != "success":
        named = "unknown" if subtype is None else subtype
        return (
            f"turn ended in failure ({named}) — "
            "rate limit, auth, max turns, or server error"
        )
    return None


def transcript(events: Iterable[dict[str, Any]], limit: int) -> list[str]:
    """A readable transcript — assistant text and tool calls — at most *limit* lines.

    The cap is applied while accumulating, not after: one event's text can carry
    thousands of lines, and a long session's whole stream must never be held
    just to throw most of it away.
    """
    lines: list[str] = []
    for block in _assistant_blocks(events):
        if block.get("type") == "text":
            lines.extend(str(block.get("text", "")).split("\n"))
        elif block.get("type") == "tool_use":
            # `ensure_ascii=False` because the jq this replaced emitted raw
            # UTF-8. Escaping spends six of the 200 characters on every
            # non-ASCII one, so a non-English tool input renders as `\u….`
            rendered = json.dumps(
                block.get("input"), separators=(",", ":"), ensure_ascii=False
            )[:200]
            lines.extend(f"→ {block.get('name')}: {rendered}".split("\n"))
        if len(lines) >= limit:
            return lines[:limit]
    return lines


def stderr_tail(stderr_log: Path) -> list[str]:
    """The agent's last words, quoted on every failure.

    Read from the end and split on newlines alone: the agent decides both how
    much it writes here and what is in it, and this runs on the path where the
    annotation matters most — so neither an unbounded log nor a vertical tab in
    it may cost the diagnostic.
    """
    if not stderr_log.exists():
        return []
    with stderr_log.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - STDERR_TAIL_BYTES))
        chunk = handle.read()
    lines = chunk.decode("utf-8", errors="replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines[-STDERR_TAIL_LINES:]


def _quote_stderr(stderr_log: Path) -> None:
    """Print the agent's last words below the annotation that explains them."""
    for line in stderr_tail(stderr_log):
        print(line, flush=True)


def verdict(
    *,
    claude_exit: int | None,
    stream_json: Path,
    stderr_log: Path,
    timeout_sec: str,
    show_full_output: str,
) -> int:
    """The step's exit code, with the annotation and job summary that explain it.

    ``claude_exit`` is None exactly when the bound killed the run.
    """
    if show_full_output == "true":
        lines = transcript(stream_events(stream_json), TRANSCRIPT_MAX_LINES)
        if lines:
            _common.append_summary(
                "## Claude transcript\n\n```\n" + "\n".join(lines) + "\n```"
            )

    if claude_exit is None:
        return _common.fail(f"Claude headless run exceeded {timeout_sec}s timeout")

    if claude_exit:
        reason = failure_reason(stream_events(stream_json))
        named = f": {reason}" if reason else ""
        _common.annotate(
            "error",
            f"claude -p exited non-zero (exit={claude_exit}){named}"
            " — see the session-logs artifact",
        )
        _quote_stderr(stderr_log)
        return claude_exit

    why = turn_outcome(stream_events(stream_json))
    if why is None:
        return 0
    _common.annotate("error", f"claude -p {why}")
    _quote_stderr(stderr_log)
    return 1


def main() -> int:
    if os.environ.get("TEND_INSIDE_SANDBOX") != "1":
        raise RuntimeError("run_claude may run only inside the sandbox lifecycle")
    env = _common.require_env(
        "AGENT_HOME",
        "TEND_RUN_DIR",
        "GITHUB_WORKSPACE",
        "TEND_MODEL",
        "TEND_ALLOWED_TOOLS",
        "TEND_SYSTEM_PROMPT",
        "TEND_PROMPT",
        "TEND_TIMEOUT_SEC",
        "SHOW_FULL_OUTPUT",
        "BOT_NAME",
        "BOT_ID",
        "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB",
    )
    workspace = Path(env["GITHUB_WORKSPACE"])
    # Outside the view, so the supervisor can read both back after the reap.
    stream_json = Path(env["TEND_RUN_DIR"]) / "tend-stream.json"
    stderr_log = Path(env["TEND_RUN_DIR"]) / "tend-claude-stderr.log"

    # The settings land in the consumer's checkout untracked, next to the
    # `.claude/skills/` they do track, so the exclude keeps a broad `git add -A`
    # from committing `bypassPermissions` into the session's PR.
    exclude = workspace / ".git/info/exclude"
    exclude.parent.mkdir(exist_ok=True)
    with exclude.open("a", encoding="utf-8") as stream:
        stream.write("/.claude/settings.local.json\n")
    (workspace / ".claude").mkdir(exist_ok=True)
    (workspace / ".claude/settings.local.json").write_text(
        json.dumps(settings(env["TEND_ALLOWED_TOOLS"])), encoding="utf-8"
    )

    # The launch already applied the curated agent environment. Do not
    # reconstruct it here.
    timeout_sec = int(env["TEND_TIMEOUT_SEC"])
    settings_file = os.environ.get("TEND_AUTO_MEMORY_SETTINGS", "")
    argv = launch_argv(
        claude_bin=str(Path(env["AGENT_HOME"]) / ".local/bin/claude"),
        model=env["TEND_MODEL"],
        effort=os.environ.get("TEND_EFFORT", ""),
        extra_args=os.environ.get("TEND_ARGS", ""),
        allowed_tools=env["TEND_ALLOWED_TOOLS"],
        system_prompt=env["TEND_SYSTEM_PROMPT"],
        prompt=env["TEND_PROMPT"],
        settings_file=settings_file,
    )
    child_env = dict(os.environ)
    if settings_file:
        child_env.pop("CLAUDE_CODE_DISABLE_AUTO_MEMORY", None)
    # BASH_MAX_TIMEOUT_MS lifts the Bash tool's ceiling on one command's
    # timeout from Claude Code's 10-minute default to the run's own bound, so
    # a wait that must end in the foreground — a CI poll ahead of a merge or a
    # dismissal — runs as long as the checks it waits on rather than stopping
    # at the default. TEND_DEADLINE is when the supervisor stops the
    # run, in epoch seconds, so such a wait can hand back before it.
    child_env["CI"] = os.environ.get("CI") or "true"
    child_env["BASH_MAX_TIMEOUT_MS"] = str(timeout_sec * 1000)
    child_env["TEND_DEADLINE"] = str(supervise.deadline(timeout_sec))
    # CLAUDE_CODE_DISABLE_BACKGROUND_TASKS removes `run_in_background` from the
    # Agent and Bash tools, so subagents run in the foreground and the turn
    # waits for them. Agent subagents otherwise default to the background, and
    # a parent that ends its turn waiting on one loses it: `claude -p` exits
    # some minutes after the last turn, and the reap kills the subagent
    # mid-task. Monitor still runs in the background.
    child_env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] = "1"
    run = supervise.supervise(
        argv,
        timeout_sec=timeout_sec,
        stdout=stream_json,
        stderr=stderr_log,
        env=child_env,
    )
    timed_out = run.exit_code is None
    print(
        f"Supervisor: status={'timeout' if timed_out else 'exited'} "
        f"elapsed={run.elapsed}s "
        f"claude_exit={'none' if timed_out else run.exit_code}",
        flush=True,
    )

    return verdict(
        claude_exit=run.exit_code,
        stream_json=stream_json,
        stderr_log=stderr_log,
        timeout_sec=env["TEND_TIMEOUT_SEC"],
        show_full_output=env["SHOW_FULL_OUTPUT"],
    )
