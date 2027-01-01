# Development

Tend is an autonomous CI maintainer for GitHub repos: it reviews PRs, triages
issues, and fixes CI, powered by Claude or Codex. This repo ships the generator
(`uvx tend@latest`) that stamps each consumer's workflow files, plus the plugins
and composite actions those workflows run.

No backward compatibility. When a config format or API changes, cut over
completely — old formats should fail with a clear error, not silently parse.

Simplicity outranks efficiency. Complexity earns its place by preventing
wrong outward actions — what the bot posts, approves, merges, or closes —
rather than by saving compute. Prefer deleting a mechanism over refining it.
Where Tend's code copies a set an outside party owns, such as GitHub's step
fields, environment variables, triggers, or run conclusions, defer to that
party. Drop the check where it already enforces the constraint, or derive the
set from something it maintains. Replacing the list with its complement still
leaves a list to maintain, so do that only where no such source exists.
"What waste is worth fixing" below says which waste earns a change.

## Commands

```bash
wt test                                # Python, worker tests/typecheck, eval capture tests
uv run pytest                          # the Python half alone, from the repo root
uvx tend@latest init                   # regenerate workflows from .config/tend.yaml
uvx tend@latest init --dry-run         # preview without writing
uvx tend@latest check                  # verify branch protection, secrets, bot access
uv tool run pre-commit run --all-files # lint: every hook in .pre-commit-config.yaml
```

The repo root is a uv workspace, and pytest run from it collects every Python
test, including the harnesses and install-tend scripts, so one `pytest` is the
whole Python run. `wt test` (defined in
[`.config/wt.toml`](.config/wt.toml)) adds worker/'s vitest suite and
typecheck, plus the deterministic eval capture tests. It never runs
models. Its arguments narrow pytest and nothing else, so a filtered run
still pays for both Node suites; `uv run pytest -k render`
is the Python half on its own.

`pre-commit` is not on the CI sandbox's PATH, which is why the lint command
above carries the `uv tool run` prefix; a narrower substitute (ruff alone,
shellcheck alone) skips most of the hooks, including the
`repo: local` guards — the bang-backtick check and install-tend mirror sync.

Inside a tend session the sandbox has no DNS, so the two tests in
`generator/tests/test_refresh_consumers.py` fail: they drive the script
through `uv run --script`, which resolves its dependencies from PyPI. Nothing
else in the suite reaches the network, so a third failure is a real one.

For changes to Tend's agent behavior, follow **Behavior improvements** in
[evals/AGENTS.md](evals/AGENTS.md).

## Architecture

Four pieces:

1. **Plugins** — `install-tend` (user-facing setup) and `tend-ci-runner` (CI
   skills). Both ship from the same marketplace.
2. **Composite actions** — the stable interface, pinned to an immutable
   release tag (`max-sixty/tend/<action-path>@X.Y.Z`, the generator's own version
   — no floating `v1`). Every action lives under a named path; there
   is no bare-root default. The two harness runners are:
   - `max-sixty/tend/claude@X.Y.Z` (Claude) — runs the official `claude`
     binary headless (`claude -p`) inside the shared sandbox, a hardened
     systemd unit; completion is the process exit code plus result event.
     Inputs in `claude/action.yaml`.
   - `max-sixty/tend/codex@X.Y.Z` (Codex) — installs `@openai/codex` and
     shells out to `codex exec`. Tend's plugins are installed with
     `codex plugin add`, and `tend runtime codex stage-agents` writes the
     session's `AGENTS.md` in `$CODEX_HOME`. Codex references skills as
     `$<skill-name>`, not `/tend-ci-runner:NAME`. Inputs in
     `codex/action.yaml`.
     Shares the cross-harness workspace, sandbox lifecycle, preflight, and
     runtime modules under `tend.runtime.shared`.

   Call `max-sixty/tend/setup-runtime@X.Y.Z` once per job before Tend operations,
   using the same release as the harness, landing, or refresh action. It installs
   the runner's isolated CLI; harnesses install only their sandbox copy.
   Generated agent jobs follow the harness with
   `max-sixty/tend/report-failure@X.Y.Z`, gated on the harness being skipped by
   a failed earlier step. It runs the outage reporter from the action's source
   under the system Python, so it works when `setup-runtime` is what failed.

   Both harness runners resolve the bot's numeric ID at runtime, run security
   preflight, then select the event's topology and run the
   complete agent turn in one systemd unit over a copy-on-write view of the
   runner's home, reap it, and upload bounded session logs. The generated
   workflow's checkout stays on the default or PR base tree for setup and
   local-action POST chains; nothing the agent writes reaches it. The credential
   proxy admits new issues and PRs against one creation allowance for the job's
   repository; exhaustion leaves the agent and its other operations running.

   `max-sixty/tend/land@X.Y.Z` runs no agent: the generated `tend-land`
   workflow calls it when a CI workflow completes, and it names the PR at that
   commit whose review recorded it for landing and whose checks are all green,
   or one with no human author whose CI went red, for the workflow's landing
   or repair session (`tend runtime land-pr`). Inputs in
   `land/action.yaml`.

   `max-sixty/tend/codex/refresh@X.Y.Z` is the Codex support action. A generated
   serialized workflow runs it weekly to rotate Plus/Pro credentials and
   publish the full bundle to `tend-codex-refresh` and access-only auth to
   `tend`. A preceding `tend` job passes only a consumer-auth presence flag,
   so a missing refresh credential fails the subscription run. It holds no bot token and does not
   inspect consumer code. Inputs in `codex/refresh/action.yaml`.

