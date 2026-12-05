---
name: weekly
description: Weekly maintenance — dependency PRs, stalled issues, recent failure-mechanism sweep, and repo-specific weekly tasks.
metadata:
  internal: true
---

# Weekly Maintenance

## Step 0: Load required skills

- Load `/tend-ci-runner:run-tend` first, including its repo-specific overlay for Step 5.
- Read `/tend-ci-runner:review-runs`'s `references/parallel-maintenance.md` to divide the sweep's work.
- Load `/tend-ci-runner:post-to-github` before composing comments or reviews.
- Read `/tend-ci-runner:review`'s `references/approving.md` before approving.
- Load `/tend-ci-runner:dismiss-approval` if an earlier bot approval must be withdrawn.
- Load `/tend-ci-runner:merge-pr` for each safe dependency PR's landing decision.
- Load `/tend-ci-runner:notifications`, `/tend-ci-runner:triage` and `/tend-ci-runner:fix-a-bug` before Step 3, for **Recover issue work** and the sections it cites.
- Load `/tend-ci-runner:open-pr`, `/tend-ci-runner:push-commits`, and `/tend-ci-runner:monitor-ci` before Step 4.

## Step 1: Find dependency PRs

```bash
gh pr list --state open --limit 200 --json number,title,author,labels \
  --jq '.[] | select((.author.login | IN("app/dependabot", "app/renovate", "dependabot[bot]", "renovate[bot]")) or (.labels | any(.name == "dependencies")))'
```

`gh` reports a bot PR's author as `app/dependabot`; `dependabot[bot]` is the commit author. Both spellings stay in the filter so it holds whichever form a `gh` version returns.

If no dependency PRs are open, note "0 dependency PRs to process" and continue to Step 3 — do not exit; the remaining steps still apply.

## Step 2: For each dependency PR

1. Check CI status: `gh pr checks <number>`
2. If CI is passing, review the release notes, diff, and affected uses for compatibility. Check relevant behavior that CI does not cover.
3. If the update is compatible and verified, run the approval check in `/tend-ci-runner:review`'s `references/approving.md`, then check whether the bot has already approved this commit before approving — a dependabot PR open across multiple weekly runs (or already approved by `tend-review` on creation) would otherwise accumulate redundant approvals on the same `commit_id`:
   ```bash
   tend runtime bot-review-state \
     prepare-approval <number>
   ```

   If `already_approved` is true, skip posting another approval. Otherwise
   compose `$TMPDIR/review-body.md` per
   `/tend-ci-runner:post-to-github`. Give the
   reviewer the context for the approval: the upgrade's scope and the evidence
   relevant to its safety. Keep it concise and omit the inspection chronology.
   Use a file rather than an inline `--body` because a
   package name written as inline code puts a backtick in a double-quoted
   argument, and bash runs the span as a command. Then post, re-reading the sha
   from disk:

   ```bash
   # `commit_id` pins the approval to the commit that was checked. Unpinned,
   # GitHub anchors it at whatever is live when the POST lands — an approval
   # of code nothing checked, on a PR `nightly` rebases on purpose. Read the
   # sha first and bail if it isn't there: inlined as `$(cat ...)` a missing
   # file substitutes the empty string and the POST still runs, which is the
   # unpinned approval this pins against.
   CHECKED=$(cat "$TMPDIR/checked-head-<number>") || exit 0
   gh api "repos/{owner}/{repo}/pulls/<number>/reviews" --method POST \
     -f event=APPROVE -f commit_id="$CHECKED" -F body=@"$TMPDIR/review-body.md"
   ```

   For either path, follow **After the approval** in
   `/tend-ci-runner:review`'s `references/approving.md` before the next PR.
   Pin it to `head_sha` returned by `prepare-approval`; an already-approved
   head has no `checked-head-<number>` file.
4. If CI is failing, comment the failure summary per `/tend-ci-runner:post-to-github` and skip
5. If compatibility remains unresolved, investigate it. Where a required migration or product decision remains, report the specific blocker per `/tend-ci-runner:post-to-github` and skip approval.
6. On either skip path (4 or 5), dismiss an approval that predates the newest rewrite before you leave, per `/tend-ci-runner:dismiss-approval`. Both paths are reachable *because* a rebase changed something, and neither passes through item 3's guard — so the pre-rewrite approval stays the bot's latest review, re-anchored onto the current head, and the PR still reads as bot-approved while you comment that it isn't mergeable:
   ```bash
   tend runtime bot-review-state \
     dismiss-stale <number> \
     "Rebased since this approval; the new head is unreviewed."
   ```
   A dismissed review reports `DISMISSED` rather than `APPROVED`, so the filter stops matching it and a later run re-dismisses nothing.

## Step 3: Restart stalled issues

```bash
tend runtime idle-issues > "$TMPDIR/idle-issues.json"
```

