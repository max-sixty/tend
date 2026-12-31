---
name: push-commits
description: Push to a branch. Use before `git push`, merging the default branch into a PR branch, `gh pr close`, a revert, or a force-push.
metadata:
  internal: true
---

# Pushing to a PR branch

- [Pushing to PR branches](#pushing-to-pr-branches)
  - [Review the change before the push](#review-the-change-before-the-push)
- [Reviews arriving during verification](#reviews-arriving-during-verification)
- [Comments arriving on a bot PR you are working on](#comments-arriving-on-a-bot-pr-you-are-working-on)
- [Merging upstream into PR branches](#merging-upstream-into-pr-branches)
- [A terminal action collides with branch state, not comments](#a-terminal-action-collides-with-branch-state-not-comments)

## Required skills

- Load `/tend-ci-runner:code-review` when **Review the change before the push** calls for a structured pass.

## Pushing to PR branches

Always use `git push` without specifying a remote — `gh pr checkout` configures tracking to the correct remote, including for fork PRs. Specifying `origin` explicitly can push to the wrong place.

If pushing fails (fork PR with edits disabled), fall back to posting code snippets in a comment. Don't reference commit SHAs from temporary branches — post code inline.

### Review the change before the push

Before the push that opens a PR, and before pushing a fix to a PR under review, review the diff you are about to push, at a depth set by what the change touches and how likely it is to be wrong. A docs, config, or mechanical change gets a read-through. A change to the project's logic, to what it writes on a user's behalf, or to a helper with other call sites gets `/tend-ci-runner:code-review` over the diff and a search for the same pattern elsewhere. Fold what you find into the same push; the queued review is otherwise the first pass over the change, and each round that finds something is another session.

### Batch the push — every push costs a reviewer round

`tend-review` triggers on `synchronize` under a per-PR concurrency group with `queue: max` and without cancel-in-progress: pending PR events within GitHub's queue limit wait while a review session runs. A push that lands mid-review is folded into the review that session posts, anchored at the live head; the queued run then boots, finds that head already reviewed, and finishes without posting. Nothing within that limit is killed or replaced, but every push still costs a session, and one that lands after the review posts costs a full review.

- **Commit everything before `gh pr create`.** Changelog entries, test pins, and formatting fixups belong in the initial push, not a follow-up thirty seconds later.
- **Make the commits, then push once** — not a push after each commit. Amends and rebases count: a force-push fires `synchronize` too.

A follow-up push that acts on information the session didn't have at push time — review feedback, a red check — earns its round. What's wasteful is splitting work you already have into several pushes.

### Re-check PR state before pushing a follow-up commit

Any wait that lets time pass — a CI poll, coverage fetch, sleep, background task — also gives a maintainer time to merge or close the PR. After waiting:

```bash
STATE=$(gh pr view <N> --json state --jq '.state')
[ "$STATE" = "OPEN" ] || { echo "PR #<N> is $STATE — skipping push"; exit 0; }
```

If the PR is merged, the work is superseded. Comment if a real gap remains; do not push to the now-orphan branch. After merge, `gh pr view <N> --json headRefOid` returns the SHA at merge time and never advances — polling it for a new push is a guaranteed deadlock.

### Re-check the head SHA before the expensive verify, not just before the push

Another tend session can push to the branch while you edit it: the session that opened the PR closing a red gate, a review applying its findings, or a repair tend-land started. Find that out at `git push` and the suite you just ran was scoped against a stale head, so the whole verify cycle is paid again after the rebase. Record the head before editing and re-check it immediately before each expensive step — full test suite, coverage or snapshot regeneration, a long build:

```bash
HEAD_OID=$(gh pr view <N> --json headRefOid --jq '.headRefOid')
# ...edits...
read -r NOW_OID NOW_STATE < <(gh pr view <N> --json headRefOid,state --jq '"\(.headRefOid) \(.state)"')
[ "$NOW_OID" = "$HEAD_OID" ] && [ "$NOW_STATE" = "OPEN" ] \
  || echo "sibling pushed or PR closed — fetch and re-scope before verifying"
```

`state` rides along on the same call because a merged or closed PR freezes `headRefOid` at its merge-time value (see above) — the OID comparison alone passes and the expensive step runs on work that is already superseded. On a non-`OPEN` state, stop per the subsection above rather than re-scoping.

If it moved, `git fetch` and read the new commits before verifying: drop whatever the sibling already landed, rebase what's left, and verify once against the new head. Expect the overlap rather than treating it as a surprise — a reviewer and a coverage gate reading the same new code ask for the same missing test. The runs API can't substitute for this check: a `schedule` or `repository_dispatch` run reports `head_branch: main`, not the branch it is editing, so a live sibling is invisible there.

## Reviews arriving during verification

`tend-review` fires on a PR you open. A review arriving while you poll belongs
to its reviewer: on bot-authored PRs that session acts on its own findings.
Finish your verification without racing its edits, and identify that review
as the owner of the remaining work. A session dispatched to answer a specific
review owns it normally.

On a human-authored fork PR, the reviewer posts findings and does not apply
them. If you pushed under a maintainer directive, act on findings against your
commits before ending. Otherwise name them as unaddressed and unowned. Findings
on the contributor's own commits already reached them.

## Comments arriving on a bot PR you are working on

Where `tend-mention` is enabled (the default), every comment a person leaves on
a PR the bot authored starts a `tend-mention` session, and that session owns
the comment. When one lands on a bot PR this run opened or is continuing while
you keep working — polling its CI, continuing a sweep — finish your own
verification, name that session as the owner of the request, and don't take
the request up yourself; two sessions acting on one comment duplicate the work
and its PRs. A session dispatched to answer that comment owns it normally.

## Merging upstream into PR branches

When merging the default branch into a PR branch, **never use `--allow-unrelated-histories`**: if `git merge` fails because no merge base exists, the checkout is broken (usually shallow — re-checkout with `fetch-depth: 0`), and forcing the merge creates add/add conflicts in every file. If the merge fails because untracked files would be overwritten, stash them (`git stash --include-untracked`, merge, `git stash pop`) rather than deleting them.

## A terminal action collides with branch state, not comments

The pre-post re-fetch in `/tend-ci-runner:post-to-github` counts comments and reviews, because that is what a duplicate *post* collides with. Closing a PR, reverting it, or force-pushing over it collides with **commits** instead, and a sibling session's pushed, CI-green commit is invisible to all three checks a session typically runs first: a comments-and-reviews re-fetch, the `state == OPEN` check under **Re-check PR state before pushing a follow-up commit**, and a re-read of the review bodies that prompted the action. `--delete-branch` turns that blind spot destructive — the branch ref goes and the commit survives only through the PR ref.

So before `gh pr close`, a revert, or a force-push, re-read the branch itself rather than the thread:

```bash
gh pr view <N> --json headRefOid,commits,comments,reviews \
  --jq '{head: .headRefOid, commits: [.commits[].oid],
         comments: (.comments | length), reviews: (.reviews | length)}'
```

If the head moved past the SHA you last pushed, a sibling acted on this PR while you waited — read its commits before deciding. Usually it applied one of the remedies you were weighing, which changes what the close is *for*, not whether to close: a PR whose premise a review invalidated is still yours to withdraw, and the session holding the PR is the one that can. Say what the sibling landed and why the close stands anyway, so the thread reads as one decision instead of two contradictory ones, and drop `--delete-branch` so that work stays reachable.