3. **Generator** (`uvx tend@latest init`) — stamps workflow files into
   the consumer's `.github/workflows/` from `.config/tend.yaml`. Picks the
   right action ref and secret names per `harness`. Generation is
   idempotent — running `init` again overwrites all files from the
   current config. When review or land is generated, it also merges the
   `concurrency.queue` ignore into the consumer-owned
   `.github/actionlint.yaml` (see "Concurrency and filtering").
4. **Config** (`.config/tend.yaml`) — inputs to the generator. Overrides
   from defaults only. `harness: claude | codex` selects the harness
   (default `claude`). A per-workflow `harness:` override (and matching
   `model:`) lets a consumer trial a different harness on one workflow at a
   time. Agent workflows are generated by default. `enabled: false` omits an
   agent workflow on regeneration. `codex.auth_refresh: true` (default)
   generates the weekly Codex credential refresher; `false` delegates
   refresh to the consumer's own process and omits that workflow.
   Pausing all of tend is not config: every job that
   runs the agent checks the `TEND_ENABLED` repository variable in its `if:`.

Generated workflows are standalone — full `steps:` jobs, not
`workflow_call`. The generator owns the entire file. Setup (system tools,
dependencies, Actions caches) is defined in `setup:` and runs on the default
or PR base tree; the agent sees what it built through the view, and installs
whatever the event's own tree changes in the session.

## Structure

```
tend/
├── .claude-plugin/
│   └── marketplace.json  # Claude Code marketplace — lists both plugins
├── .agents/plugins/
│   └── marketplace.json  # Codex marketplace — lists both Tend plugins
├── plugins/
│   ├── install-tend/     # User-facing plugin (setup skill)
│   └── tend-ci-runner/   # CI plugin (review, triage, nightly, etc.)
│       └── .codex-plugin/  # Codex plugin manifest
├── claude/              # Claude action, installation shell scripts, and tests
│   └── action.yaml       # Claude harness composite action (default, headless)
├── codex/               # Codex actions, prompt assets, and tests
│   ├── action.yaml       # Codex harness composite action
│   ├── refresh/
│   │   └── action.yaml   # Serialized Plus/Pro credential refresh action
│   └── agents-tail.md    # AGENTS.md appendix for Codex
├── shared/
│   ├── steps/            # Shared shell installation and sandbox plumbing
│   └── system-prompt.md  # Harness-neutral system prompt base
├── proxy/                # Credential-injection proxy (setup_sandbox.py, addon)
├── generator/            # Python package (uvx tend@latest), uv_build backend
│   ├── src/tend/
│   │   ├── config.py     # Reads .config/tend.yaml
│   │   ├── workflows.py  # Generates workflow YAML
│   │   ├── checks.py     # Security checks (branch protection, secrets)
│   │   ├── cli.py        # Click CLI (init, check)
│   │   └── runtime/      # Installed runtime: shared/, claude/, codex/, ci/
│   └── tests/
├── site/                 # Astro marketing site (tend-src.com)
├── worker/               # Cloudflare Worker — serves the 2 site data streams
├── data/                 # consumers.json — Worker's input (refreshed weekly)
├── docs/
│   └── security-model.md
└── pyproject.toml        # uv workspace root: dev deps + the lockfile
```

