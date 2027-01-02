---
name: running-tend
description: Tend-specific instructions for tend CI workflows. Adds non-standard workflow inclusion for usage analysis and repo conventions on top of the bundled tend-ci-runner skills.
metadata:
  internal: true
---

# Tend CI

Repo-specific instructions for tend workflows running on tend itself. The bundled
skills (`/tend-ci-runner:run-tend`, `/tend-ci-runner:review`,
`/tend-ci-runner:triage`, etc.) provide the workflow framework; this skill adds
tend conventions.

## Filing issues in other repos

Standing exception granted: file directly in agent-equipped targets without
asking permission here first. Most tend consumers in `data/consumers.json`
qualify, as do other Claude-Code-action-using repos. The default rule (open
an issue here asking permission first) still applies when the target shows no
agent signals.

## Proposing instructions

`/tend-ci-runner:propose-instructions` routes a bundled rule upstream to
tend, which is this repo, so the rule lands here as a PR rather than an issue.
That PR follows that skill's **Mechanics**, with the file under `plugins/` as
step 2's dedup target. A bundled skill's deterministic helpers live in
`generator/src/tend/runtime/ci/` and run through `tend runtime`; the generator
test suite exercises those commands.

## Non-standard workflows

Tend has agent workflows beyond the generated `tend-*` set:

| Workflow | File | Schedule | Purpose |
|----------|------|----------|---------|
| `review-reviewers` | `review-reviewers.yaml` | daily 09:41 UTC | Outside-in analysis of consumer repo sessions |

`review-reviewers` sweeps only the consumers nobody here maintains; the
workflow file's header says why, and the matrix is the list. A run's window
opens at the **previous successful `review-reviewers` run**, so a daily tick
covers the day. `tend runtime list-recent-runs` caps it at 49h, wide enough to absorb a
missed tick; past that it warns on stderr and the run records a coverage gap
rather than an all-clear.

These use the Claude composite action and produce `claude-session-logs*` artifacts,
but their names don't match the `tend-*` prefix that scripts filter on by
default. `uvx tend@latest init` doesn't rewrite them either, so their
`max-sixty/tend/<harness>@X.Y.Z` pins move only when someone edits the file.

### Usage analysis

Pass extra prefixes when running token reports or listing runs so these
workflows are included; both commands add them to `tend-*`. Run these repo-owned helpers from the Tend checkout
with `uv run --package tend --no-dev`, so they follow this overlay's revision:

```bash
uv run --package tend --no-dev tend runtime token-report --hours "${HOURS:-24}" "review-"
TARGET_REPO=max-sixty/tend uv run --package tend --no-dev tend runtime list-recent-runs review-reviewers "review-"
```

`--hours` is for an ad-hoc look; `review-runs` passes `--since` with its own
Step 1 anchor instead, so its spend covers the same band that step censuses.

## Labels

- `claude-behavior` — findings from `review-reviewers`
- `review-runs` — findings from `review-runs`

## Session Log Paths

`review-reviewers` runs produce one session log per matrix repo in
`.github/workflows/review-reviewers.yaml`.

## Nightly: verify website live data

`tend-src.com` renders its stat strip, activity feed, and currently-tending
dot entirely from the data Worker at `api.tend-src.com`. Each section *hides
itself* when its fetch fails or returns empty, so a Worker outage shows as a
blank page, not an error. Check the Worker directly — it serves the data the
site renders. See [`worker/README.md`](../../../worker/README.md).

```bash
curl -fsS https://api.tend-src.com/activity | jq '{
  prs: .prs.count, reviews: .reviews.count,
  comments: .comments.count, issues: .issues.count,
  recent: ([.prs, .issues, .reviews, .comments] | map(.recent | length) | add)
}'
curl -fsSI https://tend-src.com/ | head -1   # GitHub Pages serving the HTML
```

Healthy: both return HTTP 200, every lifetime `count` > 0, and `recent` > 0.
An empty `/currently-tending` is normal between runs — don't alarm on it.

If `/activity` is non-200, all-zero, or `recent` is 0, wait ~60s and retry
once. (Transient GitHub errors keep the last good data rather than caching
zeros, so a persistent empty is a real signal.) If it persists, file or update
**one** tracking issue (dedup by title, e.g. `website: data Worker returning
empty`) with the failing endpoint, the counts seen, and whether the bots still
have recent activity on GitHub — that localizes the fault to the Worker. The
bot can't rotate the Worker's Cloudflare-side secret itself, so leave the
diagnosis to a maintainer; `worker/README.md` covers the Worker's setup.

## Nightly: where instructions belong

When the survey reads a skill, a reference, or a project instruction file, ask
of it the two questions under **Shipped instructions and tend's own** in
`AGENTS.md`: does it ship, and who acts on it.

## Nightly: don't duplicate the release's regeneration PR

