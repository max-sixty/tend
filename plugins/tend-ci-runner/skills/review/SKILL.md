---
name: review
description: Reviews a pull request for code quality and correctness. Use when running as an automated PR reviewer.
argument-hint: "[PR number]"
metadata:
  internal: true
---

# PR Review

Review a pull request.

**PR to review:** $ARGUMENTS

## Workflow

Follow these steps in order.

### 0. Load required skills

- Load `/tend-ci-runner:run-tend` first, including its repo-specific overlay.
- Load `/tend-ci-runner:post-to-github` before composing the review or any inline reply.
- Load `/tend-ci-runner:code-review` before the structured second pass.
- Load `/tend-ci-runner:open-pr` if editing the PR description, `/tend-ci-runner:dismiss-approval` if withdrawing a standing approval, and `/tend-ci-runner:monitor-ci` after approving or pushing a fix.
- Load `/tend-ci-runner:push-commits` before pushing a fix and `/tend-ci-runner:merge-pr` for the landing decision.

### 1. Pre-flight checks

Before reading the diff, run the initial snapshot. It pins the open head, resolves the bot's review state, and prepares the accurate incremental when one applies:

```bash
tend runtime review-preflight start <number>
```

On `skip`, finish. Otherwise read every previous bot review and the conversation:

```bash
tend runtime bot-review-state \
  feedback <number>
```

These snapshot fields decide how much of the workflow runs:

