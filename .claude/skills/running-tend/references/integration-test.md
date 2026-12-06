# Weekly integration test

Drives a real issue and a real PR against a persistent test repo, asserts
`tend-triage`, `tend-review`, and `tend-mention` ran end-to-end, and
resets the repo for the next week.

## Safety — read first

This recipe issues destructive operations (close issues, close PRs,
delete branches, lift the merge ruleset to push regenerated workflows to
`main`) against
**exactly one** repo:
`tend-agent/tend-integration`. The literal string `tend-agent/tend-integration`
appears as `--repo` argument on every destructive call below — not a
variable. **Do not substitute a variable**, do not rename the repo, do
not run this recipe against any other repo.

If `tend-agent/tend-integration` does not exist yet, the §1 bootstrap
creates it. Once it exists, subsequent weekly runs only operate on it.

`$GITHUB_TOKEN` in the agent's env is a recognizable dummy, not the
real PAT. The harness's credential-injecting proxy swaps in the real
token on requests to GitHub hosts, so functional probes prove nothing:
`gh auth status`, clones, and API calls all succeed as `tend-agent`
even though the env value is not a working credential anywhere else.
`$CLAUDE_CODE_OAUTH_TOKEN` is likewise unavailable (absent from this
subprocess).

**Never export env credentials out of the sandbox** — in particular,
never pipe `$GITHUB_TOKEN` or `$CLAUDE_CODE_OAUTH_TOKEN` into
`gh secret set`. The exported value is the placeholder (or empty), and
the receiving repo's auth breaks. The fixture's secrets are owned by
the `integration-secrets` workflow in `max-sixty/tend`, which copies
this repo's real secrets into the fixture's `tend` environment (creating
it if missing), outside the sandbox. §1 dispatches it every run.

The bot PAT carries the `workflow` scope (so §2's self-heal push of
generated workflow files succeeds through the proxy) but **does not**
need `delete_repo` — the recipe never deletes the test repo; it resets
in place.

Run steps in order, each wait in the foreground with the longest command
timeout the harness allows: the waits have no fixed limit. The self-heal
(§2) precedes the verification steps so they always exercise current
workflows. Any step failing jumps to §7
(reset), then §8 (report) — including §1, whose reseed failure leaves the
fixture unable to run anything, and which reports without needing the
reset since it created nothing.

## 1. Bootstrap (first run only), merge ruleset and reseed (every run)

Create the test repo if missing, with workflows installed on `main`; the
creation block is a no-op once the repo exists. Then make sure `main`
carries the merge restriction tend's preflight requires: an active update
ruleset that GitHub reports the bot cannot bypass. The bot owns this repo,
so an admin-role bypass actor would let it through; the ruleset names no
bypass actor at all, and §2 lifts it around its own push. Last, dispatch
the `integration-secrets` workflow to seed the fixture's secrets from
outside the sandbox (see Safety above — exporting `$GITHUB_TOKEN` from
here would store the placeholder).