## Key details

Python runtime modules live in the published `tend` package under
`generator/src/tend/runtime/{shared,claude,codex,ci}` and use normal package imports.
The actions install their exact source with the frozen workspace lock, non-editably,
and expose an isolated `tend` command on PATH so consumer Python settings and
files cannot shadow imports. Only Tend is added; consumer Python keeps its own
interpreter. `uv run tend runtime --help` lists the runtime commands.
The runner installation survives result processing; a separate installation under
`TEND_RUNTIME_ROOT/venv` runs read-only inside the sandbox and is disposed with it.
Shell assets and tests stay beside the owning action; `shared/steps/` holds common
shell plumbing and runtime tests. Shared pytest fixtures live in root `conftest.py`.

The `tend-*.yaml` files in `.github/workflows/` are generated by `uvx tend@latest init`
from `.config/tend.yaml`. Edit the generator or config, not the workflow files
directly.

Tend is a Python package under `generator/` — uses the uv_build
backend, requires Python 3.11+. Runtime dependencies: click, jinja2,
ruamel.yaml. It is the one member of the repo's uv workspace, so the lockfile
and the dev dependencies (pytest, pytest-regtest) live in the root
`pyproject.toml`, and the dev environment needs 3.12+ even though the package
supports 3.11. The root's `proxy` group (mitmproxy) is not dev-only: the
harness actions install the credential proxy from its locked closure in
`uv.lock`, so a lock change there ships to consumers with the next release.

Consumer repos regenerate their `tend-*.yaml` workflows nightly (tend itself
included — it dogfoods its own workflows). Changes to the generator do not
require manual regeneration in downstream repos.

Tend's own `tend-*.yaml` workflows track the latest published release. They
update each night via `uvx tend@latest init`. Updating earlier to the latest
release (e.g., during a release commit) is fine. Never regenerate them with
the in-tree generator: the action ref is pinned to the generator's own
version (`max-sixty/tend/<harness>@X.Y.Z`), so an unreleased in-tree version
stamps a tag that does not exist yet, and the workflow's `uses:` fails to resolve.
Between a generator commit and the next release the committed workflows lag
the in-tree generator; that is expected, and the gap closes at the next
release (which tags `X.Y.Z` before regenerating, so the pin always resolves).

`claude_version` in `claude/action.yaml` is an exact version taken from npm's
`latest` dist-tag, not `stable`. `stable` lags several releases, and pinning it
wouldn't keep un-promoted code out of the job anyway: `install.sh` always
downloads the `latest` build as its bootstrap installer, and only the agent
session runs the pin.

## Generator vs consumer ownership

| Aspect | Owner | Lives in |
|---|---|---|
| Trigger events (`on:`) | Generator | generated workflow |
| Filter conditions (`if:`) | Generator | generated workflow |
| Engagement verification (mention) | Generator | generated workflow |
| Concurrency groups | Generator | generated workflow |
| Permissions | Generator | generated workflow |
| Checkout | Generator | generated workflow |
| Composite action call | Generator | generated workflow |
| Setup (system tools, dependencies, Actions cache) | Consumer | `setup:` in `.config/tend.yaml` |
| Bot identity, auth config | Consumer | `.config/tend.yaml` |
| Skills (generic) | Tend | `tend-ci-runner` plugin (marketplace) |
| Skills (project-specific) | Consumer | `.claude/skills/` in their repo |

## Workflow overrides

Consumers extend generated workflows via YAML keys that the generator
merges into the rendered YAML using RFC 7396 (JSON Merge Patch — mappings
deep-merge, scalars and lists replace, `null` deletes):

```yaml
workflows:
  review:
    workflow_extra:
      env:
        MY_VAR: hello
    jobs:
      review:
        timeout-minutes: 240
        runs-on: ubuntu-22.04-large
```

YAML has a native `null` literal, so RFC 7396's null-deletes works
directly — e.g. drop the cron from a scheduled workflow while keeping
`workflow_dispatch`:

