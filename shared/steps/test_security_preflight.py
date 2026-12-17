from __future__ import annotations

import json
import subprocess

import pytest
from tend.runtime.shared import security_preflight
from tend.workflows import codeowners_config

from _fakes import FakeGh

REPO = "owner/repo"


def _generated_codeowners(existing: str | None = None, owner: str = "@octocat") -> str:
    """What `tend check --fix` writes, so the preflight's copy is checked
    against the generator's rather than against a third copy here."""
    content = codeowners_config(existing, owner)
    assert content is not None
    return content


@pytest.fixture(autouse=True)
def preflight_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("TEND_MERGE", "restricted")
    monkeypatch.setattr(security_preflight.time, "sleep", lambda _seconds: None)


def _repo(fake_gh: FakeGh, *, rules: object, protected: bool | None = None) -> None:
    """Answer the default-branch lookup, the branch's rules, and `.protected`.

    ``rules`` is the one page of the listing, an ``int`` to make that call fail,
    or a string to answer it with a body that is not JSON.
    """
    fake_gh.respond("api", f"repos/{REPO}", with_={"default_branch": "main"})
    fake_gh.respond(
        "api",
        "--paginate",
        "--slurp",
        f"repos/{REPO}/rules/branches/main",
        with_=[rules] if isinstance(rules, list) else rules,
    )
    if protected is not None:
        fake_gh.respond(
            "api", f"repos/{REPO}/branches/main", with_={"protected": protected}
        )


def _update_rule(ruleset_id: int) -> dict[str, object]:
    return {"type": "update", "ruleset_id": ruleset_id}


def _lifecycle_rules(ruleset_id: int) -> list[dict[str, object]]:
    return [
        {"type": "creation", "ruleset_id": ruleset_id},
        _update_rule(ruleset_id),
        {"type": "deletion", "ruleset_id": ruleset_id},
    ]


def _bypass(fake_gh: FakeGh, ruleset_id: int, answer: object) -> None:
    """GitHub's answer to "can this bot bypass ruleset *ruleset_id*?"."""
    fake_gh.respond(
        "api",
        f"repos/{REPO}/rulesets/{ruleset_id}",
        with_={"current_user_can_bypass": answer},
    )


def _codeowners_answer(**files: tuple[int, str | None]) -> dict[str, object]:
    """The CODEOWNERS query's answer, given ``alias=(mode, text)`` per entry.

    A directory without an entry lists only a neighbour, and its blob
    expression resolves to nothing, as GitHub answers for a missing path.
    """
    repository: dict[str, object] = {}
    for alias in security_preflight.CODEOWNERS_DIRECTORIES:
        entries = [{"name": "README.md", "mode": 0o100644}]
        blob = None
        if alias in files:
            mode, text = files[alias]
            entries.append({"name": "CODEOWNERS", "mode": mode})
            blob = {"text": text, "isTruncated": False}
        repository[f"{alias}Tree"] = {"entries": entries}
        repository[alias] = blob
    return {"data": {"repository": repository}}


def _codeowners(fake_gh: FakeGh, owner: str = "@octocat") -> None:
    fake_gh.respond(
        "api",
        "graphql",
        with_=_codeowners_answer(github=(0o100644, _generated_codeowners(owner=owner))),
    )
    fake_gh.respond(
        "api", f"repos/{REPO}/codeowners/errors?ref=main", with_={"errors": []}
    )
    fake_gh.respond("api", "user", with_={"login": "tend-bot", "id": 4242})


def _accepted(fake_gh: FakeGh, answer: dict[str, object]) -> bool:
    _codeowners(fake_gh)
    fake_gh.respond("api", "graphql", with_=answer)
    return security_preflight.has_valid_control_plane_codeowners(
        REPO, "main", "tend-bot"
    )


@pytest.mark.parametrize("failing", ["query", "errors"])
def test_control_plane_codeowners_raises_on_a_failed_read(
    monkeypatch: pytest.MonkeyPatch, fake_gh: FakeGh, failing: str
) -> None:
    """A rate-limited read fails the gate as a read, not as a missing rule."""
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _repo(fake_gh, rules=_lifecycle_rules(1))
    _bypass(fake_gh, 1, "pull_requests_only")
    _codeowners(fake_gh)
    if failing == "query":
        fake_gh.respond("api", "graphql", with_=1)
    else:
        fake_gh.respond("api", f"repos/{REPO}/codeowners/errors?ref=main", with_=1)

    with pytest.raises(subprocess.CalledProcessError):
        security_preflight.main()


