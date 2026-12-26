"""Behavior tests for review_preflight.py."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests import BASH, GH_PREAMBLE, fake_bin, runtime_command, tool_path

REPO_ROOT = Path(__file__).resolve().parents[2]

BOT = "tend-bot"
PR = "7"
DRAFT_REVIEW_MARKER = "<!-- tend:draft-review -->"
LEGACY_DRAFT_REVIEW_LINE = (
    "Reviewing as a draft — flagging anything that looks worth a quick fix. "
    "Mark ready for a full review."
)

FAKE_GH = (
    GH_PREAMBLE
    + r"""
case "$*" in
  "api user"*)              emit '{"login":"'"$BOT_LOGIN"'","id":4242}' ;;
  "pr view "*"--json headRefOid,state,baseRefOid"*)
                              emit "$(cat "$PR_JSON")" ;;
  "pr view "*"--json headRefOid,state"*)
                              emit "$(cat "$FINAL_PR_JSON")" ;;
  "pr view "*"--json state"*)
                              emit "$(cat "$FINAL_PR_JSON")" ;;
  "pr view "*"--json headRefOid"*)
                              emit "$(cat "$BOT_HEAD_JSON")" ;;
  *"/pulls/"*"/comments"*)  emit "$(cat "$INLINE_JSON")" ;;
  *"/issues/"*"/timeline"*) emit "$(cat "$TIMELINE_JSON")" ;;
  *"/pulls/"*"/reviews"*)   emit "$(cat "$REVIEWS_JSON")" ;;
  *) exit 1 ;;