```bash
if ! gh repo view tend-agent/tend-integration --json name >/dev/null 2>&1; then
  gh repo create tend-agent/tend-integration --public --add-readme

  WORK=$(mktemp -d)
  gh repo clone tend-agent/tend-integration "$WORK"
  cd "$WORK"

  mkdir -p .config
  cat > .config/tend.yaml <<'EOF'
bot_name: tend-agent
harness: claude
workflows:
  notifications: false
  ci-failures: false
  nightly: false
  review-runs: false
  weekly: false
EOF

  uv tool run tend@latest init
  gh auth setup-git
  git add .
  git commit -m "chore: install tend (integration-test bootstrap)"
  git push origin main

  cd - >/dev/null
  rm -rf "$WORK"
fi

RULESET_ID=$(gh api repos/tend-agent/tend-integration/rulesets \
  --jq '.[] | select(.name == "Merge access") | .id')
if [ -z "$RULESET_ID" ]; then
  RULESET_ID=$(gh api repos/tend-agent/tend-integration/rulesets \
    --method POST --input - --jq .id <<'EOF'
{
  "name": "Merge access",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "rules": [{ "type": "creation" }, { "type": "update" }, { "type": "deletion" }],
  "bypass_actors": []
}
EOF
  )
fi
case $RULESET_ID in
  ''|*[!0-9]*) echo "tend-integration: no Merge access ruleset: $RULESET_ID"; exit 1 ;;
esac
# Active again if an earlier §2 died between lifting and restoring it.
gh api -X PUT repos/tend-agent/tend-integration/rulesets/"$RULESET_ID" \
  -f enforcement=active >/dev/null
STATE=$(gh api repos/tend-agent/tend-integration/rulesets/"$RULESET_ID" \
  --jq '"\(.enforcement) \(.current_user_can_bypass)"')
[ "$STATE" = "active never" ] \
  || { echo "tend-integration: Merge access is '$STATE', not 'active never'"; exit 1; }

# Reseed the fixture's secrets. Piped, `gh workflow run` prints only the
# created run's URL.
RUN_URL=$(gh workflow run integration-secrets --repo max-sixty/tend)
RUN_ID=${RUN_URL##*/}
case $RUN_ID in
  ''|*[!0-9]*) echo "integration-secrets: dispatch returned no run: '$RUN_URL'"; exit 1 ;;
esac
# No fixed limit: the wait ends with the run. A failed read leaves
# status empty, and the loop reads again.
until read -r status conclusion < <(gh run view "$RUN_ID" --repo max-sixty/tend \
        --json status,conclusion --jq '"\(.status) \(.conclusion // "")"') \
      && [ "$status" = completed ]; do
  sleep 30
done
[ "$conclusion" = success ] || { echo "integration-secrets: $conclusion"; exit 1; }
```

## 2. Verify the generator (self-healing)

Re-run the generator against the committed config. A diff is expected
after every tend release (the version pin moves, and the fixture
disables nightly so this is its only regeneration path) — push the
regenerated files to `main` rather than failing. Assertions: `init`
succeeds against the committed config, and is idempotent.

This runs before the verification steps so they exercise the workflows
this run just wrote, rather than the ones a release ago that it is about
to replace.

The fixture is public, so GitHub's default Actions event policy blocks
`pull_request_target`, and `tend-review` ends in `startup_failure` unless an
active event policy admits it. Assert `tend check`'s `actions-event-policy`
verdict from the same clone. If the policy is missing, create the one
`tend check --fix` would create. The full `--fix` also reconciles checks the
fixture fails on purpose, such as the bot's admin role, so the recipe creates
only this policy. A changed path or event set shows up as a failing verdict
after creation: update the body to match what `check` names.

```bash
WORK=$(mktemp -d)
gh repo clone tend-agent/tend-integration "$WORK"
cd "$WORK"
uv tool run tend@latest init
if [ -n "$(git status --porcelain)" ]; then
  gh auth setup-git
  git add .
  git commit -m "chore: regenerate tend workflows (weekly integration self-heal)"
  # §1's ruleset holds `main` against the bot too: lift it for this one
  # push, and restore it whatever the push does.
  RULESET_ID=$(gh api repos/tend-agent/tend-integration/rulesets \
    --jq '.[] | select(.name == "Merge access") | .id')
  case $RULESET_ID in
    ''|*[!0-9]*) echo "tend-integration: no Merge access ruleset: $RULESET_ID"; exit 1 ;;
  esac
  gh api -X PUT repos/tend-agent/tend-integration/rulesets/"$RULESET_ID" \
    -f enforcement=disabled >/dev/null
  if git push origin main; then PUSHED=0; else PUSHED=1; fi
  gh api -X PUT repos/tend-agent/tend-integration/rulesets/"$RULESET_ID" \
    -f enforcement=active >/dev/null \
    || { echo "tend-integration: Merge access left disabled after the push"; exit 1; }
  [ "$PUSHED" = 0 ] \
    || { echo "tend-integration: push to main failed; fixture not updated"; exit 1; }
fi
uv tool run tend@latest init
[ -z "$(git status --porcelain)" ] \
  || { echo "tend-integration: init not idempotent: $(git status --porcelain)"; exit 1; }
policy_line() {
  uv tool run tend@latest check --repo tend-agent/tend-integration 2>&1 \
    | grep -E '^ *(PASS|FAIL|SKIP|WARN)? *actions-event-policy' || true
}
LINE=$(policy_line)
case $LINE in
  *PASS*) ;;
  *"No active Actions event policy permits"*)
    gh api -H 'X-GitHub-Api-Version: 2026-03-10' \
      repos/tend-agent/tend-integration/actions/policies \
      --method POST --input - >/dev/null <<'JSON'
{
  "name": "Tend events: .github/workflows/tend-review.yaml",
  "enforcement": "active",
  "conditions": { "workflow_path": { "include": [".github/workflows/tend-review.yaml"], "exclude": [] } },
  "rules": [{ "type": "restrict_action_events",
              "parameters": { "allowed_events": ["pull_request_target"] } }]
}
JSON
    LINE=$(policy_line) ;;
esac
case $LINE in
  *PASS*) ;;
  *) echo "tend-integration: actions-event-policy not passing: $LINE"; exit 1 ;;
esac
cd - >/dev/null
rm -rf "$WORK"
```