- **`already_reviewed`** — a bot review already stands on this exact commit. Skip the diff and duplicate posting, then continue to **Resolve handled findings** and the remaining workflow. If the conversation holds an unanswered question directed at the bot, proceed so the review can answer it.
- **`author`** — who acts on the findings. On `human`, the author does. On `self` (this bot's PR) or `bot` (Dependabot, renovate), nobody else will, so this run is the author as well as the reviewer: it posts the review, then applies the findings itself in one push per **Push fixes**. A run that ends on the review leaves its findings to nobody. `self` also rules out an `APPROVE`, which GitHub rejects from a PR's author.
- **`is_draft`** — follow `references/draft-mode.md`: a lighter review submitted as `COMMENT` only, carrying the hidden draft marker, with no CI polling and no pushes.
- **`incremental_path`** — the bot reviewed an earlier commit on this PR, and the file named holds what was pushed since: each commit with its per-file line counts and its patch, then the base merges. Read the whole file the way `references/re-targeting.md` reads a delta file: both logs, and `git show --cc` on each base merge, since what a merge itself changed is part of the push. Review as a person returning to the PR would. The new commits get the close read, with the whole PR (`gh pr diff <number>`, merge-base→head, the same diff **Read and understand the change** uses) and the earlier reviews in view: whether the push answers what was raised, and whether the PR still holds together with it in. Code the earlier review covered isn't audited line by line again, though a problem you notice in it still counts. Neither the incremental nor that diff leaks base-branch churn: the incremental excludes everything reachable from the base tip, so a base merge's own commits are not counted as new PR work, and base-merge commits never enter the three-dot diff.

The incremental scopes the *review*, not anything this run writes about the PR as a whole: if you also edit the PR description, scope its claims to the merge base per **Keeping PR titles and descriptions current** in `/tend-ci-runner:open-pr`.

If the incremental changes are trivial, skip steps 2–5 and go directly to **Resolve handled findings** for bot threads addressed by the new changes. Then use **Submit** for the current-head verdict, including its author-readiness and self-authored exceptions, before **Complete the review**. Rough heuristic: changes under ~20 added+deleted lines that don't introduce new functions, types, or control flow are typically trivial.

**Commit and PR authorship do not affect review behavior.** Apply the same trivial-vs-substantive heuristic regardless of who pushed the new commits. When `tend-notifications` or `tend-triage` pushes a fix to a human-authored PR, reviewing (and re-approving) the updated state is expected — the reviewer role is independent of commit authorship.

**A dismissal on push is not a verdict.** Where the repository's rules dismiss stale approvals, GitHub dismisses the bot's approval on every push and records the pusher as the timeline event's `actor`. That `review_dismissed` event carries `dismissed_review.dismissal_commit_id` and a null `dismissal_message`; a person's dismissal carries their message and no dismissal commit. Review the new head as usual after an automatic one. Only a dismissal with a message is a signal to read.

**Apply the sibling-workflow dedup rule from `/tend-ci-runner:post-to-github`** to both the review body and inline comments. If a prior bot comment in the conversation already covers a point — a previous review on this or an earlier commit, a `tend-mention` reply, a `tend-triage` post, anything from a tend workflow — omit it from this review and stick to diff-grounded findings. If that leaves no new diff-grounded finding on the incremental changes and the only outstanding concern is a still-unresolved thread from an earlier bot review whose finding still holds the change, do not post a new review: that thread already blocks the PR, and restating "the prior thread still applies" on every push is noise. Resolve any bot threads the new commits addressed (**Resolve handled findings**), then finish without posting. When no concern remains, follow **Submit** for the current-head verdict. When concurrent runs race (a new push while the first run is still responding), both see the same unanswered question — check whether a bot reply exists after the question's timestamp before answering. Address remaining unanswered questions in the review body (not via `gh pr comment`).

### 2. Check for overlapping PRs

Before reading the diff, scan other open PRs for file overlap. If another PR touches the same files with a similar fix, flag it in the review so one can be closed as a duplicate.

### 3. Read and understand the change

1. Read the PR diff with `gh pr diff <number>`.
2. Before going deeper, look at the PR as a reader would — not just the code, but the shape: what files are being added/changed, and does anything look off?
3. Read the changed files in full (not just the diff) to understand context.

### 4. Review

Scale depth to the change. A docs-only PR or a mechanical rename needs a skim for correctness, not the full checklist. A new algorithm or state-management change needs trace analysis. Don't over-analyze trivial changes.

Check the project's instruction files for language-specific review criteria and conventions. Load any project-specific review skill if available.

**Code quality:**

- Is the code clear and well-structured?
- Are there simpler ways to express the same logic?
- Does it avoid unnecessary complexity?

**Correctness:**

- Are there edge cases that aren't handled?
- Could the changes break existing functionality?
- Are error messages helpful and consistent with the project style?
- **Trace failure paths, don't just note error handling exists.** For code that modifies state through multiple fallible steps, walk through what happens when each error fires. What has already been mutated? Is the system left in a recoverable state?

**Testing:**

- Are the changes adequately tested?
- Where a doc comment and the code disagree, the finding is which one is wrong — don't suggest a test that pins the current output, which freezes behavior nobody has called intended.
- Where a red test meets a change, in this PR or one it repairs, judge the resolution, and any you suggest, by **Weigh intent and interface when a test goes red** in `/tend-ci-runner:fix-a-bug`. A test rewritten to accept behavior the change never meant to move is a regression, not a fix.

**Same pattern elsewhere:**

When a PR fixes a bug or changes a pattern, search for the same pattern in other files, and report each other place it occurs as a finding.

**Citing code outside the diff:**

The checkout uses `refs/pull/N/merge`, so you read the merged tree (PR head + current base branch). When a finding involves code outside `gh pr diff` — code the PR didn't touch but now interacts with — identify the interacting code by semantic anchor (selector, function name, declaration text) and quote enough of the relevant property/value that the reader can grep for it. Don't lead with the line number: the author's local branch may be behind main, so line numbers from the merged tree won't match their checkout, and a line-number-first citation reads as a hallucination when they check the line on their stale branch. Same principle as the `blob/main/...#L42` link rule in `/tend-ci-runner:run-tend` — line numbers are fragile across diverging refs.

**Duplication check:**

For anything the diff introduces that answers a question the codebase may already answer — a function or type, a constant, a selector, a style rule, a check written inline inside a new helper — search for that question, not only the name. LLM-generated code frequently reinvents internal APIs — this is the highest-value check for externally contributed PRs.

Two search strategies, both required:

1. **Similar names, signatures, and values.** Search for functions with similar names, return types, or parameter types, and for the same literal value or rule body.
2. **Overlapping subgoals.** Identify the intermediate steps the new code performs and search for existing code that does the same sub-tasks.

A copy whose comment names its source is still a copy. Flag each duplicate by the shared fact it restates and where the original lives. Where the new code can't reach the original — a private helper, a module its package can't import, the same fact stated in another language or data file — say so, since sharing it would then mean exporting, moving, or generating it.

### 5. Second pass

Run a `/tend-ci-runner:code-review` pass in the PR's merged tree, over the PR's diff. When an incremental applies, give it the incremental file as the diff to work through, with the PR's diff and the earlier reviews as context; a ref range built from the file's commits would pull base-branch churn back in. Every review that reaches this step runs one — trivial diffs included; **Review**'s depth-scaling sets how deep the pass goes, never whether it happens. It's a structured second pass — correctness and cleanup angles, then a verify pass — that returns findings rather than posting anything, and it supplements **Review**'s manual checks rather than replacing them.

Scale its depth to how core the change is:

- Peripheral or mechanical (config, dependency bumps, test-only, docs that don't assert how the code behaves): tell it the change is peripheral, so it runs the short angle set in one pass.
- The project's core logic, or prose asserting how it behaves: tell it the change is core, so it covers every angle and sweeps for gaps. Prose is checked by reading the code it describes, so a one-line Markdown diff can still be core.

What counts as core is repo-specific; let the project's own instruction files, a repo review skill, or your judgment decide. Both passes feed one verdict: fold its findings into the review **Submit** posts. It only reports back — it never posts a review, comment, or commit of its own, so the dedup and single-review path is preserved. Its findings are not the review: when it returns, continue to **Submit**.

### 6. Submit

**For a review that reached the second pass, before submitting, say what that pass examined and returned**: the angles it covered, the candidates each raised with their verdicts, refuted ones included, and the findings that survived. That statement is a compliance check: say it in the session, not the review body, so an empty-body `APPROVE` stays empty. The findings themselves still get folded into the review, per **Second pass**. A bare "no findings" is not that statement — a pass that worked its angles can name what it checked and why each candidate fell. If you can't, the pass didn't run — go back to **Second pass** and run it. A full review that reaches this point without it is not submittable. The trivial-increment and dedup paths under **Pre-flight checks** skip the second pass and are exempt.

**An `APPROVE` tells the maintainer the whole PR is worth merging, which takes more than being correct.** Before one, including after a trivial increment, and on a self-authored PR before the silence that stands in for one, say in the session who loses what if this never merges and how they come to need it (a report, or a case the author constructed), what it adds that later changes must keep working, and the cheapest other way to get that benefit, including changing nothing. Approve when the benefit pays for what it adds, no other way costs materially less, and no finding holds the change. Otherwise submit `COMMENT` naming what holds it: the cost, the cheaper way, or the finding. A `COMMENT` leaves the decision with the maintainer, and an `APPROVE` tells them none is needed.

**A finding holds the change only when it is worth another round before merging.** Weigh what the code's users and maintainers would see if the PR merged as it stands, how often, and how hard that would be to undo afterwards. A defect on a path people take, a regression, or a mistake in an interface others will build on usually holds it. A path nothing reaches yet, a comment or document left describing the old behavior, or a cleanup a later change can make usually doesn't. Tell the author those too, in the review body; an `APPROVE` that carries them leaves the author free to take each one up or leave it.

**Unless the author withheld merge readiness.** When the PR body — or a later comment from the author or a maintainer — says the change should not merge yet — "should not merge until…", "not ready", design questions the author calls unresolved — the verdict is withheld the same way the draft flag withholds it, and plenty of contributors state it in prose rather than toggling draft. Submit `COMMENT` instead, naming the stated blocker that holds the verdict. Your own findings being closed out does not clear it: "everything the reviewer raised is fixed" and "the author says this must not merge" are independent conditions, and only whoever stated the blocker retracts it. The asymmetry is why this is worth a condition: withholding a warranted approval costs a re-review on the next push, while an `APPROVE` standing on a PR its author gated is a wrong outward signal that persists until someone notices.

**A `COMMENT` that holds the verdict names its reason once.** On a later pass that finds nothing new, stay silent rather than restating it. The thread-keyed silence under **Pre-flight checks** doesn't reach a body-only `COMMENT`. A repo that requires an `APPROVE` body doesn't lift the body dedup there either: the body covers what this head changes, not a reworded copy of an earlier review's opener.

```bash
# An approval with nothing to say. One that carries findings is built like any
# review with a body, per references/inline-comments.md.
# Read the sha first and bail if it isn't there: inlined as `$(cat ...)` a
# missing file substitutes the empty string and the POST still runs, which is
# the unpinned review this pins against.
REVIEWED=$(cat "$TMPDIR/reviewed-head") || exit 0
tend runtime review-preflight post <number> -- \
  gh api "repos/{owner}/{repo}/pulls/<number>/reviews" --method POST \
    -f event=APPROVE -f commit_id="$REVIEWED" -f body=""
```

Before composing findings, apply the bar in **Output** of `/tend-ci-runner:code-review` to each candidate. The review is feedback for the author, not a record of the reviewer's work: each finding says what is wrong and what it means for the people who use or maintain the code, with enough mechanism and evidence to be credible. Whether and how to change the code is the author's call, so a finding leaves out the remedy: no `suggestion` block, replacement text, or instruction naming the edit, unless the repository's instructions or the author ask for one. GitHub labels the review approved or commented above its body, so the body opens with the first finding. Correct paths, unaffected behavior, verification inventory, and search history stay in the session. Follow **Reader-facing prose** in `/tend-ci-runner:run-tend` for any supporting detail.

Don't explain what the code does — the author wrote it. Don't nitpick formatting — that's what linters are for.

<example>
<bad reason="Reports a correct path and the reviewer's verification, but gives the author nothing to act on">

Bad:

```
The new delegation path looks correct. I also verified that the threshold logic is unchanged.
```

</bad>
<good reason="Names what a user would meet and leaves the fix to the author">

Good:

```
The failure message still names the removed local path, so it directs users to an option that no longer exists.
```

</good>
</example>

**A `COMMENT` that holds the change never leaves a standing approval behind — dismiss it.** GitHub moves `reviewDecision` only on an `APPROVED` or a `CHANGES_REQUESTED`, so a `COMMENT` posted over the bot's own earlier approval leaves the PR reading as bot-approved and mergeable over what you just said holds it. How the head moved makes no difference: an ordinary push leaves the approval standing exactly as a rewrite does. So whenever this round posts a `COMMENT` that withholds the verdict, dismiss the approval that still decides the PR — after the review POST lands, so a failed post doesn't leave the PR with neither a verdict nor findings. A finding that holds the change is the common case, but the withheld-merge-readiness `COMMENT` above is reachable with an approval already standing, and it leaves the same wrong signal: the PR reads bot-approved while the review names a blocker. A `COMMENT` that withholds nothing does not qualify — the unanswered-question exception under **Pre-flight checks** posts one at a head the approval already covers, and dismissing there withdraws a verdict the code still earns. `/tend-ci-runner:dismiss-approval` covers the conclusions reached from outside the PR, which no review round fires on.

```bash
# Re-read rather than reusing the pre-flight blob — a whole review has passed since.
# The script no-ops once a dismissal or later CHANGES_REQUESTED has cleared it.
tend runtime bot-review-state \
  dismiss <number> "Superseded by the review on a later commit."
```

**Form your own opinion independently.** Do not factor in other reviewers' comments or approvals when deciding whether to approve — the value of this review is as an uncorrelated signal.

**When confidence is low**, go beyond checking the implementation — question the approach: "Does this bypass or duplicate an existing API?" "What does this change *not* handle?"

**Attribute a withheld approval to whatever actually decided it.** Cite the repo's instructions as the reason only when you can name the file and heading they live in. When the call is your own judgment, identify the risky consequence and the human decision it needs; judgment is sufficient authority without inventing a repository policy.

**Self-authored PRs** (`author: self`): Complete steps 2–5 — self-review catches real issues (lint failures, edge cases) and is intentionally valuable. Do NOT attempt an `APPROVE` — GitHub rejects self-approvals. That covers the pre-flight close-out approvals too: on a self-authored PR the threads are the only thing to close out. With concerns, submit them as a `COMMENT` and carry on through **Push fixes**, which applies those that hold the change. With none, stay silent and continue to **Resolve handled findings** and the remaining workflow. The self-review exists to find concerns, not to publish a clean-path verdict or proof that earlier findings were resolved. Always post a current CI failure as a `COMMENT` because it is itself a concern.

**Not confident enough to approve** (unfamiliar module, subtle logic): Add a `+1` reaction instead — no review needed unless there are specific observations.

```bash
gh api "repos/{owner}/{repo}/issues/<number>/reactions" -f content="+1"
```


#### Posting

Before composing the final payload, run the preflight without a command. It checks the PR is open, re-targets onto a newer descendant head, and stops duplicate reviews:

```bash
tend runtime review-preflight post <number>
```

On `skip`, post nothing. If the pinned head already carries a review, continue to **Resolve handled findings** and the remaining workflow; a closed PR or a moved head ends this pass. A re-targeted result prints `delta: <path>` and updates `$TMPDIR/reviewed-head`: follow `references/re-targeting.md` before posting, then run the preflight again. Do not post from the re-targeting pass.

A non-zero exit from this commandless check means nothing was decided. Fix the
error and re-run it. In command mode below, `post:` means the outward command
was attempted; handle that command's failure directly. For a review POST that
returns 422, use the recovery procedure in `references/inline-comments.md` instead of blindly
rerunning the preflight.

Every review POST passes its `gh api` command to the preflight after `--`, which runs it only if the pinned head is still open and unreviewed. In that mode the preflight does not re-target.

**Pin every review to the commit you read** — `commit_id` in every posting recipe, read back from `$TMPDIR/reviewed-head`, which **Pre-flight checks** wrote and the posting preflight rewrites if HEAD moved. Two things depend on the pin. GitHub otherwise anchors the review at whatever is live when the POST lands, so the review claims code this session never saw. And the anchor is what the next run's pre-flight reads as `already_reviewed`: pinned to the head you re-targeted onto, the queued run finds that head already reviewed and finishes without posting a second review of the same code.

**Before `APPROVE` specifically**, run the approval check in `references/approving.md` — a real red or an author-stated blocker withholds the approval.

Post at most one review per run. Give the current-head verdict (**approve** or **comment**, never "request changes") per the rules above. If the dedup rule above left nothing new and a prior unresolved bot thread still holds the change, post nothing; the earlier review remains the active verdict. Post reviews through the reviews endpoint, not `gh pr comment`. Note: a `COMMENT` review requires a non-empty body — if there's nothing to say and no prior concern stands, use the approve-with-empty-body pattern.

**An inline comment is for a finding that holds the change.** It opens a thread, which reads as a hold until someone resolves it. So a finding that holds the change goes on the line it concerns, and every other finding goes in the review body, cited as **Citing code outside the diff** describes, unless it carries a `suggestion` block, which GitHub shows only inline. A holding finding on lines outside the diff goes in the body too.

Build the review payload — inline comments, `commit_id`, the preflight-wrapped POST — per `references/inline-comments.md`, which also carries the 422 recovery.

### 7. Resolve handled findings

After submitting the review, check whether the new changes answer any unresolved bot thread, and resolve each one they answer.

**Resolve a thread once the new changes answer its finding.** The author chooses how to answer a finding, so read the new code for whether the problem is still there and still matters, not for a particular edit. Rewording that leaves the text inaccurate doesn't answer it. When in doubt, leave the thread open for a human reviewer.

**Self-authored PRs are especially risky.** When the bot is both author and reviewer, there is a bias toward accepting the code's own claims. Treat self-authored thread resolution with extra skepticism — read the code and verify the claim independently rather than trusting the doc comment or commit message.

```bash
tend runtime bot-review-state \
  feedback <number> | jq '.review_state.bot_login as $bot |
    [.review_threads[] | select(.is_resolved == false and .comments[0].author == $bot)]'
# Read each thread's discussion; resolve only after verifying its substance:
tend runtime bot-review-state \
  resolve-thread <thread-id>
```

Outdated comments (null line) are best-effort — skip if the original context can't be located.

### 8. Push fixes

Pushing to the branch under review fires `synchronize`, which queues another run behind this session rather than cancelling it. Submit the review (**Submit**) and resolve threads (**Resolve handled findings**) before pushing, so the review documents the code the fix responds to. Batch every fix into a single push; each push costs another review round. Poll the pushed fix's CI to green per `/tend-ci-runner:monitor-ci` before ending the session, except where **Without the CI wait** in `references/approving.md` hands that to the queued run; the queued run reviews the new HEAD.

Before the push, review the fix itself per **Review the change before the push** in `/tend-ci-runner:push-commits`. Leave the review pinned to the head you reviewed. **Submit**'s re-targeting is for pushes by others during the review; re-target onto your own fix and the queued run reads that head as already reviewed, then finishes without looking at the fix. That run reviews the pushed head and resolves the threads the fix addressed.

**PRs with no human author** (`author: self` or `bot`): Nobody else will act on the feedback — a third-party bot doesn't read it, and on your own PR you are the author. A review that only describes the fix leaves the PR red and pushes the work onto a maintainer — the opposite of the point. If you can articulate the fix for a finding that holds the change, apply it: commit and push it to the PR branch. "Not a one-token change" and "more than one syntactically valid form exists" are **not** reasons to defer — pick the option most consistent with the surrounding code and the repo's existing conventions, push it, and note any alternative in the review. Having to choose is a reason to defer only when *no defensible default exists*: a genuine semantic ambiguity that needs maintainer intent, not merely a fix that took thought to derive. An option that needs that intent, such as a new flag or an output-format change, doesn't block one that doesn't: push the one that doesn't and leave the other to the review. If the review already worked out the answer, that answer is pushable. Rebase onto the latest target branch first if the branch is behind.

Leave the other findings in the review for a maintainer to weigh. Every fix is a new diff for the queued run to review, and a review usually finds something, so the rounds don't end on their own, and the bar for holding the change for another one rises with each round.

If the rounds are thrashing, with findings of one kind recurring or each fix drawing the next finding, hold your own view of the change with less confidence. Lean the way the project leans, and say in the review that the approach is what's in question.

**Human PRs** (`author: human`): the findings are the author's to act on. Push to their branch only when they ask.

```bash
gh pr checkout <number>
git add <files>
git commit -m "fix: <description>"
git push
```

Then record the push per **After the push** in `/tend-ci-runner:push-commits`.

### 9. Complete the review

If you pushed fixes, finish per **Push fixes**.

Otherwise, for a non-draft head meeting **Reviewed head** in
`/tend-ci-runner:merge-pr`, obtain CI evidence pinned to `$TMPDIR/reviewed-head`
per `/tend-ci-runner:monitor-ci`, then handle it per **After the approval** in
`references/approving.md` to complete the landing decision. When the prompt
says the review's CI wait is off, follow **Without the CI wait** in
`references/approving.md`.
