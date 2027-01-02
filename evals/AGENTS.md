# Promptfoo evals

The suite runs on Claude, as Tend does by default: Opus is the executor and Sonnet
the judge, with their settings in `prepare.py`. Every attempt starts fresh, without
original actor history. Run from the repo root with Node 22.22.2+, 24.15+ or 26+
(promptfoo's supported range) and a local Claude Code login:

```bash
npm --prefix evals ci --ignore-scripts
uv run python evals/prepare.py
npm --prefix evals run eval -- --output ../.tmp/evals/results.json
```

The suite compares the plugin and shared system prompt at each case's
`historical_ref` with those in the working tree, uncommitted edits included,
three attempts per arm, with caching disabled. Both arms use the same model.
Preparation replaces staged inputs; do not run it during an eval.
Append `--filter-pattern "[Gg]allery"` to narrow the suite or
`--filter-providers current` to run only current guidance. Failed assertions
make Promptfoo exit nonzero; inspect individual results to distinguish them
from execution errors.

Promptfoo's table has a column per arm (`claude/historical`, `claude/current`)
and a row per case, and every case runs on both arms. Each test's metadata
names its case and kind; the provider reads that case's staged inputs from its
arm. Promptfoo records every run in its local database under a description
naming the harness and `git describe` of the current arm, and
`npm --prefix evals run view` opens its viewer on them.

Personal settings, plugins and MCP servers are absent from every attempt. A
focused attempt reads the staged files and has no shell. A trajectory attempt
works in its own copy of the workspace, with Bash in Claude Code's sandbox and
no network, and a case with repository instructions loads the checkout's own
skills and `CLAUDE.md`, as Tend's Claude workflows do. A missing `captured.md` is
an execution error. The judge runs separately without the executor's skills or
workspace.

## Case types

- **Focused:** a concise state brief and hash-pinned evidence files let a fresh
  agent make the next decision. The grader evaluates its saved artifact.
- **Trajectory:** a real Git snapshot under `repository/` and frozen event
  observations let the agent investigate the change. The grader receives the
  saved artifact, actual SDK tool events and the independently observed repository
  diff, status and initial/final commit identities.
  It evaluates the investigation and actions as well as the final prose. Read-only
  review cases require a nonblank artifact, an actual recorded command and
  unchanged independently observed repository state. These deterministic checks
  establish evidence presence and state integrity; the model judge assesses
  relevant investigation, supported claims and other tool actions.

Trajectory cases fetch pinned Git commits from this repo unless
`checkout.repository` names another repository URL or local path. Preparation
fetches ancestry for comparisons, so merge-base and normal three-dot PR diffs
work even on longer branches; a single pinned tree needs no ancestry.
They retain repository evidence, not the original runner's installed
dependencies, processes or live GitHub state. When an attempt lacks a tool the
production runner has, such as a browser, the grader can still judge the
decision from the plan the agent saves to `captured.md` and the commands in its
tool events, provided the rubric states that the tool is absent and what counts.
Neither case type simulates GitHub or recreates the original production session.

## Behavior improvements

Validate a behavior change with the evidence needed to decide whether to ship
it, at a cost in proportion to the change. Review a low-uncertainty mechanical
change and run its commands, and test deterministic mechanics with ordinary
tests. Use model evals where they can settle a material question about an agent
decision or protect behavior whose loss would be costly.

Every eval run spends subscription usage, and every kept case runs again, three
attempts per arm, whenever the behavior it covers changes. So start from the
existing cases that exercise the behavior. One that fails on the historical arm
is the control the change needs, and one that nearly fits can be extended. Add a
case only for a failure none of them shows; one issue usually needs one to three
new ones. The most useful pair is a representative failure and a near miss
where the right action changes. Vary decision-relevant context rather than just
names. Prefer focused decisions; use trajectories when investigation or
accumulated actions matter. Grade outcomes and supported reasoning, allowing
valid alternative approaches.

Propose each batch to the maintainer and run it once they agree. Name the
change under test, the cases and what each new one adds, the harness, the run
count and rough cost, and the result that would change the text or the decision
to ship.

Keep exploratory probes in scratch, and consolidate redundant cases as the
suite evolves. Follow **Validation** below for before/after comparisons. Report
which behavior the cases cover, observed results and limits. If model evaluation
is warranted but runs are unavailable, prepare runnable coverage and report the
improvement as unvalidated, with the blocker; authoring a case alone does not
establish improvement.

## Collector and case authoring

Keep this runbook to current execution, authoring and validation guidance.
Case-specific expectations belong in `case.yaml`, provenance in `source.json`,
and results and experiment history in run artifacts.

An agent chooses the historical event, starting brief, evidence and grading
criteria. Preparation deterministically verifies file hashes, stages the
pinned inputs and repository refs, and installs each arm's plugin and shared
system prompt:

```text
past event → fresh brief + pinned files/refs → isolated attempt
           → artifact + current trajectory → grading
```

Keep `cases/<name>/case.yaml`, `source.json` and the frozen evidence in Git.
`case.yaml` supplies `vars.task` and `assert`; ask for the next artifact in
`captured.md`. Keep expected behavior in assertions rather than the task or
evidence-selection hints.

Case-specific environment setup belongs in an optional `setup.cjs`. Preparation
runs it with the staged workspace path as its CLI argument. It also exports
`configure(workspace)`, returning `{env, readPaths}` for each fresh attempt.
The Codex provider applies those environment variables and read-only path
grants, with network access still disabled. The Claude provider doesn't, so
preparation for Claude skips these cases and names them; run them on
[Codex](#codex). The setup file stays outside the actor workspace,
and its hash is recorded in provenance. See
`cases/missing-project-dependencies/setup.cjs` for an executable recovery case;
keep its environment requirements and limits with the case.

`source.json` records `kind: focused | trajectory`, `historical_ref`, `bot`,
`merge`, and a `fixtures` mapping from case-relative paths to SHA-256 hashes.
An optional `executor_model` selects the same model for both arms of that case;
preparation records the selection in test metadata and provenance.
Repository instructions are evidence by default. Set
`repository_instructions: true` when they should govern repository work in the
attempt; the staged plugin still supplies Tend workflow guidance.
For a trajectory, `checkout` pins `base` and `head`, and may pin
`previous_review_head` for an incremental review. The base and optional previous
review head become local Git refs; the pinned head is checked out as detached HEAD.

Keep original run, artifact, transcript, model and timestamps under `origin`
for audit. Preparation does not read or download that origin history. See
`cases/draft-review-trajectory/` for a real draft-review investigation and
`cases/partial-close/` for a focused decision.

A hash proves identity, not representativeness. A brief can omit the original
search, conflicting observations or opaque context, and can make decisive
evidence easier to find. Check chronology, omissions and answer leakage before
trusting a case. A trajectory preserves more investigation opportunity while
still lacking live GitHub and the original runner environment.

## Validation

Before claiming an instruction improvement from a before/after eval, require a
failing historical control on the selected executor. Both arms passing provides
coverage, not evidence of improvement. Calibrate changed rubrics on known good
and bad artifacts or trajectories, and inspect saved drafts and tool events
alongside verdicts.
Small samples establish observed behavior rather than reliability rates.

Compare arms with identical starting evidence, model and execution settings.
Confirm from the execution trace that each arm loaded its own edited guidance.
When grading criteria change, regrade both arms with the same criteria before
comparing results. A grading correction alone is not an instruction improvement.

Deterministic preparation and provider checks run with:

```bash
uv run pytest evals/test_prepare.py
npm --prefix evals test
```

## Codex

Run on Codex for a change to what Codex consumers get, or for a case with a
`setup.cjs`. It needs a local Codex subscription login:

```bash
uv run python evals/prepare.py --harness codex
npm --prefix evals run eval -- --output ../.tmp/evals/codex-results.json
```

Each Codex attempt gets an isolated workspace and HOME/CODEX_HOME with
subscription authentication and a controlled permission profile. Commands can
inspect staged files and minimal runtime paths; network access is disabled.
`codex-provider.cjs` sets the reasoning effort.