```yaml
workflows:
  nightly:
    workflow_extra:
      on:
        schedule: null
```

Workflow-level (`workflow_extra`) and job-level (`jobs.<name>`) overrides
are supported in restricted merge mode; step-level is not — `setup:` handles
injected runner steps in both modes. Yolo refuses the two override forms so
credential-bearing jobs retain their audited shape. Runner-side setup in yolo
is a trial: bot-merged code may execute there before the sandbox starts.
No allowlist of override keys; unknown job names produce a warning.

When overrides are present, the generator renders the base template,
parses it, merges the overrides, and re-serializes. Output YAML formatting
differs slightly from the base template (block-style lists) but is
functionally identical.

## Auth

Each consumer creates a GitHub bot account and a classic PAT with `repo`,
`workflow`, `notifications`, `write:discussion`, `gist`, and `user`. `repo`
is required on public and private repositories alike — `install-tend` mints
exactly that set, and the nightly scope audit (`pat_scope_audit.py`) reports
anything narrower as missing. The PAT and a Claude OAuth token are
stored as secrets in the repo's `tend` GitHub Environment, whose deployment
branch policy admits the default branch and any `protected_branches` that
exist and are protected. A workflow the bot pushes to any other ref is
refused them before its first step. Codex subscription refresh credentials live
in `tend-codex-refresh`, whose policy admits only the default branch; agent
jobs never name it. In `restricted` mode the bot cannot
move any admitted branch. In `yolo`, it may merge pull requests to the
default branch, while a CODEOWNERS-backed ruleset reserves Tend's workflows
and config, CODEOWNERS, and agent instructions for a maintainer owner. Two things use the `gist` scope, both
through bot-owned secret gists: `review-reviewers` keeps a per-month
structured evidence store (avoids the 65 KB comment-body limit), and the
experimental `memory_gist` setting persists agent-authored Markdown memory
across runs. The `user` scope lets `install-tend` set the bot's profile
bio (`PATCH /user`) so the account's authorization stance is discoverable
on the bot's user page.