The `release` skill's deploy step opens `chore: regenerate workflows with tend
X.Y.Z` from the `release` branch and leaves it open through CI and review. A
nightly firing in that window still sees the committed workflows on the old
version, so `prepare` reports a change and Step 7 ships a second PR for the
same regeneration. Before shipping it:

```bash
gh pr list --state open --limit 100 --json number,title,headRefName \
  --jq '.[] | select(.title | test("regenerate workflows with tend"))'
```

If one is open, diff its head against the prepared worktree. Where it already
carries the same regenerated files, skip the PR, name the covering PR in the
run summary, and remove the worktree (`git worktree remove <path> --force`).
Ship anything it is missing on its own branch — the release skill asks for the
restamp below in the release commit, so usually there is nothing to ship.

## Nightly: restamp the hand-maintained workflow refs

`init` rewrites only the generated `tend-*.yaml` files, so the workflows under
"Non-standard workflows" hold whatever action ref they were last given by hand.
Every release leaves them a version further behind, and a harness change made by
regenerating skips them entirely.

Run this after the regen step, whether or not it produced a PR:

```bash
git grep --untracked -hoE 'max-sixty/tend/[a-z/-]+@[0-9.]+' -- .github/workflows/ | sort -u
```

The check is on the versions rather than the line count: pipe the same output
through `sed 's/.*@//' | sort -u` and expect exactly one. Two or more, restamp
the hand-maintained files onto the generated files' ref and fold it into the
regen PR — same worktree, same commit.

Each job using `claude`, `codex`, `codex/refresh`, or `land` needs
`max-sixty/tend/setup-runtime@X.Y.Z` before its first Tend operation, pinned to
the same release. Include that prerequisite when restamping a hand-maintained
job. Remove obsolete action inputs (`bot_name`, `allowed_bots`, and
`allowed_non_write_users`); `bot_name` in `.config/tend.yaml` still identifies
the bot for event filtering.

How many lines the listing prints follows from the harnesses
`.config/tend.yaml` selects, so read it against the current config rather than
a remembered count. Whether a hand-maintained file names the right *harness* is a
separate question the listing cannot answer; compare it against the harness
`.config/tend.yaml` configures, and on a mismatch check what else that config
change was supposed to carry.

## Nightly: update the Codex model

Apply **Model compatibility** in `/tend-ci-runner:nightly` before a model or CLI
pin change.

Read the current Codex model catalog once and compare it with
`DEFAULT_MODEL_BY_HARNESS["codex"]` and Codex model pins in
`.config/tend.yaml`. If there is no newer candidate in the same capability
tier, finish this check. For a candidate, verify its capability and price tier
from OpenAI's model and pricing docs rather than name similarity. Move each
default or pin only within the same tier (for example, Sol tier to Sol tier).
A cross-tier change is a product decision, not routine maintenance.

## Weekly: refresh `data/consumers.json`

Public repos that have installed tend. Read by the website's data Worker
(see [`worker/README.md`](../../../worker/README.md)) to power the
currently-tending dot, activity feed, and stat strip. Needs no opt-in
because the workflow files are public.

```bash
uv run --script \
  .claude/skills/running-tend/scripts/refresh_consumers.py
```

The command unions code-search results with the current index, verifies each
repository, and leaves the existing file untouched if a GitHub read fails.
Confirm every repository listed under `removed` no longer has generated Tend
workflows, or is a mirror whose fork guard names another owner, before
publishing the change.

When the refresh adds a repository nobody here maintains, add it to
`.github/workflows/review-reviewers.yaml`'s matrix in the same PR — that
workflow is the only reading those repos' tend runs get.

Open a PR titled `chore: refresh consumers.json` if the file changed. Skip
the PR (no diff to land) when `git status --porcelain data/consumers.json`
is empty — `git diff --quiet` returns 0 for untracked paths, so the
first-run case would no-op. Code search is 10 req/min — one call covers
the whole list.

## Weekly: review harness release notes

Browse the stable releases since the previous weekly run (normally one week) for
[Claude Code](https://github.com/anthropics/claude-code/releases) and
[Codex](https://github.com/openai/codex/releases). Most notes are internal and
need no Tend response. Only investigate changes to behavior Tend depends on:
headless execution and output, permissions and sandboxing, plugin and skill
loading and invocation, model selection, or session-log formats.

Changes that have required Tend work include:

- Claude Code ignored `defaultMode: bypassPermissions` in project settings, so
  Tend had to pass `--permission-mode` on argv.
- Codex added non-interactive plugin installation, which Tend uses to install
  its skills before starting headless sessions.

For any similarly relevant note, search the code, issues, and PRs first. Open a
PR when the change is small enough to make and verify in this run; reserve an
issue for what needs a maintainer decision or verification CI can't reach,
linking the release and proposing the change.

## Weekly: bump pinned versions

Every dependency pin in the repo is in scope — no bot watches this repo, so a
pin outside the sweep drifts until it breaks. Each command below enumerates its
own ecosystem, so a pin added later shows up without anyone remembering to list
it here.

```bash
# Composite-action inputs
yq -r '.inputs | to_entries[] | select(.key | test("_version$"))
  | "\(filename) \(.key) = \(.value.default)"' */action.yaml */*/action.yaml

