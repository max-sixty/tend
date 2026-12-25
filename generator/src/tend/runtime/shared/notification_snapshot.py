"""The notification threads this repository's poll owns.

One bot account can serve several repositories, and they all share its inbox.
A thread from another repository belongs to that repository's own poll when its
``.config/tend.yaml`` on the default branch names this bot and doesn't turn its
``notifications`` workflow off; this poll neither counts nor acts on it, and
leaves it unread. Every other thread from another repository — no Tend there,
another bot, or notifications off — stays this poll's, as before.

Both the pre-boot check and the session's snapshot filter through
:func:`owned`, so they can't disagree about which threads a run owns. Each
distinct repository costs one contents read per poll. A 404 means that
repository doesn't use Tend. A read counts as successful only when the body
parses to a mapping with a string ``bot_name``; anything else — a failed
request, an HTML error page or error object served with a 200, a body that
doesn't parse — and an unreadable bot login leave the repository's threads
unread for the next poll.
"""

from __future__ import annotations

import subprocess
import sys
from typing import Any

from ruamel.yaml import YAML

from tend.runtime.shared import _common, bot_identity

CONFIG_PATH = ".config/tend.yaml"

#: Ownership of another repository's threads.
OURS = "ours"
SIBLING = "sibling"
UNREADABLE = "unreadable"


def _repo(notification: object) -> str | None:
    if not isinstance(notification, dict):
        return None
    name = (notification.get("repository") or {}).get("full_name")
    return name if isinstance(name, str) and name else None


def _notifications_enabled(workflows: object) -> bool:
    if not isinstance(workflows, dict) or "notifications" not in workflows:
        return True
    setting = workflows["notifications"]
    if isinstance(setting, bool):
        return setting
    if isinstance(setting, dict):
        return setting.get("enabled", True) is not False
    return True


def classify(config_text: str, bot: str) -> str:
    """Whether a repository's Tend config makes its threads a sibling's.

    A body that doesn't parse to a mapping with a string ``bot_name`` isn't a
    Tend config this poll can judge — a blip served with a 200, or a config
    that is broken — so it is :data:`UNREADABLE`, and the threads wait for a
    later poll rather than being taken.
    """
    try:
        config = YAML(typ="safe").load(config_text)
    # Beyond YAMLError, the safe loader raises ValueError, KeyError and
    # RecursionError on hostile input, and nothing bounds that list.
    except Exception:  # noqa: BLE001
        return UNREADABLE
    if not isinstance(config, dict):
        return UNREADABLE
    bot_name = config.get("bot_name")
    if not isinstance(bot_name, str):
        return UNREADABLE
    if bot_name.lower() != bot.lower():
        return OURS
    return SIBLING if _notifications_enabled(config.get("workflows")) else OURS


def ownership(other: str, bot: str) -> str:
    """Classify one other repository by its default branch's Tend config."""
    try:
        text = _common.gh(
            "api",
            f"repos/{other}/contents/{CONFIG_PATH}",
            "-H",
            "Accept: application/vnd.github.raw",
            quiet=True,
        )
    except subprocess.CalledProcessError as error:
        if "HTTP 404" in (error.stderr or ""):
            return OURS
        return UNREADABLE
    except UnicodeDecodeError:
        return UNREADABLE
    return classify(text, bot)


def owned(repo: str, bot: str | None, notifications: list[Any]) -> list[Any]:
    """The notifications this repository's poll owns, in their given order."""
    verdicts: dict[str, str] = {}
    kept = []
    for notification in notifications:
        other = _repo(notification)
        if other is None or other == repo:
            kept.append(notification)
            continue
        if other not in verdicts:
            verdicts[other] = UNREADABLE if bot is None else ownership(other, bot)
            if verdicts[other] == SIBLING:
                print(
                    f"Leaving {other}'s threads to its own notifications poll",
                    file=sys.stderr,
                )
            elif verdicts[other] == UNREADABLE:
                print(
                    f"::warning::could not read {other}'s Tend config; "
                    "its threads stay unread for the next poll",
                    file=sys.stderr,
                )
        if verdicts[other] == OURS:
            kept.append(notification)
    return kept


def snapshot(cutoff: str) -> int:
    """Print the owned notifications before *cutoff*, oldest first, as JSON."""
    repo = _common.require_env("GITHUB_REPOSITORY")["GITHUB_REPOSITORY"]
    notifications = _common.gh_paginated(f"notifications?before={cutoff}")
    try:
        bot, _ = bot_identity.read()
    except _common.GH_READ_FAILED:
        bot = None
    kept = owned(repo, bot, notifications)
    kept.sort(
        key=lambda n: str(n.get("updated_at") or "") if isinstance(n, dict) else ""
    )
    _common.dump(kept)
    return 0