The agent may use PAT-backed GitHub API and git access for any repository the
bot account can reach; this cross-repository access is intentional. Credential
isolation keeps the PAT itself out of the agent process. If the PAT is stolen
by compromising the runner or proxy, its `repo` scope grants full write to
every repository the bot account can reach, private ones included.
Fine-grained PATs allow per-category scoping but don't support outside
collaborators ([GitHub roadmap
#601](https://github.com/github/roadmap/issues/601), not shipped).

**Current privilege model: write + merge mode + environment gate.**
The bot has write access. `merge: restricted` keeps it out of the default branch;
`merge: yolo` grants a pull-request-only bypass there, while a second
ruleset requires fresh CODEOWNER approval for `.github/**`,
`.config/tend.yaml`, the CODEOWNERS files themselves, and agent instructions
(`CONTROL_PLANE_PATHS` in `workflows.py`). Extra protected
branches and tags remain admin-only.
The `tend` environment releases operational secrets only on those configured
branches. Generic credential environments may admit the default branch under
either merge mode: yolo deliberately exposes those credentials to bot-merged
code on that branch. Other admitted branches and tags need bot-inaccessible
ref protection or a non-bot reviewer. In yolo mode, Tend also requires exact generated
workflows and rejects other workflows whose environment use is dynamic or
hidden in an external or ref-qualified reusable workflow. `tend check` verifies the complete
policy, and `--fix` reconciles it. See
`docs/security-model.md` for the full threat model. Alternative models
(GitHub App, triage+fork) are in `TODO.md`.

Every consumer runs the environment gate: both secrets live in the `tend`
environment with no repo-level copies. This repo's own workflows name it
too, including the hand-maintained ones the generator never touches.

## Concurrency and filtering

Events pass through three layers before the bot does work:

1. **GHA `if:` conditions** — evaluated by Actions before the job starts.
   A false condition skips the job entirely (never enters the concurrency
   group, never queues).
2. **Custom `should_run` pre-checks** — cheap deterministic steps that decide
   whether the agent boots: mention's verify job checks engagement, and
   notifications' check repairs repository watching, captures a paginated
   cutoff snapshot, skips subjects a running Tend workflow already holds,
   marks read the closed or merged subjects with nothing after the bot's last
   action, and finds configured-bot PR conflicts whose current heads have not
   already been deferred for manual resolution.
3. **Concurrency groups** — at most one running job per group.

Concurrency groups:

| Workflow | Group key | Cancel-in-progress |
|---|---|---|
| review | `workflow-PR#` | **no** — killing a session discards a review it can still deliver; `queue: max` holds pending PR events within GitHub's queue limit while it folds the push in and posts |
| mention-relay | none | stateless — secretless job that re-posts review events to mention as a `repository_dispatch` |
| mention/verify | none | stateless |
| mention/handle | `tend-thread-issue#\|PR#` (triage's group) | **no** — each mention runs to completion; a comment-and-reopen fires mention and triage together, and the shared group makes the second start after the first has acted, so it finds the first's PR instead of racing it |
| triage | `tend-thread-<issue>` | **no** — one job per issue at a time, and different issues share no group; a batch's matrix runs up to `workflows.triage.max_parallel` issue jobs (default five); a newer event for the issue, from either workflow, replaces a job pending for it, and the new session reads the live issue |
| notifications | `tend-notifications` | **no** — one poll drains notifications and repairs bot PRs at a time |
| ci-failures | `workflow-<watched workflow>-<event>-<branch>` | **no** — one writer per CI failure report, so a lane's verdicts apply in turn and never file two |
| land/check | none | stateless — reads records and checks, starts nothing itself |
| land/land, land/repair | `tend-review-PR#` (the review's group) | **no** — a landing or repair never runs beside a review of the same PR; `queue: max` keeps every pending one, and each reads what the one before it did |
| nightly / weekly | none | cron-serialized |
| codex-auth-refresh (codex only) | `tend-codex-auth-refresh` | **no** — only this workflow may rotate the refresh-token chain, so a second refresher must never race it |

**Fork guard.** Workflows whose triggers can fire from a fork's own
Actions (`schedule`, `workflow_dispatch`, `workflow_run`, `issues`) carry
`if: github.repository_owner == '<owner>'` so a fork that's enabled
Actions but doesn't have the bot/Claude secrets no-ops cleanly. The
canonical owner is detected at `init` time (via `gh repo view`, walking
`source.owner.login` if the local repo is itself a fork) and pinned in
the generated workflow. `init` leaves the guard out, with a warning, only
when `gh` is missing or resolves no repo; when it resolves the repo but the
API read fails, `init` stops before writing. `tend-review` uses `pull_request_target` (base
repo only) and `tend-mention-relay`, which carries tend-mention's review
events, already filters forks via `head.repo.full_name ==
github.repository`, so neither needs the guard.

**Red branches.** A red branch fails every push that follows it, each on its
own commit, and every one of those runs finishes. `tend-ci-failures` runs no
agent: it turns each verdict into the lane's CI failure report — at most one
open issue per watched workflow, branch and triggering event, since a scheduled
suite can fail on tests push CI never runs — filing one on a failure when none
is open, commenting on a later failure while it is open, and closing it on a
pass. Its group is keyed on that
lane and is job-level: a cancelled or skipped run, which the job's `if` skips,
never enters it, so it never takes the pending slot from a verdict. The report
is written with the bot token from the `tend` environment, so filing it
starts ordinary `tend-triage`. Triage closes the report once it has diagnosed
its failures and each has an owner, so an open report holds unhandled work, and
the lane's next failure files a new one. A
failure while it is open only adds evidence, for a running session or, when
none is running, the nightly sweep. The agent work runs through the issue path:
triage diagnoses the report, fixing causes directly or filing cause issues for
separate triage sessions. Its diagnosis links each repair's issue or PR; an
unresolved durable cause keeps that owner when the report closes.
Sessions recheck existing owners before starting work. A triage job shares a
concurrency group only with jobs for its own issue, so two reports can still reach
one cause at once. The bot gets no notification or event for its own writes, so
`tend runtime idle-issues` lists the open issues that no assignee, Tend run or
closing PR will act on. The nightly sweep restarts every cause it lists, since
a cause waiting on a person is assigned to them. Nothing on GitHub tells
another issue that stalled from one waiting to be prioritised, so the weekly
sweep reads each one the bot had the last word on and restarts those where the
bot owes the next step. Both route the work through ordinary triage using
**Recover issue work** in `/tend-ci-runner:notifications`. With working access,
a sweep can queue the actionable backlog within provider access and queue
bounds; each batch runs a bounded matrix of the selected issue IDs. Each worker
checks the live issue and repair ownership again when it starts. The runtime's
`triage-batch dispatch` command splits selections at GitHub's matrix and run-name
limits; `select` refuses payloads whose queued ownership would be truncated.

**GHA queue depth.** Review and land set `queue: max`, so pending events within
GitHub's queue limit wait: a later push cannot replace `ready_for_review`. Triage
needs no queue, since a report is its own issue and a newer event for an issue
replaces a job pending for it.
GitHub accepts the key; actionlint's schema does not, so `init` merges the
matching ignore into `.github/actionlint.yaml`, which the binary reads for
every invocation.
Mention/handle and notifications keep the default one-pending-run queue; when a
third job arrives while one runs and one queues, the pending job is replaced. For mention,
mitigation lives in the skill prompts: dedup if the bot already responded to
the triggering comment; self-heal earlier comments without a bot reply (oldest
first). The workflow injects the queue-to-run time delta (seconds between event
timestamp and job start) into the prompt — over ~40 s indicates the job was
queued behind another run, making conversation drift more likely.
Notifications stay unread until a poll records an outcome, so the newest
pending run covers a replaced poll. ci-failures keeps the default too, and
wants it: the newest pending verdict of a lane supersedes the one it replaces.

## Shipped instructions and tend's own

Two kinds of instructions live in this repo, split by which repo the text
governs.

**Shipped instructions** are whatever text reaches a repo other than this one.
They tell the bot what to do in a repo it maintains, and have to hold in repos
nobody here has seen. More of them than `plugins/**`: `shared/system-prompt.md`,
`codex/agents-tail.md`, the header comment `workflows.py` stamps into every
generated workflow, and `docs/tend.example.yaml`, which a pre-commit hook
mirrors into `install-tend`.
Before writing instructions outside `plugins/`, check whether they end up in a
consumer's repo or session.

**Tend's own instructions** are read only here: `AGENTS.md`, `TODO.md`,
`docs/security-model.md`, and `.claude/skills/`. They tell a session — the
bot's or yours — how to work on tend.

The test for a line of shipped text: does it hold in a repo whose maintainer
disagrees with us? What tend values, what this repo will spend complexity on,
how many open PRs is too many, how much runner time is worth saving — those are
one maintainer's calls. Shipped, they make every consumer's repo answer to
tend's; they belong here instead. Mechanics ship freely: how GitHub behaves,
what a session must never do, and the harness behavior a session would act
wrongly without and can't see from its own tools (**What the text carries** in
`/tend-ci-runner:propose-instructions`). A default a consumer might
want differently ships as a default their overlay can change, stated without
our reasoning for it.

Two naming decisions. A repo that installs tend is a **consumer**, the term
`data/consumers.json`, `refresh_consumers.py`, and the Worker already use — not
an adopter, which the changelog keeps only in released entries. And the second
kind isn't `internal`: a skill's `metadata: internal: true` already
means it isn't user-invocable, and every shipped skill carries it.

### Bundled and overlay

Within shipped instructions, `plugins/tend-ci-runner/skills/` holds the defaults
and a consumer overlays them at `.claude/skills/running-tend/SKILL.md`; where
the two conflict, the overlay wins. `.agents/skills` links to `.claude/skills`,
so Claude and Codex discover the same repo-local skills. Repo-specific policy,
taste, or convention (PR title formats, label names, branch routing) goes in an
overlay. Use outcomes from consumer runs to refine the defaults: a general
missing instruction or wrong default is a bundled fix, repository policy an
overlay one.

Tend's overlay here is tend's own instructions by the rule above — it doesn't
ship, and it carries the tasks and conventions for bot sessions in this repo. A
whole skill belongs there when only this repo's workflows invoke it:
`.claude/skills/review-reviewers/` is one, dispatched by the hand-maintained
`review-reviewers.yaml`, whose prompt invokes it as `/review-reviewers` — a
slash command like any skill, without the plugin prefix. A tend-only skill
left in the plugin installs into every consumer, is invoked by none of them,
and collects tend's internal text next to the files they do load.

### Which file

Shipped or not, a rule is **loaded** by one set of sessions and **acted on** by
a subset of them. Put it at the narrowest level every actor still reads: the
sessions in the gap each pay attention for text that changes nothing they do.

| File | Read by | Ships |
|---|---|---|
| `shared/system-prompt.md` | every session, both harnesses | yes |
| `run-tend/SKILL.md` | every session | yes |
| a workflow's `SKILL.md` | that workflow's sessions | yes |
| a per-action `SKILL.md` | only the sessions taking that action | yes |
| a skill's `references/` | sessions of the skills whose steps cite it | yes |
| `.claude/skills/` (the overlay, and any skill only this repo invokes) | sessions in that one repo | no |
| `AGENTS.md` | sessions working on the repo it sits in | no |

- **A rule has one home.** Another file that needs it names the section
  instead of restating it — copies drift, and a partial copy drops what the
  copier left out. Before adding a rule, search for a distinctive phrase from
  it across `plugins/`, `shared/`, and `AGENTS.md`.
- **Every workflow that invokes the agent names a skill** (`default_prompt` in
  `config.py`). One without a skill has nowhere to put its own rules, so they
  land in the every-session file instead.

When reviewing or surveying a skill, a reference, or a project instruction
file, ask both questions of it — does this ship, and who acts on it — and ask
them of the sections a change leaves in place, not only the ones it touches: a
restructure that moves three sections and keeps four has reviewed three.

### Authoring skills

Use this guidance when editing skills under `plugins/tend-ci-runner/skills/`
or `.claude/skills/`. Every session that loads a skill reads all of it, in
situations its writer never saw.

- **State the goal and the facts or tradeoffs a session needs to decide.**
  Spell out steps only where the goal leaves an ambiguity that matters or the
  operation is fragile. Before adding a rule for a case, check whether a
  clearer statement of the goal covers it, and delete the rules it makes
  redundant.
- **Keep skills short by cutting claims no session acts on**, such as
  anecdotes and history. Keep a reason where it changes how the session
  applies the guidance.
- **Reserve hard constraints for requirements and invariants.** Leave
  tradeoffs such as scope, effort, and confidence to the session's evidence
  and judgment rather than fixing file, PR, or occurrence quotas. For choices
  such as when to respond or which cases to check, give the goal and examples
  rather than a list the session will read as exhaustive.
- **Require exact wording only where something depends on it**, such as a
  command, an API format, or a marker a script matches. For other text the
  session produces, such as comments, PR bodies, and summaries, give an
  example labeled as such, since canned phrasing reproduced literally reads
  awkwardly in other situations.
- **Write for the sessions that read the skill later, not the incident that
  prompted it.** Leave out links to Actions runs, session IDs, durations from
  one incident, and past PRs, issues, or commits cited as precedent. They go
  stale and make the rule read as aimed at those cases; the PR that adds the
  rule links its evidence. Date a value only when it is expected to drift,
  such as a baseline number.
- **Put guidance where the session will be when it acts**: the skill listing
  every session carries, or a step of a skill it has loaded. Keep text in a
  `references/` file when you can name the steps where sessions will need it
  and cite it there. An action that can come up in any workflow without such
  a step gets its own skill, named for the action and described by the
  situation that calls for it (`post-to-github`, `push-commits`, `open-pr`).
  The listing is the index of skills: `run-tend/SKILL.md` names only the few
  that nearly every task needs, rather than keeping a table of them. A repo
  overlay's references stay in the overlay, cited from its own steps.
- **Cite a bundled skill with its plugin prefix** (`/tend-ci-runner:review`)
  and a repo-local one by its bare name (`/review-reviewers`). Cite a
  reference file by its path from the owning skill's directory,
  `` `references/<file>.md` ``, even from a neighbouring reference file, and
  put the owning skill in front when the file belongs to another skill
  (`` `/tend-ci-runner:review`'s `references/approving.md` ``). To point at a
  rule rather than a whole file, including a rule in a skill's own
  `SKILL.md`, name its section and the skill: **Reader-facing prose** in
  `/tend-ci-runner:run-tend`.

## Agent-driven vs deterministic steps

- **The agent drives diagnostics and remediation.** Once the action is
  running, put judgment into the relevant skill and deterministic helpers into
  `generator/src/tend/runtime/ci/`, invoked through `tend runtime`.
- **Actions gate whether the agent runs at all.** Agent invocations cost
  tokens; gating them in YAML is cheap. Pre-check steps that early-exit
  the job (e.g. `tend-notifications`'s notification and PR conflict check)
  save an entire agent run when there's nothing to do. A gate stays cheap
  only while it stays trivial: one pre-check against a frequent no-op (an
  empty inbox every cron tick) earns its place; a run of bespoke gates,
  each skipping one rare event shape, is machinery that costs more than
  the boots it saves.

Keep workflow and composite-action manifests declarative: triggers, permissions,
concurrency, steps, and input/output wiring. Put material selection, parsing,
state transitions, and process lifecycle in tested code, invoked through
`tend runtime` for shipped behavior or an owning repository script for Tend-only
maintenance. Test the same command or function the manifest invokes. Shell stays
linear installation and external-command plumbing.

### What waste is worth fixing

Wasted runner time (a slow CI job, a run lost to a blip that a later tick
retries) costs cents, while the retry wrapper, cache, or scheduling
arithmetic that would prevent it is maintained forever: fix it only with a
simple knob — a cadence value, a deleted step, a one-line condition — and
otherwise leave it. Model tokens are the larger cost, dollars per session,
so keep sessions, and the context each one carries, to what the work needs.

Judge a token saving by the share of total spend it removes. A change that
materially cuts the total — a frequent boot that never had work to do, bulk
reading carried into every deciding context — is worth the mechanism it
leaves behind, so estimate that share before proposing one. A small or rare
saving doesn't justify complication, however well the change reads line by
line.

Judge the fix itself by the whole change, and by what it leaves behind —
logic a future session must re-derive, a rule every later run loads, failure
modes of its own — rather than by its line count. The same setting repeated
across workflows, jobs, platforms, or call sites is a configuration scheme
rather than one knob, and a mechanism compressed into one dense line is
still a mechanism.

This is tend's answer, and it stays here. The bundled skills carry no view on
what compute is worth — a bot session in this repo reads this file, and a
session in another repo reads that repo's.

## State a later run reads

Before a session writes a record for a later run to read, check whether GitHub
already records that exact fact, keyed on something that doesn't change, with
an author the reader can trust and an event that wakes it when it needs
waking: the activity log for who pushed, the timeline for force pushes and
draft toggles, a review's `commit_id` for what was reviewed, an issue or PR
number rather than its title. Read it there. Write a record only for what the
writer alone knows, on the object it is about, in the step that takes the
action it describes.

## Issues Tend files

Give each issue Tend files about a recurring event, such as a CI failure, an
outage or a monthly review, a bounded life: one incident, or one period that its
title names. While it is open, later events comment on it; once it closes, the
next event files a new issue. Don't reuse one issue for every recurrence. Its
thread grows without bound, each session that triages it reads all of it, and a
maintainer opening it scrolls past every earlier incident to reach the current
one. The history across incidents lives in the issues they link, such as a CI
failure's cause issues, and in a search for earlier issues of the same kind.

## Live testing against real GitHub

For live experiments against real GitHub behavior (environments, branch
protection, workflow triggers, secret release), `tend-agent/tend-integration`
is a persistent public repo we own, admin via the `tend-agent` account
(`gh auth token --user tend-agent`). Its `main` is branch-protected with
`enforce_admins: false`, so the owner can push directly and reset in place.
The weekly integration test (`.claude/skills/running-tend/references/integration-test.md`)
also drives it, so clean up any probe artifacts (extra workflows, branches,
environments, dummy secrets) when done.

## Site and worker

`site/` is the Astro marketing site (tend-src.com); `worker/` is the
Cloudflare Worker that serves its two data streams from `data/consumers.json`.

The site's dev server starts automatically per worktree via a `wt` post-start
hook (`.config/wt.toml`) on a deterministic port derived from the branch name.
Get the URL with
`wt list statusline --format json | jq -r '.items[].dev_server.url'`; logs land
in `.git/wt/logs/`. Don't run `npm run dev`; it duplicates the running server on
a different port.