## 3. Reset to a known-clean state

Close any leftover issues/PRs from prior runs, delete any leftover
branches. `main` is never touched.

```bash
for n in $(gh issue list --repo tend-agent/tend-integration \
            --state open --json number --jq '.[].number'); do
  gh issue close "$n" --repo tend-agent/tend-integration \
    --comment "Cleaned up by weekly integration-test reset."
done

for n in $(gh pr list --repo tend-agent/tend-integration \
            --state open --json number --jq '.[].number'); do
  gh pr close "$n" --repo tend-agent/tend-integration \
    --delete-branch \
    --comment "Cleaned up by weekly integration-test reset."
done

# Any branches still hanging around (orphaned by a crashed prior run).
for b in $(gh api repos/tend-agent/tend-integration/branches \
             --jq '.[].name' | grep -v '^main$' || true); do
  gh api -X DELETE "repos/tend-agent/tend-integration/git/refs/heads/$b"
done
```

## 4. Verify tend-triage

Open a fresh test issue, wait for `tend-triage` to register and finish,
assert the bot commented.

```bash
TS=$(date -u +%Y%m%d-%H%M%S)
# Baseline the latest existing run BEFORE the trigger so a prior
# week's run is never mistaken for this one.
PREV_RUN=$(gh run list --repo tend-agent/tend-integration \
  --workflow tend-triage --limit 1 \
  --json databaseId --jq '.[0].databaseId // empty')
ISSUE_URL=$(gh issue create --repo tend-agent/tend-integration \
  --title "integration-test triage $TS" \
  --body "Automated weekly integration test. The bot's reply confirms tend-triage is working; the reset step will close this.")
ISSUE=${ISSUE_URL##*/}

RUN_ID=""
for _ in $(seq 1 24); do
  RUN_ID=$(gh run list --repo tend-agent/tend-integration \
    --workflow tend-triage --limit 1 \
    --json databaseId --jq '.[0].databaseId // empty')
  [ -n "$RUN_ID" ] && [ "$RUN_ID" != "$PREV_RUN" ] && break
  sleep 5
done
{ [ -n "$RUN_ID" ] && [ "$RUN_ID" != "$PREV_RUN" ]; } \
  || { echo "tend-triage: workflow run never registered"; exit 1; }

# No fixed limit: the wait ends with the run. A failed read leaves
# status empty, and the loop reads again.
until read -r status conclusion < <(gh run view "$RUN_ID" --repo tend-agent/tend-integration \
        --json status,conclusion --jq '"\(.status) \(.conclusion // "")"') \
      && [ "$status" = completed ]; do
  sleep 30
done
[ "$conclusion" = success ] || { echo "tend-triage: $conclusion"; exit 1; }

COMMENTS=$(gh issue view "$ISSUE" --repo tend-agent/tend-integration \
  --json comments --jq '[.comments[] | select(.author.login == "tend-agent")] | length')
[ "$COMMENTS" -ge 1 ] || { echo "tend-triage: no bot comment on issue #$ISSUE"; exit 1; }
```

## 5. Verify tend-review

Clone, create a branch with a trivial README edit, open a PR, wait for
`tend-review` to register and finish, assert the action invoked the
Claude session (artifact present).

The `/tend-ci-runner:review` skill is explicitly directed to exit silently on
self-authored, trivial PRs (GitHub blocks self-approval; the skill keeps
quiet when there are no concerns). So an "is there a bot review on the
PR?" assertion can't distinguish "the action never ran" from "the action
ran and stayed silent by design" — both produce zero reviews. Asserting
on the session-log artifact, which the tend harness action uploads
unconditionally on every invocation, distinguishes the two.