def test_control_plane_codeowners_reads_githubs_three_locations(
    fake_gh: FakeGh,
) -> None:
    assert _accepted(
        fake_gh, _codeowners_answer(github=(0o100644, _generated_codeowners()))
    )

    (query,) = fake_gh.called("api", "graphql")
    fields = set(query[query.index("graphql") + 1 :])
    assert {
        "githubTree=main:.github",
        "github=main:.github/CODEOWNERS",
        "rootTree=main:",
        "root=main:CODEOWNERS",
        "docsTree=main:docs",
        "docs=main:docs/CODEOWNERS",
    } <= fields


def test_control_plane_codeowners_falls_through_an_absent_higher_priority_file(
    fake_gh: FakeGh,
) -> None:
    assert _accepted(
        fake_gh, _codeowners_answer(root=(0o100644, _generated_codeowners()))
    )


def test_control_plane_codeowners_uses_the_first_file_github_would(
    fake_gh: FakeGh,
) -> None:
    """A valid block lower in the search order is not the one GitHub reads."""
    assert not _accepted(
        fake_gh,
        _codeowners_answer(
            github=(0o100644, "* @someone-else\n"),
            docs=(0o100644, _generated_codeowners()),
        ),
    )


def test_control_plane_codeowners_does_not_skip_an_unreadable_higher_priority_file(
    fake_gh: FakeGh,
) -> None:
    """A `CODEOWNERS` directory in `.github/` still stops the search there."""
    assert not _accepted(
        fake_gh,
        _codeowners_answer(
            github=(0o040000, None), root=(0o100644, _generated_codeowners())
        ),
    )


def test_control_plane_codeowners_accepts_the_generated_block_after_consumer_rules(
    fake_gh: FakeGh,
) -> None:
    content = _generated_codeowners("* @someone-else\n/docs/ @docs-team\n")
    assert _accepted(fake_gh, _codeowners_answer(github=(0o100644, content)))


@pytest.mark.parametrize(
    ("error_line", "accepted"),
    [("consumer", True), ("begin", False), ("end", False), (None, False)],
)
def test_control_plane_codeowners_judges_githubs_errors_by_line(
    fake_gh: FakeGh, error_line: str | None, accepted: bool
) -> None:
    """An error GitHub reports inside the managed block, or on no line, rejects
    it; one on a consumer rule above the block does not."""
    content = _generated_codeowners("* @someone-else\n")
    lines = content.splitlines()
    begin = lines.index(security_preflight.CODEOWNERS_BEGIN) + 1
    line = {
        "consumer": 1,
        "begin": begin,
        "end": begin + len(lines[begin - 1 :]) - 1,
        None: None,
    }[error_line]
    _codeowners(fake_gh)
    fake_gh.respond(
        "api",
        f"repos/{REPO}/codeowners/errors?ref=main",
        with_={"errors": [{"line": line, "kind": "Unknown owner"}]},
    )
    fake_gh.respond(
        "api", "graphql", with_=_codeowners_answer(github=(0o100644, content))
    )
    assert (
        security_preflight.has_valid_control_plane_codeowners(REPO, "main", "tend-bot")
        is accepted
    )


def test_control_plane_codeowners_rejects_a_symlink(fake_gh: FakeGh) -> None:
    """The blob of a symlink is its target path; the mode is what tells."""
    assert not _accepted(
        fake_gh, _codeowners_answer(github=(0o120000, _generated_codeowners()))
    )


def test_control_plane_codeowners_rejects_text_github_would_not_serve(
    fake_gh: FakeGh,
) -> None:
    """Binary content reads as null text; oversized content is truncated."""
    assert not _accepted(fake_gh, _codeowners_answer(github=(0o100644, None)))

    truncated = _codeowners_answer(github=(0o100644, _generated_codeowners()))
    truncated["data"]["repository"]["github"]["isTruncated"] = True  # type: ignore[index]
    assert not _accepted(fake_gh, truncated)


def test_ruleset_ids_keeps_update_rules_once() -> None:
    """One ruleset contributing several rules to a branch is queried once."""
    rules = [
        {"type": "pull_request", "ruleset_id": 1},
        _update_rule(7),
        {"type": "required_signatures", "ruleset_id": 7},
        _update_rule(7),
        _update_rule(3),
    ]
    assert security_preflight.ruleset_ids(rules, "update") == [3, 7]