# Python: `==` and upper bounds freeze a version. Floors (`click>=8.0`) state
# compatibility instead and stay put — raising one only narrows consumer support.
git grep -nE '(==|~=|<=?)[0-9]' -- '*pyproject.toml'
uv lock --upgrade --dry-run

# pre-commit hook revs — the updater rewrites them, `git diff` is the report.
# `--freeze` keeps them commit SHAs, each with a `# frozen: <tag>` comment.
uv tool run pre-commit autoupdate --freeze

# npm: `Wanted` ≠ `Current` is lockfile drift (`npm update <pkg>...`, naming
# the drifted packages — a bare `npm update` re-hoists nested dependencies
# into a lock `npm ci` rejects); `Latest` ≠
# `Wanted` needs the range in package.json moved. Exits 1 when a row prints.
# Install first — `outdated` reads `Current` from `node_modules`, which a CI
# checkout never has, and with none it prints nothing and exits 0.
npm --prefix worker ci && npm --prefix worker outdated
npm --prefix site ci && npm --prefix site outdated
npm --prefix evals ci --ignore-scripts && npm --prefix evals outdated

# Versions pinned in a shell script: uv in install-uv.sh, worktrunk in the
# Codex Cloud setup.
git grep -nE '^[A-Za-z_]*VERSION=' -- '*.sh'
```

Before pushing a changed npm lockfile, verify it from a clean install: delete
that directory's `node_modules`, run `npm ci`, then its checks — `typecheck`
and `test` in `worker/`, `build` in `site/`, `test` in `evals/`. Tests over the `node_modules` an update left behind pass
on a lock that `npm ci`, and so CI, refuses.

What upstream currently publishes:

```bash
npm view @anthropic-ai/claude-code dist-tags.latest
npm view @openai/codex dist-tags.latest
curl -fsS https://pypi.org/pypi/mitmproxy/json | jq -r .info.version
curl -fsS https://pypi.org/pypi/uv/json | jq -r .info.version
gh api repos/max-sixty/worktrunk/releases/latest --jq '.tag_name | ltrimstr("v")'
```

GHA `uses:` refs sweep separately, under a rule of their own — see below.
Out of scope entirely: runner images (`ubuntu-24.04`), `node-version`, and
`requires-python` are platform choices carrying their own rationale, so they
move when a reason arrives rather than on a cadence.
`https://claude.ai/install.sh` is fetched live on purpose:
it is Anthropic's installer for a version-pinned binary, it runs as the
sandbox UID, and a vendored copy would rot against their layout.

Default rule: move to latest and let CI decide — the table below names the pins
where CI can't. Split PRs by who runs the result, and take what fits in one
session rather than clearing a backlog at once — an unswept pin waits a week, a
swamped run finishes nothing.

- **Ships to consumers** — `claude/action.yaml`, `codex/action.yaml`, and
  `codex/refresh/action.yaml` run in consumer jobs from the next release, as
  does every package `uv.lock` holds for the root `pyproject.toml`'s `proxy`
  group, which the actions install the credential proxy from — a closure that
  shares click, jinja2, markupsafe and ruamel-yaml with the generator, so a
  `uv lock --upgrade` nearly always lands here;
  `generator/src/tend/templates/` and `workflows.py` render into their workflow
  files. One PR each, titled `chore: bump <name> to <version>` (the
  uv-plus-mitmproxy PR names both), its body naming what changed.
- **Ours alone** — everything else: pre-commit revs, the workspace dev pins,
  the `uv_build` backend, npm devDependencies, `WORKTRUNK_VERSION`, the
  hand-maintained `.github/workflows/` files and `.config/tend.yaml`. One PR
  for the lot.
- **A major** — an npm `Latest` ≠ `Wanted`, or a new mitmproxy/uv major — gets
  its own PR from either bucket, its body reporting the migration notes.

### Pins with rules of their own