```bash
# Self-contained, like §6: shell state does not survive between blocks, so
# §4's $TS is already gone. The stamp only has to be unique per run, not to
# match §4's — §6 finds this PR by title prefix, never by timestamp.
TS=$(date -u +%Y%m%d-%H%M%S)

WORK=$(mktemp -d)
gh repo clone tend-agent/tend-integration "$WORK"
cd "$WORK"

BRANCH="integration-test-review-$TS"
git checkout -b "$BRANCH"
printf '\n(integration-test edit %s)\n' "$TS" >> README.md
git add README.md
git commit -m "chore: integration-test trivial edit"
gh auth setup-git
git push -u origin "$BRANCH"

# Baseline the latest existing run BEFORE the trigger so a prior
# week's run is never mistaken for this one.
PREV_RUN=$(gh run list --repo tend-agent/tend-integration \
  --workflow tend-review --limit 1 \
  --json databaseId --jq '.[0].databaseId // empty')
PR_URL=$(gh pr create --repo tend-agent/tend-integration \
  --title "integration-test review $TS" \
  --body "Automated weekly integration test. The bot's review confirms tend-review is working; the reset step will close this." \
  --base main --head "$BRANCH")
PR=${PR_URL##*/}

RUN_ID=""
for _ in $(seq 1 24); do
  RUN_ID=$(gh run list --repo tend-agent/tend-integration \
    --workflow tend-review --limit 1 \
    --json databaseId --jq '.[0].databaseId // empty')
  [ -n "$RUN_ID" ] && [ "$RUN_ID" != "$PREV_RUN" ] && break
  sleep 5
done
{ [ -n "$RUN_ID" ] && [ "$RUN_ID" != "$PREV_RUN" ]; } \
  || { echo "tend-review: workflow run never registered"; exit 1; }

# No fixed limit: the wait ends with the run. A failed read leaves
# status empty, and the loop reads again.
until read -r status conclusion < <(gh run view "$RUN_ID" --repo tend-agent/tend-integration \
        --json status,conclusion --jq '"\(.status) \(.conclusion // "")"') \
      && [ "$status" = completed ]; do
  sleep 30
done
[ "$conclusion" = success ] || { echo "tend-review: $conclusion"; exit 1; }

# Session-log artifact presence proves the tend harness action invoked the
# Claude session. The skill may then post a review, post nothing, or
# anything in between — that's a separate concern from "did tend-review
# fire end-to-end?".
ARTIFACTS=$(gh api "repos/tend-agent/tend-integration/actions/runs/$RUN_ID/artifacts" \
  --jq '[.artifacts[] | select(.name | startswith("claude-session-logs"))] | length')
[ "$ARTIFACTS" -ge 1 ] || { echo "tend-review: no session-log artifact on run $RUN_ID"; exit 1; }

cd - >/dev/null
rm -rf "$WORK"
```

## 6. Verify tend-mention (review events)

Submit a comment review on the §5 PR that names the bot, and assert that
a dispatched session ran. The chain is review submitted →
`tend-mention-relay` (the review event re-posted as a
`repository_dispatch`) → verify → handle. A
review the bot writes otherwise starts no session, since the review
workflow applies its own findings; naming the bot is the gate's
mention-wins rule, and it is the only event the single bot identity can
produce that reaches handle.

The assertion stops at the session, as §5's does. The session that boots
is the bot reading its own review, and the self-loop guard tells it to exit
silently — so a reply would assert the behaviour the guard forbids, and
outbound posting is already §4's assertion. The session-log artifact proves
verify said yes and the harness invoked the session: `Token usage` writes
it `if: always()`, so any run that reached the action uploads one, however
short the session.

The match is set-wise: any session-log artifact belonging to a dispatch
run created after the seeding review. `relay` has no authorship gate, so
§5's own `tend-review` review also yields a dispatch run — verify says no,
handle is skipped, success with no artifact — and it may register before or
after the seed; either way it is a run without an artifact, which the match
ignores.