Its `others` are the open issues the bot had the last word on, apps aside, that no assignee, Tend run or closing PR will act on; CI causes and reports, which `/tend-ci-runner:nightly` handles, and Tend's bookkeeping trackers are left out. Read each thread and its linked PRs, starting from `open_prs`. Where the bot owes the next step — an investigation or fix triage left unfinished, as **Retain engineering ownership** in `/tend-ci-runner:fix-a-bug` scopes it, including a recorded blocker that has since cleared — send the issue to a triage worker through **Recover issue work** in `/tend-ci-runner:notifications`. Otherwise leave it and post nothing.

## Step 4: Sweep for recent failure mechanisms

Fixes and multi-round reviews expose failure mechanisms already proven real in this repository. Sweeping the tree by those mechanisms catches sibling defects that file-by-file surveys miss, and tightening an existing check prevents the class from returning.

Collect the past week's merged pull requests (ordered by review activity) and the default branch's commits over the same window:

```bash
DEFAULT_BRANCH=$(gh repo view --json defaultBranchRef --jq '.defaultBranchRef.name')
git fetch origin "$DEFAULT_BRANCH"
git checkout "$DEFAULT_BRANCH" && git merge --ff-only "origin/$DEFAULT_BRANCH"
tend runtime recent-merged-prs > "$TMPDIR/recent-merged-prs.json"
SINCE=$(jq -r '.since' "$TMPDIR/recent-merged-prs.json")
git log --first-parent --since="$SINCE" --format='%h %s' "origin/$DEFAULT_BRANCH" > "$TMPDIR/recent-commits.txt"
```

If `recent-merged-prs` reports `truncated: true`, note that in the Step 6 summary rather than reporting full-week coverage.

1. **Extract concrete failure mechanisms.** Read the top entries in `$TMPDIR/recent-merged-prs.json` (which puts multi-round reviews first) and scan `$TMPDIR/recent-commits.txt` for merged bug fixes, reverts, and follow-up fixes. Inspect the diffs and review threads of the strongest candidates — starting with review findings that pointed to the same pattern elsewhere in the repository and that the merged PR left unfixed — and distill the distinct, searchable failure mechanisms they expose (for example, a missing guard on a sibling variant, a side effect that clobbers neighbouring state, a caller bypassing a canonical helper, a broad linter or test carve-out hiding real violations, or a test helper gap that lets defects pass unchecked). Focus on the few mechanisms most likely to recur elsewhere in the repository, and skip mechanisms whose originating change already swept the whole tree. If the week had no substantive fixes or review findings, note that and continue to Step 5.
2. **Sweep the whole repository per mechanism.** Search across the entire codebase for each mechanism by its underlying operation, selector, API call, or suppression — not only by the originating PR's symbol name or directory. Check linter, type-checker, and test configuration for narrow path filters or carve-outs that exempt sibling code from an existing guard.
3. **Check existing work and verify every candidate.** Before writing code or filing an issue for a finding, check open issues and PRs for active owners and run **Fetch the prior rejection before re-deriving a fix** in `/tend-ci-runner:open-pr`. Drop candidates that are unreachable, already guarded, or intentional, and confirm each remaining defect with a failing-before reproduction per `/tend-ci-runner:fix-a-bug`.
4. **Fix each mechanism and extend the check that missed it.** Group confirmed findings by mechanism. Where siblings bypassed a canonical helper or sat behind a lint carve-out, move callers onto the canonical helper and narrow or delete the carve-out rather than patching each call site. Where the repository already has a matching linter, static check, or invariant test suite, extend it to catch the class in CI. Route each confirmed mechanism per **Filing issues in this repo** in `/tend-ci-runner:open-pr` and `/tend-ci-runner:review-runs`'s `references/parallel-maintenance.md`: delegate independent mechanisms to their own triage issues (carrying the originating PR or commit, every confirmed site, the reproduction, and the remedy including any helper consolidation or matching check to extend), or open an atomic PR directly from `origin/$DEFAULT_BRANCH` — clearing **The local bar** in `/tend-ci-runner:fix-a-bug`, opening it per `/tend-ci-runner:open-pr`, and finishing per **Complete the task before ending the turn** in `/tend-ci-runner:run-tend`.

## Step 5: Repo-specific weekly tasks

Perform any weekly maintenance the loaded `running-tend` overlay defines, following the repo's PR title conventions. If it defines no weekly tasks (or none are due this week), say so in the summary.

## Step 6: Summary

Report: dependency PRs processed/approved/skipped (with reasons), issues sent to triage, failure mechanisms swept (candidates confirmed vs dropped, PRs or issues opened, and any coverage truncation), and repo-specific weekly tasks completed (or "no repo-specific weekly tasks defined" / "no weekly tasks due").