esac
"""
)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
}


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env={"PATH": "/usr/bin:/bin", "HOME": str(cwd), **GIT_ENV},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _commit(repo: Path, name: str, content: str, message: str) -> str:
    (repo / name).write_text(content)
    _git(repo, "add", name)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


class Fixture:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.origin = tmp_path / "origin"
        self.work = tmp_path / "work"
        self.pin = tmp_path / "reviewed-head"

        git = shutil.which("git")
        assert git, "git is required for these tests"
        self.bindir = fake_bin(tmp_path, gh=FAKE_GH)
        self.git = Path(git)
        self.git_dir = Path(git).parent
        self.origin.mkdir()
        _git(self.origin, "init", "-b", "main", "-q")
        _git(self.origin, "config", "uploadpack.allowReachableSHA1InWant", "true")
        _commit(self.origin, "base.txt", "1\n", "base-1")
        _git(self.origin, "checkout", "-q", "-b", "pr")
        self.reviewed = _commit(self.origin, "feature.txt", "a\n", "pr-1")
        self.base = _git(self.origin, "rev-parse", "main")

        _git(tmp_path, "clone", "-q", str(self.origin), str(self.work))
        self.pin.write_text(self.reviewed + "\n")
        self.set_head(self.reviewed)

    def publish(self, sha: str) -> None:
        _git(self.origin, "update-ref", f"refs/pull/{PR}/head", sha)
        self.set_head(sha)

    def push_over_base_merge(self) -> str:
        _git(self.origin, "checkout", "-q", "main")
        self.base = _commit(self.origin, "base.txt", "2\n", "base-2")
        _git(self.origin, "checkout", "-q", "pr")
        _git(self.origin, "merge", "--no-ff", "-q", "-m", "Merge main into pr", "main")
        head = _commit(self.origin, "feature.txt", "a\nb\n", "pr-2")
        self.publish(head)
        return head

    def move_head_to_base(self) -> str:
        _git(self.origin, "checkout", "-q", "main")
        _git(self.origin, "merge", "--ff-only", "-q", "pr")
        self.base = _commit(self.origin, "base.txt", "2\n", "base-2")
        _git(self.origin, "checkout", "-q", "-B", "pr", "main")
        self.publish(self.base)
        return self.base

    def force_push(self) -> str:
        _git(self.origin, "checkout", "-q", "-B", "pr", "main")
        head = _commit(self.origin, "feature.txt", "rewritten\n", "pr-1'")
        self.publish(head)
        return head

    def set_head(self, sha: str, state: str = "OPEN") -> None:
        self.head = sha
        view = {
            "headRefOid": sha,
            "state": state,
            "baseRefOid": self.base,
            "baseRefName": "main",
            "author": {"login": "author", "is_bot": False},
            "isDraft": False,
        }
        self.write("PR_JSON", view)
        self.write("FINAL_PR_JSON", view)
        self.write("BOT_HEAD_JSON", {"headRefOid": sha})

    def set_final(self, sha: str | None = None, state: str = "OPEN") -> None:
        self.write(
            "FINAL_PR_JSON",
            {"headRefOid": sha or self.head, "state": state, "baseRefOid": self.base},
        )

    def set_resolver_head(self, sha: str) -> None:
        self.write("BOT_HEAD_JSON", {"headRefOid": sha})

    def reviews(self, *reviews: dict) -> None:
        self.write("REVIEWS_JSON", list(reviews))

    def write(self, key: str, value: object) -> None:
        (self.tmp_path / f"{key.lower()}.json").write_text(json.dumps(value))

    def env(self, **extra: str) -> dict[str, str]:
        return {
            "PATH": tool_path(self.bindir, self.git_dir),
            "HOME": str(self.tmp_path),
            "TMPDIR": str(self.tmp_path),
            "GH_CALLS": str(self.tmp_path / "gh-calls.log"),
            "GITHUB_REPOSITORY": "owner/repo",
            "BOT_LOGIN": BOT,
            "REVIEWED_HEAD_FILE": str(self.pin),
            "REVIEWED_BASE_FILE": str(self.tmp_path / "reviewed-base"),
            "PR_JSON": str(self.tmp_path / "pr_json.json"),
            "FINAL_PR_JSON": str(self.tmp_path / "final_pr_json.json"),
            "BOT_HEAD_JSON": str(self.tmp_path / "bot_head_json.json"),
            "INLINE_JSON": str(self.tmp_path / "inline_json.json"),
            "TIMELINE_JSON": str(self.tmp_path / "timeline_json.json"),
            "REVIEWS_JSON": str(self.tmp_path / "reviews_json.json"),
            **GIT_ENV,
            **extra,
        }

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            runtime_command("review-preflight", "post", PR, *args),
            cwd=self.work,
            env=self.env(**extra),
            capture_output=True,
            text=True,
            check=False,
        )

    def output(self, *args: str, **extra: str) -> str:
        result = self.run(*args, **extra)
        assert result.returncode == 0, result.stderr
        return result.stdout

    def start(self, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            runtime_command("review-preflight", "start", PR),
            cwd=self.work,
            env=self.env(**extra),
            capture_output=True,
            text=True,
            check=False,
        )

    def check(self, **extra: str) -> tuple[subprocess.CompletedProcess[str], str]:
        output_file = self.tmp_path / "github-output"
        output_file.write_text("")
        result = subprocess.run(
            runtime_command("review-preflight", "check", PR),
            cwd=self.work,
            env=self.env(GITHUB_OUTPUT=str(output_file), **extra),
            capture_output=True,
            text=True,
            check=False,
        )
        lines = [
            line.split("=", 1)[1]
            for line in output_file.read_text().splitlines()
            if line.startswith("should_run=")
        ]
        assert len(lines) == 1, f"expected one should_run output, got {lines!r}"
        return result, lines[0]

    def pinned(self) -> str:
        return self.pin.read_text().strip()


@pytest.fixture
def pr(tmp_path: Path) -> Fixture:
    fixture = Fixture(tmp_path)
    fixture.write("INLINE_JSON", [])
    fixture.write("TIMELINE_JSON", [])
    fixture.reviews()
    return fixture


def _review(sha: str, body: str, state: str = "COMMENTED") -> dict:
    return {
        "id": 1,
        "user": {"login": BOT},
        "body": body,
        "state": state,
        "commit_id": sha,
        "submitted_at": "2026-01-01T00:00:00Z",
    }


def _event(path: Path, action: str) -> str:
    path.write_text(json.dumps({"action": action}))
    return str(path)


def _delta(output: str) -> str:
    paths = [
        line.removeprefix("delta: ")
        for line in output.splitlines()
        if line.startswith("delta: ")
    ]
    assert len(paths) == 1, output
    return Path(paths[0]).read_text()


def test_an_unreviewed_unchanged_head_posts(pr: Fixture) -> None:
    assert pr.output() == f"post: {pr.reviewed} is still the head you reviewed\n"
    assert pr.pinned() == pr.reviewed


def test_start_records_one_snapshot_and_prepares_the_incremental(pr: Fixture) -> None:
    moved = pr.push_over_base_merge()
    pr.reviews(_review(pr.reviewed, "earlier finding"))

    result = pr.start()

    assert result.returncode == 0, result.stderr
    context = json.loads(result.stdout)
    assert context == {
        "head_sha": moved,
        "author": "human",
        "is_draft": False,
        "already_reviewed": False,
        "incremental_path": context["incremental_path"],
    }
    incremental = Path(context["incremental_path"]).read_text()
    assert "pr-2" in incremental
    assert "+b" in incremental
    assert "base-2" not in incremental
    assert "base.txt" not in incremental
    assert pr.pinned() == moved
    # The base the review judges, which a landing record must name.
    assert (pr.tmp_path / "reviewed-base").read_text() == "main\n"


def test_the_incremental_lists_the_branch_merge_but_not_the_bases_own(
    pr: Fixture,
) -> None:
    """A base that lands PRs as merge commits carries its own merges into the
    range. Each listed merge is one the reviewer is told to read with `--cc`."""
    _git(pr.origin, "checkout", "-q", "-b", "side", "main")
    _commit(pr.origin, "side.txt", "1\n", "side-1")
    _git(pr.origin, "checkout", "-q", "main")
    _git(pr.origin, "merge", "--no-ff", "-q", "-m", "Merge pull request #9", "side")
    pr.push_over_base_merge()
    pr.reviews(_review(pr.reviewed, "earlier finding"))

    incremental = Path(json.loads(pr.start().stdout)["incremental_path"]).read_text()

    assert "base merge: " in incremental
    assert "Merge pull request #9" not in incremental


@pytest.mark.parametrize("is_draft", [True, False])
def test_a_draft_mode_review_bases_an_incremental_only_while_the_pr_is_a_draft(
    pr: Fixture, is_draft: bool
) -> None:
    """A draft-mode review is the lighter pass. Once the PR is ready, an
    incremental over it would review the next push on its own and could approve
    a PR nothing read in full — and that review then stands at the head, so the
    queued `ready_for_review` run skips."""
    pr.push_over_base_merge()
    view = json.loads(Path(pr.env()["PR_JSON"]).read_text())
    view["isDraft"] = is_draft
    pr.write("PR_JSON", view)
    pr.reviews(_review(pr.reviewed, f"a light pass\n{DRAFT_REVIEW_MARKER}"))

    context = json.loads(pr.start().stdout)

    assert (context["incremental_path"] is not None) is is_draft


@pytest.mark.parametrize(
    ("author", "expected"),
    [
        ({"login": BOT, "is_bot": False}, "self"),
        ({"login": "app/dependabot", "is_bot": True}, "bot"),
        ({"login": "author", "is_bot": False}, "human"),
    ],
)
def test_start_classifies_the_author_against_the_bot_login(
    pr: Fixture, author: dict[str, object], expected: str
) -> None:
    """The bot's own account is a plain user to GitHub, so `self` comes from the
    login and only a third-party app reads as `bot`. Both mean the review session
    applies its own findings; the skill forks on this rather than judging it."""
    view = json.loads(Path(pr.env()["PR_JSON"]).read_text())
    view["author"] = author
    pr.write("PR_JSON", view)

    assert json.loads(pr.start().stdout)["author"] == expected


def test_start_reports_a_review_standing_on_this_head(pr: Fixture) -> None:
    pr.reviews(_review(pr.reviewed, "earlier finding"))

    context = json.loads(pr.start().stdout)

    assert context["already_reviewed"] is True
    assert context["incremental_path"] is None


def test_start_does_not_call_a_rewritten_head_reviewed(pr: Fixture) -> None:
    """A force push re-points the earlier review's `.commit_id` at the new head,
    so `last_review_sha == head_sha` reads as reviewed on code nothing read —
    and the incremental over that empty range under-reports every trivial-skip
    heuristic. `at_head` discounts the rewrite; both fields follow it."""
    rewritten = pr.force_push()
    pr.reviews(_review(rewritten, "finding on the discarded commit"))
    pr.write(
        "TIMELINE_JSON",
        [{"event": "head_ref_force_pushed", "created_at": "2026-06-01T00:00:00Z"}],
    )

    context = json.loads(pr.start().stdout)

    assert context["already_reviewed"] is False
    assert context["incremental_path"] is None


def test_ready_for_review_asks_for_a_full_review(pr: Fixture, tmp_path: Path) -> None:
    """Becoming ready asks for a full non-draft review, so neither shortcut is
    offered even though a draft-mode review anchors this commit."""
    pr.reviews(_review(pr.reviewed, DRAFT_REVIEW_MARKER))

    result = pr.start(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", "ready_for_review")
    )
    context = json.loads(result.stdout)

    assert context["already_reviewed"] is False
    assert context["incremental_path"] is None


@pytest.mark.parametrize("state", ["CLOSED", "MERGED"])
def test_a_closed_pr_is_skipped(pr: Fixture, state: str) -> None:
    pr.set_head(pr.head, state)

    assert pr.output() == f"skip: PR is {state}\n"


def test_a_moved_head_is_retargeted_with_a_scoped_delta(pr: Fixture) -> None:
    moved = pr.push_over_base_merge()

    output = pr.output()
    status = output.splitlines()[0]
    delta = _delta(output)

    assert status == f"post: re-targeted onto {moved} — read the delta before posting"
    assert pr.pinned() == moved
    assert "pr-2" in delta
    assert "base-2" not in delta
    assert "base merge: " in delta
    assert "Merge main into pr" in delta


def test_a_head_change_during_state_resolution_skips(pr: Fixture) -> None:
    rewritten = pr.force_push()
    pr.set_head(pr.reviewed)
    pr.set_resolver_head(rewritten)

    assert pr.output() == f"skip: HEAD moved to {rewritten} during the preflight\n"
    assert pr.pinned() == pr.reviewed


def test_a_close_during_preflight_skips(pr: Fixture) -> None:
    pr.set_final(state="CLOSED")

    assert pr.output() == "skip: PR is CLOSED\n"
    assert pr.pinned() == pr.reviewed


def test_a_head_change_during_final_read_skips(pr: Fixture) -> None:
    rewritten = pr.force_push()
    pr.set_head(pr.reviewed)
    pr.set_final(rewritten)

    assert pr.output() == f"skip: HEAD moved to {rewritten} during the preflight\n"
    assert pr.pinned() == pr.reviewed


def test_a_wrapped_outward_action_runs_only_on_a_stable_head(
    pr: Fixture, tmp_path: Path
) -> None:
    marker = tmp_path / "posted"

    result = pr.run(
        "--", BASH, "-c", 'echo posted > "$1"; echo \'{"id": 1}\'', "_", str(marker)
    )

    assert result.returncode == 0, result.stderr
    # The status goes to stderr, so the wrapped command's stdout stays
    # parseable by a pipe such as `| jq`.
    assert result.stderr == f"post: {pr.reviewed} is still the head you reviewed\n"
    assert json.loads(result.stdout) == {"id": 1}
    assert marker.read_text() == "posted\n"


def test_a_wrapped_outward_action_does_not_retarget(
    pr: Fixture, tmp_path: Path
) -> None:
    marker = tmp_path / "posted"
    moved = pr.push_over_base_merge()

    result = pr.run("--", BASH, "-c", 'echo posted > "$1"', "_", str(marker))

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == f"skip: HEAD moved to {moved} before the outward action\n"
    assert not marker.exists()
    assert pr.pinned() == pr.reviewed


def test_a_wrapped_outward_action_propagates_failure(pr: Fixture) -> None:
    result = pr.run("--", BASH, "-c", "exit 23")

    assert result.returncode == 23


def test_edit_review_allows_only_the_existing_orphan(
    pr: Fixture, tmp_path: Path
) -> None:
    marker = tmp_path / "edited"
    pr.reviews(_review(pr.reviewed, "body persisted before inline comments failed"))

    assert pr.output().startswith("skip:")
    result = pr.run(
        "--edit-review",
        "1",
        "--",
        BASH,
        "-c",
        'echo edited > "$1"',
        "_",
        str(marker),
    )

    assert result.returncode == 0, result.stderr
    assert marker.read_text() == "edited\n"


@pytest.mark.parametrize("existing_review", [False, True])
def test_edit_review_rejects_missing_or_different_orphan(
    pr: Fixture, tmp_path: Path, existing_review: bool
) -> None:
    marker = tmp_path / "edited"
    if existing_review:
        pr.reviews(_review(pr.reviewed, "different orphan"))

    result = pr.run(
        "--edit-review",
        "999",
        "--",
        BASH,
        "-c",
        'echo edited > "$1"',
        "_",
        str(marker),
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == (
        f"skip: {pr.reviewed} cannot edit requested orphan review 999\n"
    )
    assert not marker.exists()


def test_ready_for_review_keeps_a_full_review_standing_at_the_head(
    pr: Fixture, tmp_path: Path
) -> None:
    """A PR toggled back to ready with no push keeps its full review: `post`
    refuses to replace it, so `start` must not send the session to write one."""
    pr.reviews(_review(pr.reviewed, "A landing concern."))

    result = pr.start(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", "ready_for_review")
    )
    context = json.loads(result.stdout)

    assert context["already_reviewed"] is True
    assert context["incremental_path"] is None


def test_ready_for_review_does_not_override_edit_review_identity(
    pr: Fixture, tmp_path: Path
) -> None:
    marker = tmp_path / "edited"
    event = _event(tmp_path / "event.json", "ready_for_review")
    pr.reviews(_review(pr.reviewed, LEGACY_DRAFT_REVIEW_LINE))

    result = pr.run(
        "--edit-review",
        "999",
        "--",
        BASH,
        "-c",
        'echo edited > "$1"',
        "_",
        str(marker),
        GITHUB_EVENT_PATH=event,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == (
        f"skip: {pr.reviewed} cannot edit requested orphan review 999\n"
    )
    assert not marker.exists()


def test_a_large_delta_is_preserved_for_chunked_reads(pr: Fixture) -> None:
    pr.push_over_base_merge()
    big = "\n".join(f"line {i} of a regenerated file" for i in range(8000))
    head = _commit(pr.origin, "generated.txt", big, "pr-3")
    pr.publish(head)

    output = pr.output()
    delta = _delta(output)

    assert len(delta) > 200_000
    assert output.startswith(f"post: re-targeted onto {head}")
    assert pr.pinned() == head


def test_a_failing_scoped_log_aborts(pr: Fixture) -> None:
    pr.push_over_base_merge()
    pr.base = "0" * 40
    pr.set_head(pr.head)

    result = pr.run()

    assert result.returncode != 0
    assert result.stdout == ""


def test_a_moved_head_can_have_an_empty_delta(pr: Fixture) -> None:
    moved = pr.move_head_to_base()

    output = pr.output()

    assert output.startswith(
        f"post: re-targeted onto {moved} — read the delta before posting\n"
    )
    assert _delta(output) == ""
    assert pr.pinned() == moved


def test_a_force_push_is_left_to_the_queued_review(pr: Fixture) -> None:
    rewritten = pr.force_push()

    output = pr.output()

    assert output.startswith(f"skip: cannot re-target onto {rewritten}")
    assert pr.pinned() == pr.reviewed


def test_a_merge_base_error_aborts(pr: Fixture) -> None:
    pr.push_over_base_merge()
    fake_git = pr.bindir / "git"
    fake_git.write_text(
        f'''#!/usr/bin/env bash
if [ "$1" = "merge-base" ]; then exit 128; fi
exec "{pr.git}" "$@"
'''
    )
    fake_git.chmod(0o755)

    result = pr.run()

    assert result.returncode == 128
    assert "git merge-base failed with status 128" in result.stderr
    assert result.stdout == ""
    assert pr.pinned() == pr.reviewed


def test_an_existing_review_stops_a_duplicate(pr: Fixture) -> None:
    pr.reviews(_review(pr.reviewed, "findings"))

    assert "already carries" in pr.output()


def test_dedup_uses_the_retargeted_head(pr: Fixture) -> None:
    moved = pr.push_over_base_merge()
    pr.reviews(_review(moved, "findings from the queued run"))

    output = pr.output()

    assert f"{moved} already carries" in output
    assert pr.pinned() == pr.reviewed


@pytest.mark.parametrize(
    ("action", "body", "expected"),
    [
        ("ready_for_review", DRAFT_REVIEW_MARKER, "post:"),
        ("ready_for_review", LEGACY_DRAFT_REVIEW_LINE, "post:"),
        ("ready_for_review", "A landing concern.", "skip:"),
        ("synchronize", DRAFT_REVIEW_MARKER, "skip:"),
    ],
)
def test_only_ready_for_review_replaces_a_draft_review(
    pr: Fixture, tmp_path: Path, action: str, body: str, expected: str
) -> None:
    pr.reviews(_review(pr.reviewed, body))

    output = pr.output(GITHUB_EVENT_PATH=_event(tmp_path / "event.json", action))

    assert output.startswith(expected)


def test_an_unreadable_pr_fails(pr: Fixture) -> None:
    Path(pr.env()["PR_JSON"]).write_text("")

    result = pr.run()

    assert result.returncode != 0
    assert "could not read PR" in result.stderr
    assert result.stdout == ""


def test_a_failing_review_state_check_preserves_the_delta_for_retry(
    pr: Fixture,
) -> None:
    moved = pr.push_over_base_merge()
    Path(pr.env()["REVIEWS_JSON"]).write_text("")

    result = pr.run()

    assert result.returncode != 0
    assert result.stdout == ""
    assert pr.pinned() == pr.reviewed

    pr.reviews()
    output = pr.output()

    assert output.startswith(f"post: re-targeted onto {moved}")
    assert "pr-2" in _delta(output)
    assert pr.pinned() == moved


def test_a_failed_status_write_preserves_the_delta_for_retry(
    pr: Fixture, installed_runtime: tuple[Path, Path]
) -> None:
    moved = pr.push_over_base_merge()
    python, _ = installed_runtime
    command_dir = python.parent.parent / "commands"
    command_dir.mkdir()
    launcher = command_dir / "tend"
    shutil.copyfile(REPO_ROOT / "shared/steps/tend", launcher)
    launcher.chmod(0o755)

    result = subprocess.run(
        [
            BASH,
            "-c",
            'exec 1>&-; exec "$@"',
            "_",
            str(launcher),
            "runtime",
            "review-preflight",
            "post",
            PR,
        ],
        cwd=pr.work,
        env=pr.env(),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert pr.pinned() == pr.reviewed

    output = pr.output()

    assert output.startswith(f"post: re-targeted onto {moved}")
    assert "pr-2" in _delta(output)
    assert pr.pinned() == moved


@pytest.mark.parametrize("content", ["", "\n", "head", None])
def test_an_invalid_pin_file_fails(pr: Fixture, content: str | None) -> None:
    if content is None:
        pr.pin.unlink()
    else:
        pr.pin.write_text(content)

    result = pr.run()

    assert result.returncode != 0
    assert "does not hold a commit sha" in result.stderr
    assert result.stdout == ""


def test_start_refuses_a_head_that_moves_during_its_snapshot(pr: Fixture) -> None:
    """The PR view and the review-state read must describe one head, or the
    snapshot pairs one commit's reviews with another's diff."""
    rewritten = pr.force_push()
    pr.set_head(pr.reviewed)
    pr.set_resolver_head(rewritten)

    result = pr.start()

    assert result.returncode != 0, result.stdout
    assert "run start again" in result.stderr


def test_start_refuses_a_pr_whose_author_it_cannot_read(pr: Fixture) -> None:
    view = json.loads(Path(pr.env()["PR_JSON"]).read_text())
    pr.write("PR_JSON", view | {"author": {}})

    result = pr.start()

    assert result.returncode != 0, result.stdout
    assert "could not read PR #" in result.stderr
    assert "author" in result.stderr


# ---------------------------------------------------------------------------
# Pre-boot workflow gate (`review-preflight check`)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "action", ["opened", "synchronize", "ready_for_review", "reopened"]
)
def test_check_runs_on_an_open_unreviewed_pr(
    pr: Fixture, tmp_path: Path, action: str
) -> None:
    result, should_run = pr.check(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", action)
    )

    assert result.returncode == 0, result.stderr
    assert should_run == "true"


@pytest.mark.parametrize("state", ["CLOSED", "MERGED"])
def test_check_skips_a_closed_or_merged_pr_without_reading_reviews(
    pr: Fixture, tmp_path: Path, state: str
) -> None:
    pr.set_head(pr.head, state)

    result, should_run = pr.check(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", "synchronize")
    )

    assert result.returncode == 0, result.stderr
    assert should_run == "false"
    calls = Path(pr.env()["GH_CALLS"]).read_text()
    assert "/reviews" not in calls
    assert "/timeline" not in calls


@pytest.mark.parametrize(
    ("action", "review"),
    [
        ("synchronize", _review("HEAD", "earlier finding")),
        ("synchronize", _review("HEAD", "", state="APPROVED")),
        ("synchronize", _review("HEAD", DRAFT_REVIEW_MARKER)),
        ("opened", _review("HEAD", "", state="APPROVED")),
    ],
)
def test_check_skips_when_a_standing_bot_review_already_covers_the_head(
    pr: Fixture, tmp_path: Path, action: str, review: dict
) -> None:
    pr.reviews({**review, "commit_id": pr.reviewed})

    result, should_run = pr.check(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", action)
    )

    assert result.returncode == 0, result.stderr
    assert should_run == "false"


def test_check_runs_when_a_new_push_moves_past_the_reviewed_head(
    pr: Fixture, tmp_path: Path
) -> None:
    pr.reviews(_review(pr.reviewed, "", state="APPROVED"))
    pr.push_over_base_merge()

    result, should_run = pr.check(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", "synchronize")
    )

    assert result.returncode == 0, result.stderr
    assert should_run == "true"


@pytest.mark.parametrize("action", ["ready_for_review", "reopened"])
@pytest.mark.parametrize(
    "review",
    [
        _review("HEAD", DRAFT_REVIEW_MARKER),
        _review("HEAD", "full review concern"),
        _review("HEAD", "", state="APPROVED"),
    ],
)
def test_check_runs_on_ready_for_review_and_reopened_for_an_open_pr(
    pr: Fixture, tmp_path: Path, action: str, review: dict
) -> None:
    """Becoming ready or reopening an open PR can replace a draft review or wake
    landing on a head already reviewed, so both always boot without reading reviews."""
    pr.reviews({**review, "commit_id": pr.reviewed})

    result, should_run = pr.check(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", action)
    )

    assert result.returncode == 0, result.stderr
    assert should_run == "true"
    calls = Path(pr.env()["GH_CALLS"]).read_text()
    assert "/reviews" not in calls


def test_check_runs_when_a_force_push_rewrote_the_reviewed_head(
    pr: Fixture, tmp_path: Path
) -> None:
    """Force pushes re-point GitHub's earlier review commit_id at the rewritten
    head; `check` must use `at_head` rather than raw `commit_id == head_sha`."""
    rewritten = pr.force_push()
    pr.reviews(_review(rewritten, "", state="APPROVED"))
    pr.write(
        "TIMELINE_JSON",
        [{"event": "head_ref_force_pushed", "created_at": "2026-01-01T00:00:00Z"}],
    )

    result, should_run = pr.check(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", "synchronize")
    )

    assert result.returncode == 0, result.stderr
    assert should_run == "true"


@pytest.mark.parametrize(
    ("broken_key", "raw_body"),
    [
        ("FINAL_PR_JSON", ""),
        ("FINAL_PR_JSON", "<html>unicorn</html>"),
        ("FINAL_PR_JSON", '{"state": null}'),
        ("REVIEWS_JSON", ""),
        ("REVIEWS_JSON", '{"message": "Server Error"}'),
        ("BOT_HEAD_JSON", "{}"),
    ],
)
def test_check_fails_open_on_github_read_errors(
    pr: Fixture, tmp_path: Path, broken_key: str, raw_body: str
) -> None:
    pr.reviews(_review(pr.reviewed, "", state="APPROVED"))
    Path(pr.env()[broken_key]).write_text(raw_body)

    result, should_run = pr.check(
        GITHUB_EVENT_PATH=_event(tmp_path / "event.json", "synchronize")
    )

    assert result.returncode == 0, result.stderr
    assert should_run == "true"
    assert "::warning::" in result.stdout
