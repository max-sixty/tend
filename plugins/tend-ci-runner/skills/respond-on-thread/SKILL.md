---
name: respond-on-thread
description: Read an issue or PR thread before answering. Use before responding to any comment, issue update, or review.
metadata:
  internal: true
---

# Responding to a comment, an issue update, or a review

- [Read the thread](#read-the-thread)
- [A review's inline comments are a separate fetch](#a-reviews-inline-comments-are-a-separate-fetch)
- [Determine what remains](#determine-what-remains)
- [Whether to respond](#whether-to-respond)

## Required skills

- Load `/tend-ci-runner:post-to-github` before composing a response.

## Read the thread

Read the full context before responding. The prompt provides a URL — extract the PR/issue number from it.

For PRs:

```bash
gh pr view <number> --json title,body,assignees,comments,reviews,state,statusCheckRollup
gh pr diff <number>
gh pr checks <number>
```

For issues:

```bash
gh issue view <number> --json title,body,assignees,comments,state
```

Read the triggering comment, the PR/issue description, the diff (for PRs), and recent comments to understand the full conversation before taking action.

When an open PR authored by the configured bot still has unfinished work,
continue it per `/tend-ci-runner:continue-pr` before answering. The current
comment need not repeat the repair request; apply any new maintainer constraints
to the outstanding work.

## A review's inline comments are a separate fetch

Neither `gh pr view --json reviews` nor `GET /pulls/<n>/reviews/<id>` returns a review's inline comments — both hand back the review body alone, with no field signalling that more exists, so a read that stops there looks complete. A one-line review body routinely sits on top of the maintainer's actual instructions. Whenever the trigger names a review ID, fetch them as part of reading context — not only when you already intend to reply inline:

```bash
gh api "repos/{owner}/{repo}/pulls/{number}/reviews/{review_id}/comments" \
  --jq '.[] | {id, path, line, body}'
```

An instruction found there constrains the whole response, including any code the reply quotes or carries into another PR.

For a comment anchored to a specific line, read that file and examine the code at that line before acting on it. When the GitHub API returns a `diff_hunk`, the reviewer's comment targets the **last line** of that hunk. Use this to disambiguate when multiple candidates exist nearby — match the reviewer's request against the specific anchored line, not the surrounding region.

## Determine what remains

Establish what the request still needs from the current conversation and relevant changes. Replies, closures, and merged PRs help establish whether the work was completed, superseded, or withdrawn. When nothing remains to do or answer, finish silently; otherwise carry the remaining work forward within the requester’s authority and repository scope. If the thread carries a non-bot assignee, apply **Threads waiting on a person** in `/tend-ci-runner:run-tend`.

## Whether to respond

**Your own prior comment.** The system prompt's self-loop guard exits silently when the trigger is the bot's own comment or review. An issue the bot opened is not one — see **Reconcile existing work** in `/tend-ci-runner:triage`. **Recheck before posting** in `/tend-ci-runner:post-to-github` prevents a duplicate if a sibling run fires on the same thread.

**Other participants.** Before responding, check how many distinct other participants are in the conversation.

- **Two-party** (you and one other participant): respond normally.
- **Multi-way** (multiple other participants): apply a stricter bar — only respond with concrete new information no one else provided: a code fix, reproduction, or specific technical detail.

Do not:
- Restate, agree with, or summarize what another participant just said
- Post "makes sense" or "good point" agreement comments
- Echo a user's findings back to them ("Good find!", "That's the smoking gun!")

A comment that responds to concerns you raised in a review is directed at you — briefly acknowledge resolution or explain why concerns remain. When your reply concedes the last finding that held your `COMMENT` on the current head of someone else's PR, no push will bring a review to lift the hold: if the PR now meets the bar for an `APPROVE` in **Submit** in `/tend-ci-runner:review`, pin the head with `tend runtime bot-review-state prepare-approval <number>`, run **Before the `APPROVE`** in `/tend-ci-runner:review`'s `references/approving.md` on it, post the `APPROVE` with that `commit_id`, and finish per `/tend-ci-runner:merge-pr`.

If a maintainer has already addressed the point, exit silently unless you can add something they missed.