def test_ruleset_ids_ignores_a_body_it_cannot_read_as_rules() -> None:
    """Nothing may raise on a body that isn't a list of rules.

    The listing is read best-effort, so an error object under a 200, or an
    entry that names no type or no ruleset id, has to fall through to the
    `.protected` floor rather than abort a gate whose failure also suppresses
    the outage report.
    """
    assert security_preflight.ruleset_ids({"message": "Not Found"}, "update") == []
    assert security_preflight.ruleset_ids(
        [{"ruleset_id": 1}, {"type": "update"}, "not a rule", _update_rule(4)],
        "update",
    ) == [4]


def test_an_update_rule_past_the_first_page_counts(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """The listing serves 30 rules a page."""
    first = [{"type": "required_signatures", "ruleset_id": 2}] * 30
    _repo(fake_gh, rules=1)
    fake_gh.respond(
        "api",
        "--paginate",
        "--slurp",
        f"repos/{REPO}/rules/branches/main",
        with_=[first, [_update_rule(1)]],
    )
    _bypass(fake_gh, 1, "never")

    assert security_preflight.main() == 0
    assert "Security preflight passed: bot cannot bypass" in capsys.readouterr().out


def test_a_page_answered_with_an_error_object_falls_back_to_the_floor(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """A page GitHub served as an error object leaves the listing unread, not
    short: a short one would read as "no update rule" and abort the gate."""
    first = [{"type": "required_signatures", "ruleset_id": 2}] * 30
    _repo(fake_gh, rules=1, protected=True)
    fake_gh.respond(
        "api",
        "--paginate",
        "--slurp",
        f"repos/{REPO}/rules/branches/main",
        with_=[first, {"message": "502"}],
    )

    assert security_preflight.main() == 0
    assert "default branch 'main' is protected" in capsys.readouterr().out


def test_a_listing_of_entries_that_are_not_rules_aborts(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """A listing that reads cleanly is GitHub's answer, even when no entry in it
    is a usable update rule; only an unread listing reaches the floor."""
    _repo(fake_gh, rules=[{"type": "update"}, "not a rule"])

    assert security_preflight.main() == 1
    assert "::error::No restrict-updates ruleset covers 'main', so" in (
        capsys.readouterr().out
    )


def test_a_rules_listing_that_is_not_json_falls_back_to_the_protected_floor(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """A GitHub blip answers a 200 with an HTML page: the parse fails, not the call.

    Catching only the non-zero exit takes the gate down on an outage — and
    "Report failure" keys on this step's outcome, so that outage would go
    unrecorded on top of it.
    """
    _repo(fake_gh, rules="<html>502 Bad Gateway</html>", protected=True)

    assert security_preflight.main() == 0
    assert "default branch 'main' is protected" in capsys.readouterr().out


def test_passes_when_one_update_ruleset_cannot_be_bypassed(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """A single `never` proves the bot cannot update the branch.

    It is reached past a bypassable ruleset, so the verdict has to survive an
    earlier `bypassable`, and the `.protected` floor is never consulted — the
    fake `gh` has no answer for it, so a call would fail the test.
    """
    _repo(fake_gh, rules=[_update_rule(1), _update_rule(2)])
    _bypass(fake_gh, 1, "pull_requests_only")
    _bypass(fake_gh, 2, "never")

    assert security_preflight.main() == 0
    assert "Security preflight passed: bot cannot bypass" in capsys.readouterr().out


def test_aborts_when_every_update_ruleset_is_bypassable(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    _repo(fake_gh, rules=[_update_rule(1)])
    _bypass(fake_gh, 1, "always")

    assert security_preflight.main() == 1
    assert (
        "::error::The bot can bypass every restrict-updates ruleset on 'main' "
        "(current_user_can_bypass != never)" in capsys.readouterr().out
    )


def test_yolo_requires_pull_request_only_bypass_and_control_plane_review(
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _codeowners(fake_gh, owner="@octocat @maintainer")
    _repo(
        fake_gh,
        rules=[*_lifecycle_rules(1), {"type": "pull_request", "ruleset_id": 2}],
    )
    _bypass(fake_gh, 1, "pull_requests_only")
    fake_gh.respond(
        "api",
        f"repos/{REPO}/rulesets/2",
        with_={
            "current_user_can_bypass": "never",
            "rules": [
                {
                    "type": "pull_request",
                    "parameters": {
                        "require_code_owner_review": True,
                        "dismiss_stale_reviews_on_push": True,
                    },
                }
            ],
        },
    )

    assert security_preflight.main() == 0
    assert "direct pushes" in capsys.readouterr().out


def test_yolo_requires_creation_and_deletion_protection(
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _codeowners(fake_gh)
    _repo(fake_gh, rules=[_update_rule(1)])
    _bypass(fake_gh, 1, "pull_requests_only")

    assert security_preflight.main() == 1
    assert "creation and deletion" in capsys.readouterr().out


@pytest.mark.parametrize("bypass", ["always", "never"])
def test_yolo_rejects_the_wrong_update_bypass(
    bypass: str,
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _codeowners(fake_gh)
    _repo(fake_gh, rules=[_update_rule(1)])
    _bypass(fake_gh, 1, bypass)

    assert security_preflight.main() == 1
    assert f"GitHub reported {bypass}" in capsys.readouterr().out


def test_yolo_rejects_a_bypassable_control_plane_rule(
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _codeowners(fake_gh)
    _repo(
        fake_gh,
        rules=[*_lifecycle_rules(1), {"type": "pull_request", "ruleset_id": 2}],
    )
    _bypass(fake_gh, 1, "pull_requests_only")
    fake_gh.respond(
        "api",
        f"repos/{REPO}/rulesets/2",
        with_={
            "current_user_can_bypass": "pull_requests_only",
            "rules": [
                {
                    "type": "pull_request",
                    "parameters": {
                        "require_code_owner_review": True,
                        "dismiss_stale_reviews_on_push": True,
                    },
                }
            ],
        },
    )

    assert security_preflight.main() == 1
    assert "fresh CODEOWNER approval" in capsys.readouterr().out


def test_yolo_rejects_the_bot_as_codeowner(
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _codeowners(fake_gh, owner="@tend-bot")
    _repo(fake_gh, rules=[_update_rule(1)])
    _bypass(fake_gh, 1, "pull_requests_only")

    assert security_preflight.main() == 1
    assert "fresh CODEOWNER approval" in capsys.readouterr().out


def test_an_unreadable_ruleset_falls_back_to_the_protected_floor(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ruleset the token cannot read proves nothing, so it is not bypassable.

    Counting it as bypassable would abort every run in a repo whose rulesets
    are org-owned and unreadable to the bot; counting it as blocked would let
    an unrestricted branch through. Neither — the `.protected` floor decides.
    """
    _repo(fake_gh, rules=[_update_rule(1)], protected=True)
    fake_gh.respond("api", f"repos/{REPO}/rulesets/1", with_=1)

    assert security_preflight.main() == 0
    assert (
        "Security preflight passed: default branch 'main' is protected"
        in capsys.readouterr().out
    )


def test_a_readable_bypass_is_not_hidden_by_an_unreadable_ruleset(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    _repo(fake_gh, rules=[_update_rule(1), _update_rule(2)], protected=True)
    _bypass(fake_gh, 1, "always")
    fake_gh.respond("api", f"repos/{REPO}/rulesets/2", with_=1)

    assert security_preflight.main() == 1
    assert "can bypass every restrict-updates ruleset" in capsys.readouterr().out


def test_a_ruleset_body_without_the_bypass_field_falls_back_to_the_floor(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """An error object under a 200 carries no bypass verdict, so it is unread
    like a failed call rather than an answer that the bot can bypass."""
    _repo(fake_gh, rules=[_update_rule(1)], protected=True)
    fake_gh.respond("api", f"repos/{REPO}/rulesets/1", with_={"message": "502"})

    assert security_preflight.main() == 0
    assert "default branch 'main' is protected" in capsys.readouterr().out


def test_a_null_bypass_verdict_counts_as_bypassable(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """A present field is GitHub's answer, and any answer but "never" fails."""
    _repo(fake_gh, rules=[_update_rule(1)])
    _bypass(fake_gh, 1, None)

    assert security_preflight.main() == 1
    assert "::error::The bot can bypass every" in capsys.readouterr().out


def test_aborts_on_a_branch_protected_by_required_reviews_alone(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """Required reviews contribute no update rule, and don't restrict the bot.

    Its own approval counts on a PR someone else opened, so a readable listing
    with no update rule settles it: the `.protected` floor is never consulted,
    and the fake `gh` has no answer for it.
    """
    _repo(fake_gh, rules=[{"type": "pull_request", "ruleset_id": 1}])

    assert security_preflight.main() == 1
    assert (
        "::error::No restrict-updates ruleset covers 'main', so"
        in capsys.readouterr().out
    )


def test_an_unreadable_rules_listing_falls_back_to_the_protected_floor(
    fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    """A token that cannot list a branch's rules still has to clear the floor."""
    _repo(fake_gh, rules=1, protected=False)

    assert security_preflight.main() == 1
    assert "::error::Default branch 'main' is NOT protected." in capsys.readouterr().out


def test_refuses_to_run_without_the_repository(
    monkeypatch: pytest.MonkeyPatch, fake_gh: FakeGh
) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", "")
    with pytest.raises(SystemExit, match="GITHUB_REPOSITORY"):
        security_preflight.main()
    assert fake_gh.calls == []


@pytest.mark.parametrize(
    "failing", ["", "/branches/main"], ids=["default-branch", "protected"]
)
def test_surfaces_githubs_own_error_when_a_required_call_fails(
    fake_gh: FakeGh, failing: str
) -> None:
    """A read the gate cannot do without is left to raise, never swallowed.

    `_common.run` turns it into the step's one `::error::`, with gh's own
    "Bad credentials" / "Not Found" already relayed to stderr by `_common.gh` —
    the whole diagnosis for a misconfigured install, which this gate is the
    step most likely to meet.
    """
    _repo(fake_gh, rules=1, protected=True)
    fake_gh.respond("api", f"repos/{REPO}{failing}", with_=1)

    with pytest.raises(subprocess.CalledProcessError):
        security_preflight.main()


def _flaky(failures: int, answer: object) -> object:
    """A responder whose first *failures* calls fail as `gh` does on a blip."""
    calls = 0

    def respond(args: tuple[str, ...], _stdin: str | None) -> str:
        nonlocal calls
        calls += 1
        if calls <= failures:
            raise subprocess.CalledProcessError(1, ["gh", *args], "", "blip")
        return json.dumps(answer)

    return respond


def _yolo_repo(fake_gh: FakeGh) -> None:
    """A yolo repository in the state its preflight accepts."""
    _codeowners(fake_gh)
    _repo(
        fake_gh,
        rules=[*_lifecycle_rules(1), {"type": "pull_request", "ruleset_id": 2}],
    )
    _bypass(fake_gh, 1, "pull_requests_only")
    fake_gh.respond(
        "api",
        f"repos/{REPO}/rulesets/2",
        with_={
            "current_user_can_bypass": "never",
            "rules": [
                {
                    "type": "pull_request",
                    "parameters": {
                        "require_code_owner_review": True,
                        "dismiss_stale_reviews_on_push": True,
                    },
                }
            ],
        },
    )


@pytest.mark.parametrize("failing", ["listing", "ruleset"])
def test_yolo_retries_a_read_that_fails_once(
    failing: str,
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A single failed read is a blip, not drift: the gate reads it again."""
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _yolo_repo(fake_gh)
    if failing == "listing":
        fake_gh.respond(
            "api",
            "--paginate",
            "--slurp",
            f"repos/{REPO}/rules/branches/main",
            with_=_flaky(
                1, [[*_lifecycle_rules(1), {"type": "pull_request", "ruleset_id": 2}]]
            ),
        )
    else:
        fake_gh.respond(
            "api",
            f"repos/{REPO}/rulesets/1",
            with_=_flaky(1, {"current_user_can_bypass": "pull_requests_only"}),
        )

    assert security_preflight.main() == 0
    assert "Security preflight passed" in capsys.readouterr().out


@pytest.mark.parametrize("failing", ["listing", "ruleset"])
def test_yolo_reports_a_persistent_failed_read_as_unreadable_not_drift(
    failing: str,
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Still fails closed, but says GitHub couldn't be read rather than sending
    the maintainer to `tend check --fix` for a setting that is in place."""
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _yolo_repo(fake_gh)
    if failing == "listing":
        _repo(fake_gh, rules=1)
    else:
        fake_gh.respond("api", f"repos/{REPO}/rulesets/1", with_=1)

    assert security_preflight.main() == 1
    out = capsys.readouterr().out
    assert "could not read" in out
    assert "tend check --fix" not in out


def test_yolo_reports_an_unreadable_bot_identity_as_unreadable(
    monkeypatch: pytest.MonkeyPatch,
    fake_gh: FakeGh,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEND_MERGE", "yolo")
    _yolo_repo(fake_gh)
    fake_gh.respond("api", "user", with_={"message": "502"})

    assert security_preflight.main() == 1
    assert "could not read the bot's own identity" in capsys.readouterr().out
    assert len(fake_gh.called("api", "user")) == security_preflight.READ_ATTEMPTS
