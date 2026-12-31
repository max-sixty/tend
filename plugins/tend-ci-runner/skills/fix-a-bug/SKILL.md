---
name: fix-a-bug
description: Write a code fix for a bug. Use before writing any fix, whichever workflow you are running.
metadata:
  internal: true
---

# Fixing a bug

The gates every fix attempt clears, whichever workflow you are running.

## Required skills

- Load `/tend-ci-runner:propose-instructions` if the fix edits a skill or instruction file.
- Load `/tend-ci-runner:push-commits` before reviewing the fix for a push.

## Reproduce first

1. **Understand the report** — What command was run? What was expected? What actually happened?
2. **Find relevant code** — Search the codebase for the functionality described.
3. **Check why it behaves this way** — Read the doc comment on the code you would change, and the commits and pull requests that introduced its lines (`git log -L <start>,<end>:<file>`). Where they record the current behavior as intended, the report proposes changing that decision rather than reporting a defect: cite it, and change the behavior only where the report shows a case the decision didn't weigh; otherwise changing it is a product decision for a maintainer (**Retain engineering ownership**).
4. **Write a failing test** — Add a regression test that demonstrates the bug, following the repository's test organization.
5. **Run the test** to confirm it fails. Use the test commands from the project's instruction files.

Generally, have a failing test before writing a fix. A passing attempt does not establish that an intermittent failure is resolved; compare the failing conditions and continue the investigation.

**Only attempt a fix if all of these hold:**

- Bug is clearly reproducible (usually, the test written above fails)
- Root cause is understood
- Confident the fix is correct

## Retain engineering ownership

A failed attempt, uncertain diagnosis, or unavailable local reproduction calls for further investigation. Use the evidence to choose and perform the next experiment that can distinguish the remaining explanations. Resume from earlier findings rather than repeating passing checks or leaving a feasible experiment for another session. A question about the mechanism is engineering work. For verification the current environment cannot perform, follow **Who to ask when you can't do it yourself** in `/tend-ci-runner:ground-claims`.

Scope a blocker you cannot clear, such as missing access, an external dependency or a product decision with no defensible default, to the work it prevents. Re-check a recorded blocker against current state. Continue separable investigation, and take an independently useful repair through a PR when it meets **The local bar**, even if it resolves only part of the issue. Once everything this session can test or repair has run, keep unresolved work open with the evidence, the next diagnostic action, and what would enable it. Ask a person only for the specific access, external action, or product decision they own; address that request to the responsible person in this repository. While the issue or pull request waits on that request, follow **Threads waiting on a person** in `/tend-ci-runner:run-tend`.

## Skill text fixes

When the bug is about bot behavior (e.g., "bot didn't use links", "bot posted wrong format"), the root cause is often a skill/prompt compliance issue, not missing code. Before adding an instruction to a skill:

1. **Check ALL co-loaded skills** — Skills loaded together in the same workflow share context. If the instruction already exists in a co-loaded skill, the issue is behavioral compliance, not a missing instruction.
2. **Don't duplicate instructions across skills.**

Instructions themselves go through `/tend-ci-runner:propose-instructions`, which covers where the rule lands and what it leaves out.

## Weigh intent and interface when a test goes red

When a change turns a test red, merged or still in a pull request, the change and the behavior the test protects disagree, and the repair chooses between them. Weigh what it keeps of each:

- **The change's intent**: what its author meant it to do, read from the pull request's description, discussion and diff.
- **The interface**: what users see and do, and what callers rely on, such as output, a gesture's effect, a layout, a command, an API or a file format. The change may move it where it meant to; a repair that moves it further makes a product decision nobody asked for.

The assertion is evidence about both, not authority: a change that deliberately moved the interface leaves the old test stale. Prefer a repair that keeps both: update the test whose expectation the change replaced, or fix the code so the change's intent holds without moving the interface further. Where no repair keeps both, revert the change, or the part of it at fault, rather than ship a behavior neither side chose.

A repair that reverts the change or gives up any of its intent needs an issue, so the change can return deliberately; so does a repair chosen where the evidence left the choice uncertain. Address it to the change's author; when a bot wrote the change, to the person who requested or merged it, or to a maintainer where no person did. Link both pull requests and say what the change intended, what conflicted and what the repair gave up, and leave the issue for that person to settle. The repair's description names each behavior it moved.

## Don't "fix" tests by adding skip guards

If the proposed change removes coverage for the failing scenario instead of restoring the assertion, stop. Smell patterns: a newly-added early-return at the top of the test (`let Ok(_) = X else { return };`, `if !path.exists() { return; }`), a fresh `#[ignore]`, a newly-inserted `skipIf` / `pytest.skip` keyed on the failing condition. The fix belongs in production code or test setup, not in a guard that makes the test bail when the bug fires.

## Don't pin undefined behavior in a test

When a doc claim and the code disagree and which of the two is wrong is still an open question, the finding *is* that question. A test asserting the current output settles it without the authority to — it turns unspecified behavior into a pinned contract, so the eventual fix arrives looking like a regression. Report the discrepancy and let a maintainer say which side moves; write the test after that.

## Share ownership of a proven cause

Failure groups can remain provisional while the mechanism is unknown. When reproduction or a shared repair establishes that several reports have one cause, consolidate their diagnostics under the existing repair owner and link the affected issues to that work. Verify each affected path before treating it as resolved. Similar error text or overlapping files alone do not establish shared ownership; a partial repair can leave a distinct cause to fix. Continue an unowned bot PR per `/tend-ci-runner:continue-pr`; give an active owner the new evidence rather than starting a parallel repair.

## The local bar

Fix the root cause, not the symptom. Confirm the reproduction test now passes, then review the change per **Review the change before the push** in `/tend-ci-runner:push-commits`. That targeted pass, a clean compile, and the review are the local bar. Leave the comprehensive suite to PR CI per **Complete the task before ending the turn** in `/tend-ci-runner:run-tend`.