```bash
# Self-contained: after §3's reset the only open PR is §5's, so §6 does
# not depend on a variable set in an earlier block.
PR=$(gh pr list --repo tend-agent/tend-integration --state open \
  --json number,title \
  --jq '[.[] | select(.title | startswith("integration-test review"))][0].number')
[ -n "$PR" ] || { echo "tend-mention: no integration-test PR open"; exit 1; }

# Seed through the API so the cutoff is GitHub's clock, not the runner's.
SEEDED=$(gh api --method POST "repos/tend-agent/tend-integration/pulls/$PR/reviews" \
  -f event=COMMENT \
  -f body="@tend-agent integration test: this review exists to exercise the mention path; no reply is expected." \
  --jq .submitted_at)
[ -n "$SEEDED" ] || { echo "tend-mention: seeding review not submitted"; exit 1; }

# The relay → dispatch hop is seconds with runners free and minutes
# without, so one budget covers registration and the session.
RUNS="[]"
FOUND=0
for _ in $(seq 1 60); do
  RUNS=$(gh run list --repo tend-agent/tend-integration \
    --workflow tend-mention --event repository_dispatch \
    --created ">=$SEEDED" --limit 30 --json databaseId --jq '[.[].databaseId]')
  FOUND=$(gh api "repos/tend-agent/tend-integration/actions/artifacts?per_page=100" \
    | jq --argjson runs "$RUNS" \
        '[.artifacts[] | select((.name | startswith("claude-session-logs"))
                                and (.workflow_run.id | IN($runs[])))] | length')
  [ "$FOUND" -ge 1 ] && break
  sleep 10
done
[ "$RUNS" != "[]" ] || { echo "tend-mention: dispatch run never registered"; exit 1; }
[ "$FOUND" -ge 1 ] || { echo "tend-mention: no dispatched session ran"; exit 1; }
```

## 7. Reset (always — even on failure)

Same as §3; run again to close anything created in §4/§5/§6.

```bash
for n in $(gh issue list --repo tend-agent/tend-integration \
            --state open --json number --jq '.[].number'); do
  gh issue close "$n" --repo tend-agent/tend-integration \
    --comment "Cleaned up by weekly integration-test reset."
done

for n in $(gh pr list --repo tend-agent/tend-integration \
            --state open --json number --jq '.[].number'); do
  gh pr close "$n" --repo tend-agent/tend-integration \
    --delete-branch \
    --comment "Cleaned up by weekly integration-test reset."
done

for b in $(gh api repos/tend-agent/tend-integration/branches \
             --jq '.[].name' | grep -v '^main$' || true); do
  gh api -X DELETE "repos/tend-agent/tend-integration/git/refs/heads/$b"
done
```

## 8. Report failure

If any step failed, report it on `max-sixty/tend`: comment on the open
`integration-test-failure` issue if there is one, otherwise open a new
labeled issue. The label is created on demand so the first failure works
without prior setup.

Assemble the body via a quoted heredoc (so bash doesn't try to evaluate
the inner backticks) and substitute the run URL through `envsubst`:

````bash
gh label create integration-test-failure --color B60205 \
  --repo max-sixty/tend 2>/dev/null || true

export RUN_URL="$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID"
envsubst '$RUN_URL' > "$TMPDIR/integration-failure.md" <<'EOF'
Run: $RUN_URL

Failed at <step>. Captured output:

```
<paste the failing command's stderr and any relevant gh run URLs from
tend-agent/tend-integration; do NOT include any secret values>
```
EOF

if ! OPEN=$(gh issue list --repo max-sixty/tend --state open \
  --label integration-test-failure --json number --jq '.[0].number // empty'); then
  echo "integration-test-failure lookup failed; not filing" >&2
elif [ -n "$OPEN" ]; then
  gh issue comment "$OPEN" --repo max-sixty/tend \
    --body-file "$TMPDIR/integration-failure.md"
else
  gh issue create --repo max-sixty/tend \
    --title "Weekly integration test failed" \
    --label integration-test-failure \
    --body-file "$TMPDIR/integration-failure.md"
fi
````

Only a lookup that succeeds and finds no open issue creates one. A
failed lookup files nothing; report it in the run summary instead.

Include the test repo's failing workflow run URL in the body when
relevant (capture it during §4–§6 before §7's reset moves on).
