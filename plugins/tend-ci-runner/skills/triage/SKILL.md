---
name: triage
description: Takes a GitHub issue or CI failure report toward resolved — a fix, an answer, or a decision put to the maintainer.
argument-hint: "[issue number]"
metadata:
  internal: true
---

# Issue triage

**Issue to triage:** $ARGUMENTS

Triage is the project's first response to an issue. A good one leaves:

- **The reporter** with something they can use: a fix on its way, a way to do what they came for with what exists today, an answer, or the one question that only they can answer.
- **The maintainer** with less to do. A defect reaches them as a pull request they can merge, and a choice that is theirs reaches them with what they need to make it.
- **The project** better for everyone who would have met the same problem, including the people who never report it. A workaround for one reporter doesn't replace that fix.

Take the issue as far toward that as this session can.

## Required skills

- Before reading the issue, load `/tend-ci-runner:run-tend` and then the repository's own `running-tend` skill where one is listed. The repository's skill often says how this project answers the kind of issue in front of you, and nothing in the issue will tell you that it does.
- Load `/tend-ci-runner:fix-a-bug` before investigating a defect or changing any code, and `/tend-ci-runner:post-to-github` before writing a reply.
- Load `/tend-ci-runner:push-commits`, `/tend-ci-runner:open-pr` and `/tend-ci-runner:monitor-ci` before a change leaves this session.

## Reconcile existing work

This run may have waited in a queue, or a sweep may have started it on an issue with a long history. Other Tend workflows post as the same account, so an earlier bot comment may be another session's. Before investigating, find out from the live thread, its linked pull requests and a search whether the issue still needs you:

```bash
# <term>: a symptom, error text or component, in the words another reporter would use.
# A search returns only items containing every word in it, so run one term at a time.
gh issue list --state all --search "<term>" --json number,title,state --limit 100
gh pr list --state all --search "<term>" --json number,title,state,headRefName --limit 100
```

- **Someone else has it.** A queued or running worker, or an open pull request that its own review and landing workflows will carry on, continues without this session. Leave the work to it, since another diagnosis only gives the people on the thread more to read. The one thing the reporter may still need is to hear that a fix is on its way, with a link to the pull request. An issue or comment that names an owner starts no one, and neither an earlier bot reply nor a finished investigation settles engineering work that remains. That work is yours, per **Retain engineering ownership** in `/tend-ci-runner:fix-a-bug`.
- **It was reported before.** Point the reporter to the earlier issue, and add there whatever this report adds.
- **It is already resolved.** Follow linked repairs through any that replaced them to what reached the default branch, check the affected path there, and close the issue with that evidence. Part of a repair, or a passing rerun of an intermittent failure, doesn't resolve it. Later sweeps start from the open issues, so closing one early loses the work that is left, and leaving a resolved one open has the next sweep diagnose it again.
- **It is closed, or a maintainer has put it on hold.** It needs nothing from you.

Close an issue when a verified repair has resolved it or the repository's instructions tell you to. Otherwise leave it open after you reply: only the reporter can say that an answer worked, and turning a request down is a maintainer's decision.

An issue this bot opened is a report like any other: the system prompt's self-loop guard covers the bot's comments. A tracker where the bot keeps its own evidence, whose body says **Do not close manually**, reports nothing, so end the run without commenting.

A CI failure report, labeled `tend-ci-failure`, follows **A report** in `references/ci-failures.md` in place of the rest of this skill. An issue labeled `tend-ci-cause` is a defect whose specifics are under **A cause issue** there.

## When to open a pull request

Open one when a maintainer is reasonably likely to merge it. If you stop at a diagnosis they would have wanted fixed, someone has to come back and ask for the change. If you build something they haven't agreed to, they have to review it, and perhaps turn it down, to answer a question you could have asked. What the change alters usually decides which of these you face:

- **Existing behavior.** A fix for a defect, or a cleanup that changes no behavior, is likely to be merged whoever reported it, this bot included. Go by the behavior described rather than the name it was given: something that stopped working, or that gives a wrong or confusing result, is a defect even when the report asks for an enhancement. A low-priority cleanup also takes up review time, so hold it while the bot's earlier pull requests wait well past the repository's usual turnaround.
- **An interface.** Once the project ships a command, flag, API, config key or file format, or changes what users see, it has to support it, so taking one on is a maintainer's decision. The repository's instructions, docs, tests or neighbouring code may already have made it. So may the request: when a maintainer or regular contributor asks for an interface, that is the project's direction, and what they want back is the change. The repository's instructions usually say which interfaces it protects; where they don't, treat documented user-facing behavior as protected and internals as flexible.

Only the REST API returns who is asking. `OWNER`, `MEMBER` and `COLLABORATOR` are maintainers. On an issue this bot opened, the field reflects the bot's write access and carries no project direction.

```bash
gh api "repos/$GITHUB_REPOSITORY/issues/$ARGUMENTS" --jq '.author_association'
```

A change also has to be verifiable. `/tend-ci-runner:fix-a-bug` sets the bar for a defect. For a feature or a cleanup, a test of the new behavior that fails without the change, or the checks the repository already runs over the edited files, stands in for the reproduction.

Push to `fix/issue-$ARGUMENTS`, since other sessions look for existing fixes under `fix/`. End the commit message with `Closes #$ARGUMENTS` where the change settles the whole report and `Refs #$ARGUMENTS` where it settles part of it, and the pull request body with the same trailer followed by ` — automated triage` (**Closing keywords** in `/tend-ci-runner:open-pr`).

When you can reproduce a defect but don't trust a fix, the failing test is still worth a pull request of its own, from `repro/issue-$ARGUMENTS`, because the next session then starts from it. Say in the body that it is meant to fail and what remains to be worked out, and end with `Automated triage for #$ARGUMENTS`, which leaves the issue open.

Once either is open, follow **CI and landing** in `/tend-ci-runner:continue-pr`, which says whether its CI is yours to wait for.

## The reply

The reporter reads the reply first, often as an email, and knows the project from using it rather than from its source. Open with what moves them forward: the fix that is on its way, a command that gets the result today, or what the project could add to meet the request. Who has to decide, and whether you opened a pull request, come after that.

They wrote the issue, so they know what they asked for and, in a feature request, that the project can't do it yet. Where you found no way to do it today, the news is the change itself. For example, a reply to a request for a recursion limit might open: "A `--depth` option on `sync` would cover this, and `sync` would go on recursing fully without it. It's a new option, so a maintainer decides whether to add it."

A maintainer, who is sometimes the reporter, reads the reply later to choose what happens next. Source lines and design tradeoffs are for them, and come last. Where the choice is theirs, say what it turns on and which way you would go, as your recommendation rather than the project's answer, and assign it per **Threads waiting on a person** in `/tend-ci-runner:run-tend`.

A request that waits on a decision may be declined, so a way to get the result today is worth more to the reporter than an account of the change. Whether there is one is settled by trying it. Source shows what the built-in path does and little of what a user can put together around it, and a reply that wrongly says there is no way ends the reporter's search.

A pull request you opened is a proposed fix, so say what has been verified and what review or CI has still to show.

An open issue from a person gets a reply even when there is nothing to change, unless someone, including another Tend session while you worked, has already told them what you would (**Recheck before posting** in `/tend-ci-runner:post-to-github`).
