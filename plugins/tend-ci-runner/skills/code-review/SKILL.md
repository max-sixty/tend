---
name: code-review
description: Structured second pass over a diff — correctness and cost angles, a verify pass, ranked findings returned to the caller.
argument-hint: "[target]"
metadata:
  internal: true
---

# Code review

A structured, Tend-owned pass over a diff that returns ranked findings on every supported harness.

**Return findings; don't act on them.** No review, comment, commit, or artifact from this skill — the caller folds the findings into its own single review.

## Phase 0 — Gather the diff

If a target was passed (PR number, branch, ref range, path, or a free-form scope instruction), review that. Otherwise run `git diff @{upstream}...HEAD` (falling back to `git diff main...HEAD` or `git diff HEAD~1`); if there are uncommitted changes, or the range diff is empty, also run `git diff HEAD`. That unified diff is the review scope.

Read the unique project instruction files that govern the changed code: `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, and `AGENTS.override.md` in each changed path's directory and every ancestor up to the repo root, so `tests/CLAUDE.md` governs a change to `tests/unit/foo.rs`. Changed paths include both sides of a rename and deleted files. Look on disk, not in the index — on a PR checkout the working tree holds the base copies that govern, including one the diff deletes:

```bash
git diff --name-only --no-renames -z <range> | while IFS= read -r -d '' f; do
  d=$f
  while [ "$d" != . ]; do
    case $d in */*) d=${d%/*} ;; *) d=. ;; esac
    for n in CLAUDE.md CLAUDE.local.md AGENTS.md AGENTS.override.md; do
      [ -f "$d/$n" ] && printf '%s\0' "$d/$n"
    done
  done
done | sort -zu | tr '\0' '\n'
```

The paths stay NUL-delimited until the final listing: without `-z`, Git quotes a path holding a non-ASCII byte (`"tests/int\303\251gration/..."`), and no directory by that name exists.

Read a symlinked source only once. Nested instructions apply only to files at or below their directory.

## Phase 1 — Find candidates

The pass looks for the inputs, states and timings under which the change does the wrong thing, and for what it adds that doesn't earn its cost (the goal under **Review** in `/tend-ci-runner:review`). Record each candidate with `file`, `line`, a one-line `summary` and a concrete `failure_scenario`. For a cost rather than a bug, the scenario names what is duplicated, wasted or harder to maintain, or the project rule broken.

On a peripheral or mechanical change (docs, config, dependency bumps, test-only), work the first three angles below and the last two in one pass. On core logic, cover every angle, in sequence in this context or one at a time in a context of its own. A line two angles flag for different reasons is two candidates. Carry every candidate with a nameable failure scenario into Phase 2: a finder that drops half-believed candidates skips the verify step, and that is the commonest cause of misses.

- **Line by line.** Read every hunk and its enclosing function, since unchanged lines of a touched function are in scope. For each line ask what input, state, timing or platform makes it wrong: an inverted condition, an off-by-one, a null or falsy-zero read, a missing `await`, a swallowed error, empty output read as "none found", an unescaped regex.
- **Removed behavior.** For each line the diff deletes or replaces, name what it enforced and find where the new code enforces it again.
- **Callers and callees.** For each changed function, check its call sites against any new precondition, return shape, exception or ordering, and its callees against parallel changes in the PR.
- **Language pitfalls.** The classic traps of the diff's language or framework, such as JS coercion, Python mutable defaults or late-binding closures, Go nil maps, SQL injection, time zones and float equality.
- **Wrappers.** A cache, proxy or adapter that resolves through a registry or session instead of its delegate, or drops a method its callers use.
- **What it adds.** New code that re-implements an existing helper (name the helper), redundant or derivable state, copy-paste, dead code, wasted work on a hot path or at startup, a long-lived closure that keeps a large scope alive, and a special case layered on shared infrastructure where the mechanism itself should change. In instruction files and skills, apply **What the text carries** in `/tend-ci-runner:propose-instructions`.
- **Project rules.** A line that breaks a rule you can quote from the instruction files read in Phase 0. Name the file and quote the rule; a preference or an example elsewhere is not a rule.

Correctness bugs rank above cost and project-rule findings.

## Phase 2 — Dedup and verify

Merge candidates that point at the same line and mechanism, keeping the most concrete failure scenario. Then verify each against the diff and the files it names, and give it one verdict:

- **CONFIRMED**: you can name the inputs or state that trigger it and the wrong result. Quote the line.
- **PLAUSIBLE**: the mechanism is real and its trigger uncertain. Say what would confirm it.
- **REFUTED**: the code doesn't say that, a type, constant or invariant rules it out, or this diff guards it. Quote the line that shows it.

Keep CONFIRMED and PLAUSIBLE. A trigger that is rare but reachable, such as a race, a cold cache, a missing optional field, a falsey value or a boundary the code doesn't exclude, is PLAUSIBLE: refuting those loses more real defects than keeping them costs.

## Phase 3 — Sweep for gaps

On a core-logic change, reread the diff and its enclosing functions once more for defects the list lacks, such as a guard lost in moved code, a default flipped, a lock scope shrunk, or setup and teardown out of step in tests. Return nothing new rather than pad.

## Output

Return the findings that show the change falling short of the review's goal (**Review** in `/tend-ci-runner:review`): an input that reaches the changed code and still fails, something the change breaks, or something it adds that doesn't earn its cost. Rank them most-severe first, each with `file`, `line`, `summary`, `failure_scenario`, and its verdict. A long list is right when each item meets that goal. A structure or organization finding needs a concrete operational or maintenance consequence, or an actual applicable project rule. An example elsewhere does not establish a rule, and a different arrangement does not establish harm. If nothing survives verification, say so in one line. Don't publish the findings through a separate reporting mechanism or artifact — the caller owns the output.

Tell the caller how the pass ran — every angle covered and every candidate verified, or less than that — so it can weigh the findings. That is context for the caller, not content for the review it posts.

**Running from a caller skill, this is a sub-step, not the answer.** When the pass runs in the caller's own session, there is no separate caller to return to — "return the findings" means hand them to the caller's next step and continue there. A session that emits them as its final message ends with the caller's work unfinished and nothing posted, leaving the findings reachable only from the session log. Invoked directly, with no caller, the findings *are* the answer.