| Pin | File | Rule |
|---|---|---|
| `claude_version` | `claude/action.yaml` | npm's `latest` dist-tag, not `stable` |
| `mitmproxy` | root `pyproject.toml` `proxy` group | `uv lock --upgrade-package mitmproxy` after the `==` move; the rest of the group's closure moves with `uv lock --upgrade` |
| `UV_VERSION` | `shared/steps/install-uv.sh` | move it with `mitmproxy`, and each arch's `sha256` with it, read from the release's `uv-<target>.tar.gz.sha256` assets; the pinned uv must read the `uv.lock` the dev uv writes |
| `codex_version` | `codex/action.yaml`, `codex/refresh/action.yaml` | move both defaults together; `alpha` only for a fix not yet released |
| `uv_build` | `generator/pyproject.toml` | its range must contain the uv doing the build; a stale one only warns during `uv build`, so only this sweep catches it |
| `WORKTRUNK_VERSION` | `.config/codex-cloud/environment.sh` | nothing in CI runs the script, and it dies under `set -euo pipefail` — confirm the release still ships `worktrunk-installer.sh` and that `wt config approvals add --yes` still records approvals without a TTY |

A stale `claude` binary resolves `--model opus`/`sonnet` to a superseded alias
target, so drift silently downgrades the model. In a bump PR, report the
release notes between the old and new pins that affect the integration surfaces
in the release-note pass above.

The `proxy` group locks the process that holds the real PAT and model
credential, so a security fix anywhere in its closure matters here. Check anything security- or
addon-related in its CHANGELOG against the `mitmdump` flags in
`proxy/setup_sandbox.py`, and report the comparison in the PR. The pinned uv
also supplies the agent fallback in both harnesses. CI smokes the installer and
proxy together, so move uv and mitmproxy in one PR.

For `codex_version`, CI's `test-codex-surface` job installs whatever is pinned
and asserts the credential-free CLI surface the action depends on. Before a
bump, require a passing run of the opt-in rotation test, which rotates the
`codex-rotation-test` login with the candidate and checks both the full and
access-only credentials:

```bash
gh workflow run codex-rotation-test.yaml --ref main -f codex_version=<candidate>
```

Inspect Codex's auth manager
too: an unparsable access token must fall through to the stale `last_refresh`,
and that refresh must use the refresh token without requiring the old access
token. Reach that inspection by diffing `codex-rs/login`'s blob SHAs between the
two tags, never by filtering `repos/openai/codex/compare/<old>...<new>`: that
endpoint caps `files` at 300 and `--paginate` does not lift it, so a window of a
few hundred commits drops the directory from the list and reports an all-clear
it cannot support.

```bash
login_blobs() { gh api "repos/openai/codex/git/trees/$1?recursive=1" \
  --jq 'if .truncated then error("tree truncated") else .tree[] | select(.type == "blob" and (.path | startswith("codex-rs/login/"))) | "\(.path) \(.sha)" end' | sort; }
diff <(login_blobs rust-v<old>) <(login_blobs rust-v<new>)
```

The tags carry a `rust-v` prefix the pin does not. Sorting by path puts each
changed blob's before and after lines together, so a modification reads
distinctly from an addition. Read every blob the diff names; empty output is a
real all-clear, because the listing has no 300-file cap and the guard halts on
the one limit it does have rather than returning a short tree. Report the
relevant release notes crossed by the bump in its PR.

### `uses:` refs

Every third-party action is pinned as `owner/repo@<commit sha> # vX.Y.Z`, one
pin per action across the repo; `test_third_party_actions_are_pinned_by_sha`
rejects any other shape. A tag is a pointer its publisher can move, so the
comment only names the release the SHA was taken from.

```bash
git grep -hoE 'uses: [^ ./][^ @]*@[0-9a-f]{40} # v[^ ]+' \
    -- ':!generator/tests' ':!.github/workflows/tend-*' \
  | sed -E 's/uses: //; s/ # /@/' | grep -v '^max-sixty/tend/' | sort -u \
  | while IFS='@' read -r action sha tag; do
      [ "$(gh api "repos/$action/commits/$tag" --jq .sha)" = "$sha" ] \
        || printf '%-30s %-9s -> tag moved off the pinned commit\n' "$action" "$tag"
      latest=$(gh api "repos/$action/releases/latest" --jq .tag_name 2>/dev/null) \
        || { printf '%-30s %-9s -> no releases; read its tags\n' "$action" "$tag"; continue; }
      [ "$tag" = "$latest" ] && continue
      printf '%-30s %-9s -> %s %s\n' "$action" "$tag" "$latest" \
        "$(gh api "repos/$action/commits/$latest" --jq .sha)"
    done
```

A drifted action's new ref is the printed SHA with the new tag as its comment,
replaced at every call site `git grep` finds. A tag that moved off its pinned
commit is what the pin exists to catch: keep the pin and report the move in the
sweep's PR rather than following it. Split the PRs by the buckets above; a new
major gets its own, its body naming what changed across the majors it crosses.

The generated `tend-*.yaml` take their refs from the templates and from
`.config/tend.yaml`'s `setup:`, which is where they move.

## Weekly: integration test

End-to-end check that a fresh install completes and the generated workflows
respond to a real issue and PR. Open `references/integration-test.md` and
follow the recipe in order; do not skip the cleanup step even on assertion
failure.
