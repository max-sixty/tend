# Changelog

Notable changes per release. The `## X.Y.Z` section for each version is
published verbatim as that version's GitHub Release notes
(`.github/workflows/pypi-release.yaml`). Newest first. Releases before
0.1.1 predate this changelog; see the compare views at
https://github.com/max-sixty/tend/compare for their history.

## 0.3.37

### Improved

- The triage skill states what a good triage leaves for the reporter, the maintainer and the project, in place of classifying each issue and following numbered steps. A reply opens with what the reporter can use, such as a fix on its way or a command that gets the result today, and puts source lines and design tradeoffs last. A session tries whether an existing feature can meet a request before it says that none does. A repository skill that names one of the old steps, such as **Step 6: Fix (conservative)**, needs the new section name, **When to open a pull request**. ([#1951](https://github.com/max-sixty/tend/pull/1951))

### Internal

- Draft reviews are recognised only by their `<!-- tend:draft-review -->` marker. Where a draft PR's only review at its current head was posted before the marker existed, marking the PR ready no longer replaces that review. ([#1954](https://github.com/max-sixty/tend/pull/1954))
- Evals run on Claude by default, on the model that Tend's own default resolves to, and `--harness codex` selects Codex. ([#1952](https://github.com/max-sixty/tend/pull/1952))

## 0.3.36

### Improved

- Claude Code 2.1.358. Its `opus` alias, Tend's default `model` for Claude, resolves to Claude Opus 5.6 on most plans, which starts at medium effort unless the repository sets `effort` ([release notes](https://github.com/anthropics/claude-code/releases/tag/v2.1.354)). To stay on Opus 5.5, set `model: claude-opus-5-5` in `.config/tend.yaml`. ([#1908](https://github.com/max-sixty/tend/pull/1908))
- Generated workflows check out with `filter: blob:none`, which clones every commit and tree and downloads older file contents when something first reads them. For a repository with 11.5k commits, that cut a clone from 24 s to 4 s. In a private repository under `merge: yolo`, a `setup:` step that reads older file contents, as `git blame` and `git log -p` do, now fails, because in that mode the checkout doesn't keep its credentials. ([#1930](https://github.com/max-sixty/tend/pull/1930))
- `setup:` entries accept every GitHub Actions step field, including `background`, `wait` and `parallel`. `tend init` still checks each `if:` and refuses the removed `raw` key, and leaves the rest to GitHub, so a misspelled field, or `uses` and `run` in one step, now fails when GitHub loads the generated workflow instead of at `init`. When the agent needs files that a background step writes under the home directory, end `setup:` with a `wait:` for that step. ([#1933](https://github.com/max-sixty/tend/pull/1933))
- Sandbox setup creates the agent's user without copying the runner image's `/etc/skel`, which saves more than 20 seconds a job on GitHub's `ubuntu-24.04` runners when the image's files aren't cached yet. ([#1940](https://github.com/max-sixty/tend/pull/1940))
- The agent's environment leaves out every variable whose value is a path in the directory where the runner keeps `GITHUB_ENV`, so a file command that GitHub adds later is withheld too. What is withheld today is unchanged: `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STATE`, `GITHUB_STEP_SUMMARY`, `GITHUB_TOKEN`, and names starting with `ACTIONS_` or `INPUT_`. Other `GITHUB_*` variables still reach the agent. ([#1938](https://github.com/max-sixty/tend/pull/1938))
- Before writing a fix, sessions read the doc comment and the commit history of the code they would change. Where those record the behavior as intended, a session changes it only for a case that decision didn't weigh, and otherwise leaves the decision to a maintainer. ([#1928](https://github.com/max-sixty/tend/pull/1928))
- Issues that the bot files in other repositories give the problem and the evidence, without a proposed fix. ([#1911](https://github.com/max-sixty/tend/pull/1911))

### Fixed

- `tend check` can report a new `credential-environments` failure, which the nightly run files as configuration drift. An environment that holds a credential and relies only on its deployment branch or tag policy now fails if a workflow using it has any trigger other than `push`, `create`, `pull_request`, `schedule`, `workflow_call`, `workflow_run` or an input-free `workflow_dispatch`; `issues`, `issue_comment`, `pull_request_target`, `merge_group` and `deployment` are newly covered. To clear it, add a required reviewer other than the bot, move the job to a workflow with only the listed triggers, or, except under `merge: yolo`, give a reason for `credential-environments` under `checks.accepted`, which accepts everything that check reports. ([#1937](https://github.com/max-sixty/tend/pull/1937))
- The same check reports `SKIP` when a workflow with one of the newly covered triggers calls a workflow in another repository, and a skipped check makes `tend check` exit 1 under `merge: yolo`. It also reports a required reviewer that is neither a user nor a team as one it can't resolve, instead of stopping with an error. ([#1937](https://github.com/max-sixty/tend/pull/1937))
- Generated checkouts abort a fetch that stays under 1 KB/s for 60 seconds, and `actions/checkout` retries it, instead of waiting for the server to drop the connection. ([#1920](https://github.com/max-sixty/tend/pull/1920))
- The Claude harness retries its download of `https://claude.ai/install.sh` up to five times, including after a connection error. ([#1913](https://github.com/max-sixty/tend/pull/1913))
- A comment on a PR the bot opened is handled by the `tend-mention` session it starts. A session already at work picks up new comments only from the thread that started it. ([#1935](https://github.com/max-sixty/tend/pull/1935))
- `open-pr` searches PRs by any author, not only the bot's, for existing or rejected work on the same problem, and reads the result of its last duplicate search before it creates the PR. ([#1907](https://github.com/max-sixty/tend/pull/1907), [#1935](https://github.com/max-sixty/tend/pull/1935))
- Triage re-runs the jobs of a transient CI failure, if at all, before it closes the failure's report, since a re-run that fails later files a new report. ([#1916](https://github.com/max-sixty/tend/pull/1916))
- Sessions open an issue about a change to a protected interface only when the repository's instructions, docs, tests and neighbouring code don't already settle it. ([#1917](https://github.com/max-sixty/tend/pull/1917))

### Documentation

- `AGENTS.md` tells sessions working on Tend to rely on GitHub, or another outside owner of a set of values, before keeping a hardcoded copy of that set. ([#1945](https://github.com/max-sixty/tend/pull/1945))

### Internal

- The Claude and Codex eval providers share one Git observer, which ignores Git configuration written during the attempt. ([#1942](https://github.com/max-sixty/tend/pull/1942))
- Dependency updates: `pylsqpack` 1.2.1 in the credential proxy, `pygments` 2.21.1, site and worker lockfiles, and `node-forge` 1.6.0, `glob` 14.0.9, `ws`, `mongoose`, `minimatch` and a `gcp-metadata` override in `evals/`. ([#1909](https://github.com/max-sixty/tend/pull/1909), [#1910](https://github.com/max-sixty/tend/pull/1910), [#1918](https://github.com/max-sixty/tend/pull/1918), [#1921](https://github.com/max-sixty/tend/pull/1921), [#1922](https://github.com/max-sixty/tend/pull/1922), [#1923](https://github.com/max-sixty/tend/pull/1923), [#1941](https://github.com/max-sixty/tend/pull/1941), [#1943](https://github.com/max-sixty/tend/pull/1943))

## 0.3.35

### Improved

- Claude Code 2.1.353 and uv 0.14.0 (with `uv_build>=0.12,<0.15` and locked proxy dependencies `asgiref` 3.13.0, `pylsqpack` 1.2.0 and `urwid` 4.2.5). ([#1883](https://github.com/max-sixty/tend/pull/1883), [#1884](https://github.com/max-sixty/tend/pull/1884))
- The Codex harness and refresh action pin `@openai/codex` 0.177.4, and `tend runtime codex check-cli` accepts Codex 0.175.0+'s unknown-key error format without `--strict-config`. Since [0.175.0](https://github.com/openai/codex/releases/tag/rust-v0.175.0), Codex accepts only a frozen set of legacy keys through `-c`/`--config` and fails `codex exec` on any other; a repository passing a non-legacy key through `args` in `.config/tend.yaml` now fails every Codex job before the session starts and needs that setting in a dedicated Codex flag or `config.toml`. ([#1852](https://github.com/max-sixty/tend/pull/1852))
- `tend runtime land-pr intend` checks who pushed a PR's head from the head repository's GitHub activity log (`push` or `branch_creation`) instead of requiring sessions to post a `tend/land/pushed` status, removing `tend runtime land-pr pushed` and the push-recording step from bundled skills. ([#1875](https://github.com/max-sixty/tend/pull/1875))
- Review sessions file confirmed, caller-reachable defects that predate the PR on the default branch as issues directly, and `respond-on-thread` approves the current head when its reply concedes the last finding holding a `COMMENT` review. ([#1899](https://github.com/max-sixty/tend/pull/1899), [#1900](https://github.com/max-sixty/tend/pull/1900))
- `run-tend` drops the rule against ending a turn while background work runs on Claude (which waits for background subagents and commands); `codex/agents-tail.md` keeps the rule for Codex. ([#1888](https://github.com/max-sixty/tend/pull/1888))

### Fixed

- `tend runtime active-subject-runs` batches job lookups for active `tend-land` and `tend-triage` runs through GraphQL `nodes(ids:)` (up to 100 runs per query) instead of one REST `/jobs` call per queued run. ([#1902](https://github.com/max-sixty/tend/pull/1902))
- `tend-notifications` skips threads from another repository sharing the same bot account when that repository's `.config/tend.yaml` names this bot and leaves `notifications` enabled, using one shared `notification_snapshot.owned()` filter across `notifications-check` and the new `tend runtime notifications-snapshot` command. ([#1901](https://github.com/max-sixty/tend/pull/1901))
- Generated `tend-review` and `tend-mention` workflows name each run `#<number> <title>`, and `active-subject-runs` matches runs by subject number rather than display title so mid-run retitling or shared titles do not hide an active run; the site Worker selects Tend runs by workflow path. ([#1876](https://github.com/max-sixty/tend/pull/1876))
- `tend init` reads the default branch from the GitHub API whenever `gh` resolves the repository (falling back to `origin/HEAD` and `main` only when `gh` cannot resolve a repo), and `tend runtime verify-generation` drops its redundant default-branch fetch. ([#1890](https://github.com/max-sixty/tend/pull/1890), [#1891](https://github.com/max-sixty/tend/pull/1891))
- `tend runtime security-preflight` reports unreadable GitHub ruleset or bot-identity reads in `yolo` mode as failed reads (`YOLO_UNREADABLE_ERROR`) rather than branch-protection drift pointing to `tend check --fix`. ([#1879](https://github.com/max-sixty/tend/pull/1879))
- `review-runs prepare-evidence` and `review-reviewers prepare-evidence` create their monthly tracking label when missing before filing the tracking issue. ([#1893](https://github.com/max-sixty/tend/pull/1893))

### Documentation

- `AGENTS.md`, `README.md` and `docs/security-model.md` document how Codex installs plugins and cites `$<skill-name>` mentions, note that PR instruction restoration runs in `event_checkout.py` with `--worktree`, and add guidance on reading existing GitHub state before writing new records. ([#1877](https://github.com/max-sixty/tend/pull/1877), [#1881](https://github.com/max-sixty/tend/pull/1881), [#1882](https://github.com/max-sixty/tend/pull/1882))

### Internal

- Generator all-workflow invariant tests run over a single `_every_workflow` corpus that includes `tend-land` and the Codex credential refresher, and the `shellcheck` pre-commit hook selects every shell script by type (including executable `shared/steps/tend`). ([#1880](https://github.com/max-sixty/tend/pull/1880), [#1885](https://github.com/max-sixty/tend/pull/1885))
- Development, site and eval dependency updates (`css-select` 7.0.0 override for patched `domutils`, `hono` 4.13.28 in `evals/`, pre-commit hooks, site/worker lockfiles, `WORKTRUNK_VERSION` 0.85.1, `actions/upload-pages-artifact` v5.0.1). ([#1886](https://github.com/max-sixty/tend/pull/1886), [#1894](https://github.com/max-sixty/tend/pull/1894), [#1895](https://github.com/max-sixty/tend/pull/1895))

## 0.3.34

### Improved

- Triage and nightly decide whether to open a PR by what the change alters. A defect against existing behavior or a behavior-neutral cleanup clears the bar whoever opened the issue, the bot included; a new or changed interface still needs a maintainer's direction, and a low-priority cleanup waits while the bot's earlier PRs sit unreviewed. `open-pr`'s **Grouping changes** groups small, unambiguous changes by theme in place of one concern per PR, and `install-tend` offers to record the project's stage, protected interfaces and maintenance scope when customizing the overlay. ([#1837](https://github.com/max-sixty/tend/pull/1837))
- Triage closes a CI failure report once each of its failures has a repair merged into the report's branch, without waiting for a run to confirm the repair. A later run that fails the same way is handled as a recurrence. ([#1838](https://github.com/max-sixty/tend/pull/1838))
- Failing commands show why they failed. `codex/refresh`, `codex-rotation-test` and `codex-model-smoke` stream the Codex CLI's output to the step log, so a usage limit's `turn.failed` appears above the failure, and checked subprocesses across the runtime and `install-tend`'s Codex auth script let the command's stderr reach the log. ([#1812](https://github.com/max-sixty/tend/pull/1812), [#1853](https://github.com/max-sixty/tend/pull/1853))
- Claude Code 2.1.346 and uv 0.13.15. The credential proxy's locked dependencies move to mitmproxy 12.3.2 and Tornado 6.6.1, which covers Tornado's open security advisories, with aioquic 1.9.3 and pylsqpack 1.1.3. ([#1849](https://github.com/max-sixty/tend/pull/1849), [#1850](https://github.com/max-sixty/tend/pull/1850), [#1869](https://github.com/max-sixty/tend/pull/1869))

### Fixed

- The Claude and Codex harnesses `exec` the agent supervisor in their launch step, so a cancelled job reaps the sandbox and uploads its session log. Previously the cancel signal stopped at the step's shell, the supervisor kept running, and the run kept only an all-zero `token-usage.json`. ([#1866](https://github.com/max-sixty/tend/pull/1866))
- Generated `tend-mention` handle jobs and `tend-triage` share one concurrency group per thread (`tend-thread-<number>`), so when one comment both mentions the bot and reopens an issue, the second session starts after the first has acted. ([#1862](https://github.com/max-sixty/tend/pull/1862))
- `report-failure` names the repository on every `gh issue` and `gh label` call, so it files the outage report when `setup-runtime` fails before the job's checkout exists. ([#1836](https://github.com/max-sixty/tend/pull/1836))
- `tend runtime review-preflight post` writes its `post:`/`skip:` line to stderr when wrapping a command, so the command's stdout can be piped into `jq`. ([#1844](https://github.com/max-sixty/tend/pull/1844))
- Sandbox setup removes every value of a repeated `includeIf` key that persisted checkouts leave, so a job that persisted credentials twice can start. The credential proxy refuses an `@include` or `@skip` directive with no `if:` argument with its 400 rather than an addon error. ([#1845](https://github.com/max-sixty/tend/pull/1845), [#1846](https://github.com/max-sixty/tend/pull/1846))
- Every runtime read of the bot's login goes through `bot_identity.read()`: yolo's security preflight rejects an empty login, and `notifications-check` tolerates a malformed `gh api user` response. ([#1828](https://github.com/max-sixty/tend/pull/1828))
- `tend runtime review-runs-corrections` includes a bot PR closed in the same second as the window's anchor. ([#1834](https://github.com/max-sixty/tend/pull/1834))

### Documentation

- `install-tend`, `debug-tend-run`, `review-gates` and the README drop stale references. `review-gates`' finding template asks for a `Mechanism` in place of the removed evidence-level and occurrence fields, and `debug-tend-run` names the `Agent` tool for subagent transcripts and matches an unsuffixed `codex-session-logs` artifact. ([#1830](https://github.com/max-sixty/tend/pull/1830), [#1839](https://github.com/max-sixty/tend/pull/1839))

### Internal

- The generator renders standard workflows from one ordered list, each template owning its prompt and step conditions; generated files are unchanged. ([#1842](https://github.com/max-sixty/tend/pull/1842))
- The token report computes costs from the uploads already grouped by run, without a flattened copy or embedded jq program. ([#1841](https://github.com/max-sixty/tend/pull/1841))
- Evals A/B `shared/system-prompt.md` per arm, and add cases for merged CI repairs and visual triage. ([#1838](https://github.com/max-sixty/tend/pull/1838), [#1863](https://github.com/max-sixty/tend/pull/1863), [#1868](https://github.com/max-sixty/tend/pull/1868))

## 0.3.33

### Improved

- Bundled posting skills (`post-to-github`, `open-pr`, and `review`'s `references/inline-comments.md`) support attaching images and video on GitHub issues, pull requests, PR reviews, and inline review replies via `gh ... --attach` and `gh api` uploads to `uploads.github.com/user-attachments/assets`, using captures already on hand or produced by tooling available in the environment. `open-pr` switches PR description edits from `gh api -X PATCH` to `gh pr edit`, and `docs/security-model.md` notes that uploaded attachments have no delete endpoint. ([#1823](https://github.com/max-sixty/tend/pull/1823))

### Fixed

- `tend runtime mark-notification-read` and `notifications-check` share a new GraphQL `subject_activity` reader so `tend-notifications` marks threads read when the only activity since an event run started was the bot's own review or reply, or when a closed or merged subject has no activity from others after the bot's last action. Read errors and truncated connections fail open and keep the thread unread. ([#1822](https://github.com/max-sixty/tend/pull/1822))
- Nightly **Resolved issues** routes closure decisions through **Reconcile existing work** in `/tend-ci-runner:triage`, closing issues verified resolved on the default branch while still excluding `tend-outage` and `tend-rate-limit` trackers. ([#1817](https://github.com/max-sixty/tend/pull/1817))
- `tend runtime workflow-steps reaction` uses `_common.gh_paginated` and `_common.actor_login`, so a malformed response page emits a warning rather than failing the step with `TypeError`. ([#1818](https://github.com/max-sixty/tend/pull/1818))

## 0.3.32

### Fixed

- Bundled triage and bug-fixing skills (`run-tend`, `fix-a-bug`, `open-pr`, and `triage`'s `references/ci-failures.md`) now state that no Tend session starts from the bot's own comments (so unfinished issues wait for the nightly or weekly sweep), keep sessions running feasible experiments before leaving work open, and instruct multi-cause `tend-ci-cause` issues to work independent causes in parallel subagents or split distinct unowned causes into child cause issues. ([#1816](https://github.com/max-sixty/tend/pull/1816))

## 0.3.31

### Improved

- Review judges a change against one goal: it does what it claims for every input that can reach it in use, breaks nothing it reaches, and earns what it adds. Short considerations on depth, other inputs, scope and tests replace the code-quality, correctness and testing checklists and the instruction to report every other place a pattern occurs; an input the change leaves failing still holds the change, even when it looks rare. `code-review` condenses its angles into one list that keeps the verify step and the gap sweep, and its instruction-placement checks move to **What the text carries** in `propose-instructions`. ([#1813](https://github.com/max-sixty/tend/pull/1813))
- Sessions don't ask anyone to implement work the bot could do itself. On someone else's work, while a direction is still open, they lay out the options and leave the choice to the maintainer, then offer to do the chosen one. ([#1765](https://github.com/max-sixty/tend/pull/1765))
- The nightly's reachability gate applies only to correctness fixes, so dead code, stale documentation and missing tests are judged on their own. A finding that clears the bar for a PR but goes unfixed in the run goes to an issue, or to a comment on an existing one, rather than only to the run summary. ([#1811](https://github.com/max-sixty/tend/pull/1811))

### Fixed

- The Claude harness runs `claude -p` with `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`, so it waits for background subagents still running after the last turn instead of stopping them after Claude Code's default 600 s. The run's timeout still bounds the session. ([#1810](https://github.com/max-sixty/tend/pull/1810))

### Internal

- Evals run trajectory cases on Claude Code through `claude-provider.cjs` and add three Leaf review replays. Cases whose verdict check returned a string, which Promptfoo 0.127 counts as an error, now fail cleanly. ([#1813](https://github.com/max-sixty/tend/pull/1813))
- `ci_failure_report`, `mention_verify` and `notifications_check` call `_common`'s paginated read and `actor_login` instead of their own copies. ([#1807](https://github.com/max-sixty/tend/pull/1807))

## 0.3.30

### Improved

- Bundled waiting-on-a-person assignment lives in one `run-tend` section (**Threads waiting on a person**) and covers the configured bot's pull requests as well as open issues. Sessions keep a thread assigned to the person it waits on, unassign only bot-made assignments once resolved (verified via the paginated issue timeline), skip verified `restricted` and code-owner-requested PRs, and pass over human-assigned bot PRs in the nightly unfinished-PR sweep. ([#1804](https://github.com/max-sixty/tend/pull/1804))
- Claude Code 2.1.337 and uv 0.13.13. The credential proxy's locked dependencies move to pyOpenSSL 26.5.1 (carrying 26.5.0's per-connection callback-exception fix) and wcwidth 0.9.6. ([#1795](https://github.com/max-sixty/tend/pull/1795), [#1796](https://github.com/max-sixty/tend/pull/1796), [#1797](https://github.com/max-sixty/tend/pull/1797))

### Fixed

- `tend runtime bot-review-state dismiss` and `dismiss-stale` dismiss every undismissed bot `APPROVED` review on the PR rather than only the newest one, preventing older stacked approvals from standing after a dismissal. ([#1803](https://github.com/max-sixty/tend/pull/1803))
- `tend runtime review-preflight start` shares `post`'s rule on `ready_for_review`, keeping an existing full review at the head standing and re-reviewing only draft-mode reviews. ([#1791](https://github.com/max-sixty/tend/pull/1791))
- `tend runtime review-runs-corrections` exits 2 when its `since` argument is empty instead of reporting an empty window. ([#1792](https://github.com/max-sixty/tend/pull/1792))
- The `notifications` issue-dedup recipe and the integration test's baseline and ruleset lookups fail on `gh` errors instead of treating empty output as none found. ([#1798](https://github.com/max-sixty/tend/pull/1798))
- The Codex runner unlinks `codex-final-message.md` directly in Python instead of calling `/usr/bin/rm`. ([#1787](https://github.com/max-sixty/tend/pull/1787))

### Internal

- Sandbox and lifecycle helpers drop redundant `/usr/bin/` and `/usr/sbin/` prefixes, replace `/usr/bin/env` wrappers with `env=`, and append `$AGENT_HOME/.local/bin` to the back of the sandbox `PATH`. ([#1788](https://github.com/max-sixty/tend/pull/1788))
- `tend runtime list-recent-runs` and `token-report` share workflow selection via `tend_workflows()`; positional prefixes passed to `list-recent-runs` now add to `tend-*` rather than replacing it. ([#1794](https://github.com/max-sixty/tend/pull/1794))
- `tend runtime codex check-cli` probes every CLI flag and `-c` config key `run_codex` passes, and the weekly integration test runs `tend check --fix` so its fixture creates the Actions event policy `tend-review` needs. ([#1790](https://github.com/max-sixty/tend/pull/1790), [#1802](https://github.com/max-sixty/tend/pull/1802))
- Evals move to promptfoo 0.127.0 with security overrides for `cross-spawn` and `ws`, and development and deployment tooling is updated. ([#1789](https://github.com/max-sixty/tend/pull/1789), [#1784](https://github.com/max-sixty/tend/pull/1784), [#1786](https://github.com/max-sixty/tend/pull/1786), [#1799](https://github.com/max-sixty/tend/pull/1799))

## 0.3.29

### Improved

- Weekly maintenance sweeps the repository for failure mechanisms exposed by the past week's merged PRs and default-branch commits, backed by `tend runtime recent-merged-prs`. Confirmed siblings are routed to triage issues or PRs alongside any matching lint or invariant check. ([#1782](https://github.com/max-sixty/tend/pull/1782))
- Review findings state what is wrong and its impact without prescribing the fix, leaving inline `suggestion` blocks for cases where the author or repository instructions ask for one. Findings hold approval only when they are worth another round, bot-authored PRs push fixes only for holding findings, and `merge-pr` no longer blocks on the bot's own unresolved findings. ([#1777](https://github.com/max-sixty/tend/pull/1777))
- The nightly rolling survey inspects one contiguous 1/28 area of tracked files in path order each night, reviews the area as a whole, and follows leads such as duplicate code elsewhere in the repository. Lock files, `.snap` snapshots, and `_regtest_outputs/` directories are excluded from the rotation. ([#1752](https://github.com/max-sixty/tend/pull/1752), [#1756](https://github.com/max-sixty/tend/pull/1756), [#1720](https://github.com/max-sixty/tend/pull/1720))
- Code review and the nightly survey audit instruction files and skills for restated, misplaced, or code-replaceable prose, and code review flags shell lookups whose failed command produces empty output treated as "none found". ([#1774](https://github.com/max-sixty/tend/pull/1774), [#1773](https://github.com/max-sixty/tend/pull/1773))
- Codex defaults to `codex_version` 0.172.0 and `gpt-6.2-sol`, passes `--trust` to `codex exec` so base-restored `.codex/` config continues to load on Codex 0.169+, and exports `TEND_DEADLINE` under the same timeout supervisor and `timeout_seconds` input as Claude. ([#1766](https://github.com/max-sixty/tend/pull/1766), [#1748](https://github.com/max-sixty/tend/pull/1748))
- Claude Code 2.1.332 and uv 0.13.10. The credential proxy's locked dependencies move to certifi 2026.11.20 and wcwidth 0.9.5. ([#1725](https://github.com/max-sixty/tend/pull/1725), [#1760](https://github.com/max-sixty/tend/pull/1760), [#1727](https://github.com/max-sixty/tend/pull/1727), [#1761](https://github.com/max-sixty/tend/pull/1761))
- `install-tend` sets the bot account's avatar to the repository's logo during Step 10 and accepts `sk-ant-oat02-` as well as `sk-ant-oat01-` prefixes in the Claude OAuth token check. ([#1744](https://github.com/max-sixty/tend/pull/1744), [#1763](https://github.com/max-sixty/tend/pull/1763))
- The creation limiter leaves every `Creation allowance exhausted` tracker out of the creation count, files a tracker whenever none is open, and treats any maintainer close as approving additional capacity. ([#1719](https://github.com/max-sixty/tend/pull/1719))

### Fixed

- Generated agent jobs run `max-sixty/tend/report-failure@X.Y.Z` under system Python whenever an earlier step such as `setup-runtime`, checkout, or `setup:` fails and skips the harness, recording a `tend-outage` row that names the failed step. ([#1749](https://github.com/max-sixty/tend/pull/1749))
- `tend init` and `tend check` refuse to overwrite or audit workflows generated by a newer version of Tend, printing both versions and the `uvx --exclude-newer-package tend=false` rerun command. `tend runtime nightly-workflow-update version` returns the newest stamped version across workflows. ([#1737](https://github.com/max-sixty/tend/pull/1737))
- `.config/tend.yaml` rejects non-mapping `secrets`, `workflows`, and `checks` sections and non-list `setup` values with a config error instead of crashing or silently loading defaults. ([#1738](https://github.com/max-sixty/tend/pull/1738), [#1740](https://github.com/max-sixty/tend/pull/1740))
- Event checkout restores `.codex/` from the PR base branch and removes fork-added files before a review or mention session starts. ([#1726](https://github.com/max-sixty/tend/pull/1726))
- `tend-notifications`' boot gate skips same-repository notifications whose issue or PR is already owned by a running or queued Tend workflow, re-checking the live subject title before dropping an entry. ([#1743](https://github.com/max-sixty/tend/pull/1743))
- `poll-pr-checks` reports fork `pull_request` workflows awaiting maintainer approval (`action_required`) as unverified instead of green, and ends its wait near `TEND_DEADLINE` as unverified when rollup reads keep failing. ([#1736](https://github.com/max-sixty/tend/pull/1736), [#1730](https://github.com/max-sixty/tend/pull/1730))
- `tend runtime rerun-failed-jobs` exits 3 without rerunning when an open PR on the run's head branch has moved to a newer commit, and `/tend-ci-runner:monitor-ci` leaves a head pushed by another bot session to that session instead of re-pinning. ([#1758](https://github.com/max-sixty/tend/pull/1758), [#1735](https://github.com/max-sixty/tend/pull/1735))
- `tend runtime active-subject-runs` releases triage batch numbers dropped by `triage-batch select` once the matrix expands, and `bot-review-state` treats an approval whose timestamp matches a force-push to the second as stale. ([#1724](https://github.com/max-sixty/tend/pull/1724))
- `tend runtime red-default-branch-runs` keys committed workflow closures by triggering event as well as path, so a green push run no longer closes a red scheduled run. ([#1721](https://github.com/max-sixty/tend/pull/1721))
- `tend runtime token-report` falls back to per-run artifact reads when a repository-wide artifact listing page fails, and its summary footnote attributes omitted runs to either non-agent workflows or missing/unreadable session logs. ([#1672](https://github.com/max-sixty/tend/pull/1672), [#1775](https://github.com/max-sixty/tend/pull/1775))
- Review's pre-submit check requires the second pass's examined angles, candidates, and verdicts instead of a bare "no findings", and follow-up approvals under an overlay that requires an `APPROVE` body no longer restate earlier review bodies. ([#1741](https://github.com/max-sixty/tend/pull/1741), [#1776](https://github.com/max-sixty/tend/pull/1776))
- `post-to-github`'s inline-reply dedup check paginates past 100 review comments and stops if the fetch fails. The `notifications`, `review-runs`, and `review-reviewers` skills cite shared files under `references/` instead of literal `@` imports. ([#1771](https://github.com/max-sixty/tend/pull/1771), [#1732](https://github.com/max-sixty/tend/pull/1732))
- `run-tend` and `parallel-maintenance` state that ending the turn while needed work is still running loses that work, and `nightly` Step 8 delegates verification to `fix-a-bug`'s local bar instead of requiring a full test suite run. ([#1676](https://github.com/max-sixty/tend/pull/1676), [#1768](https://github.com/max-sixty/tend/pull/1768))
- `tend check` and the setup docs give GitHub's revised December 2, 2026 date for the default `pull_request_target` block. ([#1750](https://github.com/max-sixty/tend/pull/1750))

### Documentation

- Shipped skills drop harness-specific workarounds (the `.claude/skills/` write workaround and Claude-only output thresholds) and stale references to retired sandbox levers, the weekly Codex refresher, and backgrounding. ([#1751](https://github.com/max-sixty/tend/pull/1751), [#1755](https://github.com/max-sixty/tend/pull/1755))
- `install-tend` notes that an unlisted repo-level secret fails `tend check` and cites the bundled `${CLAUDE_SKILL_DIR}/README.md`. ([#1745](https://github.com/max-sixty/tend/pull/1745))

### Internal

- `codex-rotation-test.yaml` rotates a dedicated Codex login with an exact candidate CLI version, and `codex-model-smoke` installs Codex with `--ignore-scripts` before staging auth. ([#1747](https://github.com/max-sixty/tend/pull/1747), [#1754](https://github.com/max-sixty/tend/pull/1754), [#1722](https://github.com/max-sixty/tend/pull/1722))
- Evals bump promptfoo to 0.126.0, run Codex cases on `DEFAULT_MODEL_BY_HARNESS["codex"]`, fetch unreachable pinned commits before staging, and update `evals/AGENTS.md` and `AGENTS.md` skill-authoring guidance. ([#1746](https://github.com/max-sixty/tend/pull/1746), [#1779](https://github.com/max-sixty/tend/pull/1779), [#1778](https://github.com/max-sixty/tend/pull/1778), [#1780](https://github.com/max-sixty/tend/pull/1780), [#1781](https://github.com/max-sixty/tend/pull/1781))
- Shared helpers consolidate CODEOWNERS validation and generated-path lists; `refresh_consumers.py` skips mirrored repos, the weekly integration test comments on an open failure issue instead of filing another, and development tooling is updated. ([#1739](https://github.com/max-sixty/tend/pull/1739), [#1770](https://github.com/max-sixty/tend/pull/1770), [#1664](https://github.com/max-sixty/tend/pull/1664), [#1772](https://github.com/max-sixty/tend/pull/1772), [#1728](https://github.com/max-sixty/tend/pull/1728), [#1762](https://github.com/max-sixty/tend/pull/1762))

## 0.3.28

### Improved

- A CI failure report covers one incident: a failed run comments on its lane's open report, or files a new one when none is open, and Tend no longer reopens a report that triage closed. Nightly hands a failure whose owner lapsed to a cause issue instead of reopening the report. ([#1715](https://github.com/max-sixty/tend/pull/1715))
- The creation limiter files one `Creation allowance exhausted` tracker per spell of refusals instead of reopening a single tracker. The newest tracker filed in the past 24 hours no longer counts toward the allowance, no tracker is filed once creations reach twice the limit, and a failed tracker read still returns the refusal with its usage. ([#1716](https://github.com/max-sixty/tend/pull/1716))
- Review's duplication check covers any function, type, constant, selector, style rule or inline check that repeats something the codebase already answers, searched by question and value as well as name, and the nightly survey searches the whole repository for code answering the same question. ([#1646](https://github.com/max-sixty/tend/pull/1646))
- Before editing or reviewing a file, sessions read the `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` and `AGENTS.override.md` files in its directory and each ancestor, which Claude Code doesn't load for shell reads. ([#1712](https://github.com/max-sixty/tend/pull/1712))
- Review approves a PR only when it is worth merging, not only correct: it weighs the benefit against what the PR adds and any cheaper route, and otherwise posts a `COMMENT` naming the cost. Self-authored PRs get the same weighing. ([#1651](https://github.com/max-sixty/tend/pull/1651))

### Fixed

- `poll-pr-checks` reports a PR head as unverified, rather than approving it or calling it green, when GitHub reports the PR as conflicting there and no CI ran. ([#1713](https://github.com/max-sixty/tend/pull/1713))
- CI waits stay on `/tend-ci-runner:monitor-ci`'s poll instead of `gh event listen`, which gh 2.105.0 suggests to agents and which fails without the Event Streams preview. ([#1708](https://github.com/max-sixty/tend/pull/1708))

### Documentation

- The README installs the plugin with one command, `claude plugin install install-tend --marketplace max-sixty/tend`. ([#1707](https://github.com/max-sixty/tend/pull/1707))
- The install-time security reference names the classic PAT as the only bot credential. ([#1709](https://github.com/max-sixty/tend/pull/1709))

### Internal

- The eval lockfile takes `basic-ftp` 6.2.6 through `proxy-agent` 8.0.3, the Claude launcher writes session settings from Python, and `test_checks.py` drops stale `gh` fakes. ([#1706](https://github.com/max-sixty/tend/pull/1706), [#1710](https://github.com/max-sixty/tend/pull/1710), [#1714](https://github.com/max-sixty/tend/pull/1714))

## 0.3.27

### Improved

- The nightly sweep restarts stalled CI causes, and the weekly sweep restarts other issues the bot left unfinished. `tend runtime idle-issues` lists the open `tend-ci-cause` issues with no assignee but the bot, no queued or running Tend run and no open PR that will close them, and nightly sends each one to triage. Weekly reads the other open issues the bot had the last word on and sends to triage only those where the bot owes the next step. The checks for unfinished issues and bot PRs, red default-branch CI and unaddressed Dependabot alerts move from `review-runs` to nightly, and a session keeps an issue assigned to the person a request waits on until they act. ([#1688](https://github.com/max-sixty/tend/pull/1688))
- Nightly files a reachable defect it doesn't fix as an issue, or as a comment on an open issue that covers it, instead of only listing it in the step summary. ([#1699](https://github.com/max-sixty/tend/pull/1699))

### Fixed

- `review-runs` drains `tend-outage` trackers that the bot closed for another reason. It closes trackers with `tend runtime review-runs close-outage-trackers`, which marks the close and leaves open any tracker that gained a row since the sweep read it, and it skips a closed tracker only when that mark is its latest row. ([#1700](https://github.com/max-sixty/tend/pull/1700))
- The sandbox gets its own `XDG_RUNTIME_DIR`, so tools that write there, such as the .NET SDK on its first run, no longer fail on the runner's directory. ([#1697](https://github.com/max-sixty/tend/pull/1697))

### Internal

- Stale comments in the Claude action and the failure-report step are corrected, and tests assert that generated prompts reach the agent and no longer inherit `TEND_ISSUE_NUMBER`. ([#1701](https://github.com/max-sixty/tend/pull/1701), [#1702](https://github.com/max-sixty/tend/pull/1702), [#1703](https://github.com/max-sixty/tend/pull/1703))

## 0.3.26

### Improved

- The creation limit is a broad guard against runaway creation: in any rolling 24 hours the bot may create up to four times its daily average over the week before, and at least 30, where it was twice the previous seven UTC days' average with a floor of 10. Each maintainer close of the tracker in the past 24 hours doubles the limit, replacing seven-day approval floors. Refusals file a tracker titled `Creation allowance exhausted`; trackers titled `Creation allowance reached` are no longer reopened. The credential proxy forwards one creation at a time instead of reconciling receipts from GitHub's responses. ([#1693](https://github.com/max-sixty/tend/pull/1693))
- Claude Code 2.1.325 and uv 0.13.8. The credential proxy's locked dependencies move to mitmproxy-rs 0.12.16 and argon2-cffi-bindings 26.2.0. ([#1690](https://github.com/max-sixty/tend/pull/1690), [#1691](https://github.com/max-sixty/tend/pull/1691))

### Internal

- Codex evals pin promptfoo 0.124.1, the newest release that accepts the pinned Codex SDK, and development tooling is updated. ([#1689](https://github.com/max-sixty/tend/pull/1689), [#1692](https://github.com/max-sixty/tend/pull/1692))

## 0.3.25

### Improved

- Triage closes a CI failure report once every failure it owes has an owner, a transient resolution or work a maintainer ended, and the lane's next failed run reopens the report with a comment. So each failed run on a branch that stays red starts a triage session. With no open report, a failed run reopens the lane's newest report unless the lane passed since it was filed, and files a new one otherwise. The daily `review-runs` sweep judges a red lane's newest report, open or closed: it closes an open report that triage finished, and reopens a closed one whose failure lost its owner. A PR review hands a failure the default branch shares to that report and the owners its diagnosis links. ([#1677](https://github.com/max-sixty/tend/pull/1677))
- `.config/tend.yaml` takes `checks.accepted`, a map from a `tend check` name to the maintainer's reason for accepting its failure. An accepted failure prints as `ACCEPTED <name> — <reason>`, no longer makes `tend check` exit 1, and is left alone by `--fix`. It is refused under `merge: yolo`. ([#1662](https://github.com/max-sixty/tend/pull/1662))
- Claude Code 2.1.322, uv 0.13.7 and `actions/upload-artifact` v7.0.2. The credential proxy's locked dependencies move to graphql-core 3.3.2, a security release of its parser. ([#1665](https://github.com/max-sixty/tend/pull/1665), [#1667](https://github.com/max-sixty/tend/pull/1667), [#1671](https://github.com/max-sixty/tend/pull/1671))

### Fixed

- `setup-runtime` retries the uv release download up to five times, so one transient 5xx from GitHub's release CDN no longer fails the run. ([#1666](https://github.com/max-sixty/tend/pull/1666))
- CI polling ends before the Claude session's timeout: within 10 minutes of it, a poll returns the red already standing, or unverified, and the pre-approval check stays undecided rather than approving. An external check's failure, such as a commit status or Codecov's, returns red once two reads 30 seconds apart agree, without waiting for hung Actions jobs. A cancelled matrix check is superseded by a later run of the same workflow and event, so a passing replacement no longer leaves it unverified. ([#1683](https://github.com/max-sixty/tend/pull/1683), [#1584](https://github.com/max-sixty/tend/pull/1584), [#1526](https://github.com/max-sixty/tend/pull/1526))
- Report triage searches for an existing cause by the complete test name, and rechecks open causes and PRs just before filing, so a sibling report's session that filed the cause first is found rather than duplicated. ([#1673](https://github.com/max-sixty/tend/pull/1673))
- The `tend-outage` tracker says later failed runs appear in its comments, and that closing it needs every recorded run diagnosed. `review-runs` describes the census output `list-recent-runs` prints. ([#1598](https://github.com/max-sixty/tend/pull/1598), [#1680](https://github.com/max-sixty/tend/pull/1680))

### Documentation

- The security model's triage, tend-land, sandbox `PATH` and rate-limit tracker passages match the code, and the branch-protection check's docstring says an absent ruleset is unprotected. ([#1685](https://github.com/max-sixty/tend/pull/1685), [#1681](https://github.com/max-sixty/tend/pull/1681))

### Internal

- Development tooling and eval dependencies updated. ([#1669](https://github.com/max-sixty/tend/pull/1669), [#1674](https://github.com/max-sixty/tend/pull/1674), [#1678](https://github.com/max-sixty/tend/pull/1678), [#1679](https://github.com/max-sixty/tend/pull/1679), [#1682](https://github.com/max-sixty/tend/pull/1682), [#1684](https://github.com/max-sixty/tend/pull/1684))

> _This was written by Claude Code on behalf of max-sixty_

## 0.3.24

### Improved

- Triage jobs share a concurrency group only with jobs for the same issue (`tend-triage-<issue>`), so sessions for different issues run at once, up to the account's job limit. `workflows.triage.max_parallel` bounds one dispatched batch. ([#1648](https://github.com/max-sixty/tend/pull/1648))
- With the review's CI wait off (`workflows.review.await_ci: false`), every session is told so through the system prompt, and a session that pushes to a PR with no human author hands its CI to tend-land instead of polling. A push to a human's PR stays with the session that made it. `land-pr intend` accepts a head on a PR GitHub marks as bot-authored, such as Dependabot's. ([#1648](https://github.com/max-sixty/tend/pull/1648), [#1652](https://github.com/max-sixty/tend/pull/1652))
- The nightly token report reads session logs from one paged artifact listing and skips runs whose jobs were all skipped, cutting its GitHub API requests. ([#1644](https://github.com/max-sixty/tend/pull/1644), [#1653](https://github.com/max-sixty/tend/pull/1653))
- Claude Code 2.1.316 and uv 0.13.6. ([#1633](https://github.com/max-sixty/tend/pull/1633), [#1634](https://github.com/max-sixty/tend/pull/1634))

### Fixed

- Review reads an approval that GitHub dismissed as stale on a push as automatic, and reviews the new head. ([#1650](https://github.com/max-sixty/tend/pull/1650))
- The yolo security preflight fails on an unreadable CODEOWNERS read with the failed `gh` call, rather than reporting a missing rule. ([#1643](https://github.com/max-sixty/tend/pull/1643))
- `tend check --fix` refuses to overwrite a tag ruleset whose target or conditions differ from the canonical all-tags selection. ([#1638](https://github.com/max-sixty/tend/pull/1638))
- Codex sessions waiting on CI set an hour's yield on the `exec` cell and `wait` calls as well as `write_stdin`, so a poll no longer returns every second. ([#1641](https://github.com/max-sixty/tend/pull/1641))

### Documentation

- The bot token must be a classic PAT; GitHub's notifications API accepts no fine-grained token. ([#1656](https://github.com/max-sixty/tend/pull/1656))
- `debug-tend-run` lists the main session logs of the job being debugged instead of taking the first `.jsonl`. ([#1655](https://github.com/max-sixty/tend/pull/1655))

### Internal

- Tend's own workflows run on Claude, and its monthly reviewer-tracking issues close when the next month's opens. ([#1639](https://github.com/max-sixty/tend/pull/1639), [#1657](https://github.com/max-sixty/tend/pull/1657))

> _This was written by Claude Code on behalf of max-sixty_

## 0.3.23

### Improved

- Issue and PR creations share a rolling 24-hour allowance scaled to recent traffic, with a minimum of ten. Closing the new tracker sets a seven-day floor based on twice the greater of normal capacity and recent usage; the floor survives a falling baseline. Closes of old-policy trackers do not grant the new floor. ([#1626](https://github.com/max-sixty/tend/pull/1626))

### Fixed

- Rolling workflow-update PRs describe the full change from the default branch, including earlier unmerged updates already on their branch. ([#1596](https://github.com/max-sixty/tend/pull/1596))
- Update credential-proxy dependencies to mitmproxy 12.3.1, Brotli 1.2.1 and pyasn1 0.6.5. ([#1593](https://github.com/max-sixty/tend/pull/1593), [#1625](https://github.com/max-sixty/tend/pull/1625))

### Documentation

- Remove stale harness-version and plugin-script details from setup and maintenance guidance. ([#1611](https://github.com/max-sixty/tend/pull/1611))

### Internal

- Update evaluation and activity-worker dependencies. ([#1574](https://github.com/max-sixty/tend/pull/1574), [#1575](https://github.com/max-sixty/tend/pull/1575), [#1589](https://github.com/max-sixty/tend/pull/1589), [#1590](https://github.com/max-sixty/tend/pull/1590), [#1604](https://github.com/max-sixty/tend/pull/1604))

> _This was written by Codex on behalf of max-sixty_

## 0.3.22

### Fixed

- Issue workers are instructed to execute available diagnostic experiments and retain unfinished work until completion, an active handoff, or a specific blocker. Recording a next action on an issue does not count as a handoff. ([#1618](https://github.com/max-sixty/tend/pull/1618))
- Triage and daily recovery follow replacement PRs to landed repairs and close issues when evidence establishes full resolution. Partial repairs, intermittent failures, active workers, and maintainer holds retain their existing safeguards. ([#1618](https://github.com/max-sixty/tend/pull/1618))

> _This was written by Codex on behalf of max-sixty_

## 0.3.21

### Improved

- Triage processes issue batches with configurable `workflows.triage.max_parallel` (default five). Batches remain serialized, and recovery splits large selections to fit GitHub limits. Manual dispatch now accepts `issues`, a JSON array, in place of `issue` and `title`. ([#1603](https://github.com/max-sixty/tend/pull/1603))
- Daily and weekly maintenance delegate independent repairs through issues and investigate work with subagents. Codex sessions can exceed the default four-agent limit. ([#1609](https://github.com/max-sixty/tend/pull/1609))
- **Action callers:** Run `setup-runtime` at the same release ref before `claude`, `codex`, `land`, or `codex/refresh`. The harness `bot_name` input and Codex's unused `allowed_bots` and `allowed_non_write_users` inputs are removed; config `bot_name` remains supported. Generated workflows include these changes. ([#1608](https://github.com/max-sixty/tend/pull/1608))
- **Config:** TOML configurations and `sandbox_env`, `sandbox_path`, and `sandbox_setup` are rejected with migration guidance. Convert to YAML and use `setup:` steps with `$GITHUB_ENV` and `$GITHUB_PATH`. ([#1610](https://github.com/max-sixty/tend/pull/1610))

### Fixed

- Startup configuration restoration handles wildcard, newline, and non-UTF-8 filenames literally while preserving trusted-base instruction pinning. ([#1610](https://github.com/max-sixty/tend/pull/1610))

### Internal

- Release artifact validation checks only built distributions, excluding build-directory metadata. ([#1614](https://github.com/max-sixty/tend/pull/1614))

- Workflow operations and CI helpers run through the installed, isolated `tend runtime` CLI. Runner setup has one owner, and instruction restoration uses the packaged Python runtime instead of staged shell assets. ([#1607](https://github.com/max-sixty/tend/pull/1607), [#1608](https://github.com/max-sixty/tend/pull/1608), [#1610](https://github.com/max-sixty/tend/pull/1610))

> _This was written by Codex on behalf of max-sixty_

## 0.3.19

### Improved

- CI report triagers can repair a cause directly or fan out independent causes into issues. Reports and recovery recognize either an issue or repair PR as the durable owner. ([#1601](https://github.com/max-sixty/tend/pull/1601))
- A blocker applies only to the work it prevents: triagers continue separable investigation and make independently useful, verified partial repairs while keeping unresolved work open. ([#1601](https://github.com/max-sixty/tend/pull/1601))

### Fixed

- New issues and PRs share one adaptive creation allowance enforced by the credential proxy. Exhaustion leaves reviews, existing repairs, comments and issue cleanup running; maintainer approval increases the allowance until UTC midnight. ([#1594](https://github.com/max-sixty/tend/pull/1594))
- Nightly cleanup can close a recovered creation-limit tracker once creation has resumed and blocked work is accounted for; a bot closing it grants no additional capacity. ([#1594](https://github.com/max-sixty/tend/pull/1594))

> _This was written by Codex on behalf of max-sixty_

## 0.3.18

### Improved

- CI reports link ordinary cause issues, so a long-running failure report can track causes beyond GitHub's sub-issue limit. Ownership searches include closed issues so recurring failures can reopen their existing cause. ([#1585](https://github.com/max-sixty/tend/pull/1585))
- Triage hands CI follow-up to the existing review and landing owner when automatic continuation is configured, freeing the issue worker for the next investigation. Configurations without that continuation retain triage's verification responsibility. ([#1586](https://github.com/max-sixty/tend/pull/1586))

### Fixed

- Report triage records the runs it diagnosed even when all causes already have owners, allowing the next session to identify new work. Already-recorded evidence produces no duplicate diagnosis. ([#1587](https://github.com/max-sixty/tend/pull/1587))

### Internal

- Outcome reviews follow CI reports' triage runs for diagnosis and cause issues. ([#1576](https://github.com/max-sixty/tend/pull/1576))

> _This was written by Codex on behalf of max-sixty_

## 0.3.17

### Improved

- The daily open-work sweep inspects all open issues, including bot-authored reports and unfinished investigations after successful turns. With working access, it queues the actionable backlog within existing rate and queue limits; one triage worker runs at a time and rechecks live repair ownership when it starts. Recovery needs no separate pending marker or one-issue-per-day limit. ([#1580](https://github.com/max-sixty/tend/pull/1580), [#1581](https://github.com/max-sixty/tend/pull/1581))
- Rate-limit preflight fetches activity counts in one GraphQL request, and CI triage reuses its issue and PR inventory when checking repair ownership. ([#1578](https://github.com/max-sixty/tend/pull/1578))
- The Claude harness defaults to Claude Code 2.1.310. ([#1564](https://github.com/max-sixty/tend/pull/1564))

### Fixed

- CI failure reports use the bot token, so opening or reopening a report starts ordinary issue triage without an explicit dispatch. Later failure comments add evidence for the daily sweep. Report and cause workers share the triage queue, and unfinished work remains discoverable through open issues. ([#1580](https://github.com/max-sixty/tend/pull/1580), [#1581](https://github.com/max-sixty/tend/pull/1581))

### Internal

- Update development, deployment and evaluation dependencies. ([#1552](https://github.com/max-sixty/tend/pull/1552), [#1555](https://github.com/max-sixty/tend/pull/1555), [#1562](https://github.com/max-sixty/tend/pull/1562), [#1567](https://github.com/max-sixty/tend/pull/1567), [#1568](https://github.com/max-sixty/tend/pull/1568))
- Scale behavioral evaluation requirements to uncertainty in the change. ([#1579](https://github.com/max-sixty/tend/pull/1579))

> _This was written by Codex on behalf of max-sixty_

## 0.3.16

### Improved

- CI failures on a watched branch now go through issues and triage, replacing `ci-fix` sessions. A new agentless `tend-ci-failures` workflow keeps one report issue per workflow, branch and event: a failed run opens or comments on it and dispatches triage, and a passing run closes it. Report triage files one `tend-ci-cause` sub-issue for each cause nothing already covers, and each cause issue gets its own triage run, which fixes it with a PR that closes it. Daily, review-runs re-dispatches open causes that have no PR and no active run. The issue burst limit skips `tend-ci-cause` issues; the PR burst and spike limits still count them. ([#1566](https://github.com/max-sixty/tend/pull/1566))
- **Config:** `workflows.ci-fix` is now `workflows.ci-failures`, keeping `branches`, `watched_workflows` and `enabled`. `tend init` refuses the old key with a message naming the new one, and removes the generated `tend-ci-fix.yaml`. The `ci-fix` skill is removed; put CI-specific instructions in the repo's `running-tend` overlay. ([#1566](https://github.com/max-sixty/tend/pull/1566))

> _This was written by Claude Code on behalf of max-sixty_

## 0.3.15

### Improved

- Notification and PR handling determines what remains from the request, conversation, and delivered changes. Closed threads and overlapping PRs can still carry outstanding work, and human replies on Tend health issues reach engagement verification. ([#1559](https://github.com/max-sixty/tend/pull/1559))
- Maintenance decisions use causal evidence, compatibility, and consequences rather than fixed file, recurrence, or PR-count gates. Independent repairs can proceed on separate topic branches. ([#1554](https://github.com/max-sixty/tend/pull/1554))
- Effort names pass through to the selected harness CLI, preserving their literal values in generated workflows and runner configuration. ([#1554](https://github.com/max-sixty/tend/pull/1554))
- The Claude harness defaults to Claude Code 2.1.302. ([#1553](https://github.com/max-sixty/tend/pull/1553))

### Fixed

- Rate-limit checks report failed, malformed, or incomplete reads instead of treating them as zero activity or missing trackers. Search queries scope counts to the bot, repository, creation window, and item type; approval closes across duplicate trackers count together, and pause notices show the calculation and link to the counted activity. ([#1559](https://github.com/max-sixty/tend/pull/1559), [#1560](https://github.com/max-sixty/tend/pull/1560))
- `tend check` gives fault-specific remedies for workflow drift, credential environment use, and external reusable workflows. ([#1554](https://github.com/max-sixty/tend/pull/1554))

### Internal

- Update mitmproxy to 12.3.0 and uv to 0.13.5. ([#1556](https://github.com/max-sixty/tend/pull/1556))
- Simplify Tend's own development guidance about skills and deterministic steps. ([#1551](https://github.com/max-sixty/tend/pull/1551))

> _This was written by Codex on behalf of max-sixty_

## 0.3.14

### Improved

- Under `merge: yolo` with `workflows.review.await_ci: false`, a review no longer waits for CI on a head the bot pushed. It records the head for landing and ends, and a new generated `tend-land` workflow, woken when a check on that commit completes, starts a short `merge-pr` session to land it once every check is green. A red check on a PR with no human author starts a `continue-pr` repair session, which now covers Dependabot and Renovate PRs. The new `max-sixty/tend/land@X.Y.Z` action runs the agentless check. ([#1544](https://github.com/max-sixty/tend/pull/1544))
- When a change turns a test red, the repair weighs the change's intent against the interface the test protects, prefers a fix that keeps both, and files an issue to the change's author when it reverts the change or gives up intent. ([#1546](https://github.com/max-sixty/tend/pull/1546))
- `tend-ci-fix` keys its concurrency group on the triggering run's event, so a pending scheduled failure is no longer replaced by the next push failure on the same branch. A push failure and a scheduled failure can now run concurrently. ([#1547](https://github.com/max-sixty/tend/pull/1547))

### Documentation

- The example config notes that a job exceeding its time limit ends cancelled and starts no `ci-fix` session, while a step exceeding its own `timeout-minutes` fails and is diagnosed. ([#1548](https://github.com/max-sixty/tend/pull/1548))

> _This was written by Claude Code on behalf of max-sixty_

## 0.3.13

### Improved

- When a check the PR didn't cause fails after a review approves, the review reads what the default branch shows before rerunning it, and weighs the rerun's cost (a full suite on a long CI) against whether a repeat could change the landing or the attribution. A failure the default branch shows on every recent run goes to `ci-fix` without a rerun; a race issue is filed only once a chosen rerun has been weighed. ([#1541](https://github.com/max-sixty/tend/pull/1541))

> _This was written by Claude Code on behalf of max-sixty_

## 0.3.12

### Improved

- `workflows.review.await_ci: false` ends a review once its own work is done instead of waiting for the reviewed commit's CI. The review acts on checks that have already finished: a failure the PR caused is analyzed and the approval dismissed, an unrelated one is routed without a rerun, and a settled green lands as before. Checks still running end the review and are named in its summary. Under `yolo`, a review still waits on a head the bot pushed, since it lands those. The default, `true`, keeps the wait. ([#1538](https://github.com/max-sixty/tend/pull/1538))
- An approved PR is landed by the review that approved it, through one merge action shared with continuation sessions, rather than deferred to later runs that skipped the already-reviewed head. Landing policy moves from `monitor-ci` into `merge-pr`. ([#1534](https://github.com/max-sixty/tend/pull/1534))
- `tend-ci-fix` starts only on failed runs. A cancelled run no longer replaces a failed run's pending trigger. ([#1535](https://github.com/max-sixty/tend/pull/1535))
- The Claude harness default moves to Claude Code 2.1.296. ([#1536](https://github.com/max-sixty/tend/pull/1536))

### Documentation

- The site describes Codex and the current security boundaries, including optional `yolo` merging. ([#1527](https://github.com/max-sixty/tend/pull/1527))

### Internal

- Executable dependency-recovery evals with case-owned setup. ([#1533](https://github.com/max-sixty/tend/pull/1533))
- Dependency and repo-local pin bumps. ([#1531](https://github.com/max-sixty/tend/pull/1531), [#1537](https://github.com/max-sixty/tend/pull/1537))

> _This was written by Claude Code on behalf of max-sixty_

## 0.3.11

### Fixed

- YOLO landing follows the repository's CI policy, including verified repairs with unrelated terminal failures where the repository permits them. The bot attempts an ordinary SHA-pinned merge and uses GitHub's API response as the merge verdict. Requester-access and triage guidance use the same merge authority. ([#1528](https://github.com/max-sixty/tend/pull/1528))
- `tend init` stops before writing workflows when the canonical repository owner lookup fails, preserving the fork guard. ([#1522](https://github.com/max-sixty/tend/pull/1522))

### Internal

- Add frozen YOLO landing evaluations and refresh eval dependencies. ([#1528](https://github.com/max-sixty/tend/pull/1528), [#1516](https://github.com/max-sixty/tend/pull/1516))
- Require general behavioral eval coverage for agent improvements. ([#1529](https://github.com/max-sixty/tend/pull/1529))

> _This was written by Codex on behalf of max-sixty_

## 0.3.10

### Improved

- When a review finds a check failing for reasons unrelated to the pull request, it reruns the failed jobs, waits for the result, and routes the failure. An infrastructure failure is named in the review summary. A failure the default branch also shows is left to `ci-fix`. A project test that fails on the pull request while the default branch passes it gets a tracking issue, opened or updated, which triage reproduces and fixes. ([#1518](https://github.com/max-sixty/tend/pull/1518))

### Internal

- The action runtime ships in the published `tend` package and runs through `tend runtime` commands. Actions install the candidate package from the frozen lock into separate runner and sandbox environments, replacing loose scripts and the runtime staging manifest. ([#1512](https://github.com/max-sixty/tend/pull/1512))
- Evals run as one Promptfoo provider per arm and are recorded for `promptfoo view`; the optional Claude harness's file permission now matches the Write tool. ([#1513](https://github.com/max-sixty/tend/pull/1513), [#1514](https://github.com/max-sixty/tend/pull/1514), [#1515](https://github.com/max-sixty/tend/pull/1515))

> _This was written by Claude Code on behalf of max-sixty_

## 0.3.9

### Improved

- `tend check` verifies that public repositories have an active Actions event policy allowing generated `pull_request_target` workflows before GitHub enforces its default restriction on November 2, 2026. An administrator running `tend check --fix` can create policies scoped to exact workflow paths and their declared events; existing restrictions remain subject to their owner's review. ([#1509](https://github.com/max-sixty/tend/pull/1509))

### Documentation

- The security model and installer clarify that every process in Tend's sandbox shares brokered GitHub access as the bot without receiving its PAT. Installation guidance describes the current credential flow and identifies hosted subscription refresh as the default; pinned startup configuration is distinguished from resistance to prompt injection. ([#1507](https://github.com/max-sixty/tend/pull/1507), [#1509](https://github.com/max-sixty/tend/pull/1509))

### Internal

- Package publication requires a successful authenticated Codex smoke on the exact release commit, verifying the candidate CLI and default model with subscription authentication before tagging. ([#1508](https://github.com/max-sixty/tend/pull/1508))

> _This was written by Codex on behalf of max-sixty_

## 0.3.8

### Improved

- The Claude harness pins Claude Code 2.1.289, and uv installation pins 0.12.23 with verified archive checksums. ([#1499](https://github.com/max-sixty/tend/pull/1499), [#1500](https://github.com/max-sixty/tend/pull/1500))
- Code review requires a concrete operational or maintenance consequence, or an applicable project rule, for structure and organization findings. ([#1501](https://github.com/max-sixty/tend/pull/1501))

### Fixed

- Codex pins CLI 0.160.0, enabling the default `gpt-6.1-sol` model with ChatGPT subscription authentication. Nightly upgrades retain a Codex model pin unless a live request succeeds with the candidate action's CLI and the consumer's authentication mode. ([#1504](https://github.com/max-sixty/tend/pull/1504), [#1506](https://github.com/max-sixty/tend/pull/1506))

### Internal

- Refresh site, Worker, and pre-commit dependency pins. ([#1498](https://github.com/max-sixty/tend/pull/1498))
- Historical evaluations include notification-cutoff and credential-policy investigations, paired corrected controls, and checks that read-only trajectories leave the repository unchanged. ([#1501](https://github.com/max-sixty/tend/pull/1501))

> _This was written by Codex on behalf of max-sixty_

## 0.3.7

### Improved

- Codex defaults to `gpt-6.1-sol`; explicit model settings continue to override the default. ([#1487](https://github.com/max-sixty/tend/pull/1487))
- Public repositories can opt into experimental Codex Gist-backed memory with `memory_gist: true`. Repository notes are restored before the task and the agent's updates are saved afterward, sharing Claude's repository binding, signed baseline, and conflict checks. Synchronization failures remain warnings. ([#1494](https://github.com/max-sixty/tend/pull/1494))
- The Claude harness pins Claude Code 2.1.288, and uv installation pins 0.12.22 with verified archive checksums. ([#1491](https://github.com/max-sixty/tend/pull/1491), [#1492](https://github.com/max-sixty/tend/pull/1492))

- Consumer setup tools retain their PATH precedence in both harnesses. The credential proxy installs its locked dependencies independently of consumer uv controls. ([#1495](https://github.com/max-sixty/tend/pull/1495))

### Documentation

- Subscription authentication guidance describes the configured hosted or external refresh owner. ([#1489](https://github.com/max-sixty/tend/pull/1489))

### Internal

- Historical regression evaluations run fresh Codex decisions and repository trajectories from pinned evidence. ([#1493](https://github.com/max-sixty/tend/pull/1493))
- Refresh development tooling and Worker dependency pins. ([#1490](https://github.com/max-sixty/tend/pull/1490))

> _This was written by Codex on behalf of max-sixty_

## 0.3.6

### Improved

- Codex defaults to `gpt-6-sol`. ([#1454](https://github.com/max-sixty/tend/pull/1454))
- Triage can implement concrete feature requests when repository evidence settles the behavior and a maintainer is reasonably likely to merge the result. ([#1471](https://github.com/max-sixty/tend/pull/1471))
- Bot PR repairs resume from the live PR's remaining findings and checks. Nightly checks open PRs before surveying files. ([#1479](https://github.com/max-sixty/tend/pull/1479), [#1462](https://github.com/max-sixty/tend/pull/1462))
- `codex.auth_refresh: false` selects externally managed subscription refresh and omits Tend's refresh workflow. `tend check` expects externally published `CODEX_AUTH_JSON` and rejects retained hosted refresh secrets. Hosted refresh remains the default; `workflows.codex-auth-refresh.enabled` and its boolean shorthand are replaced by `codex.auth_refresh`. ([#1485](https://github.com/max-sixty/tend/pull/1485))

### Fixed

- Organization-secret checks use the repository-scoped API instead of requiring organization-wide secret administration permissions. ([#1482](https://github.com/max-sixty/tend/pull/1482))
- Run listings identify candidates for investigation, and CI-fix reads the current diagnostic before attributing a recurrence. Nightly selects the newest successful run observed across several listing URLs. ([#1402](https://github.com/max-sixty/tend/pull/1402), [#1478](https://github.com/max-sixty/tend/pull/1478), [#1468](https://github.com/max-sixty/tend/pull/1468))
- CI polling stops for jobs awaiting environment approval and reports their checks as unverified. ([#1473](https://github.com/max-sixty/tend/pull/1473), [#1475](https://github.com/max-sixty/tend/pull/1475))
- Sandbox lifecycle failures and Claude's quoted errors can emit GitHub Actions annotations. ([#1453](https://github.com/max-sixty/tend/pull/1453), [#1467](https://github.com/max-sixty/tend/pull/1467))
- Token reports include Codex runs, separating cached input from other input consistently across both harnesses and marking unavailable Codex cost explicitly. ([#1455](https://github.com/max-sixty/tend/pull/1455))
- Workflow `enabled` values and boolean shorthand must be `true` or `false`; strings such as `no` and null values fail validation. ([#1465](https://github.com/max-sixty/tend/pull/1465))
- Third-party actions use immutable commit refs, and uv installation verifies pinned archive checksums. The harness actions no longer accept `uv_version`. ([#1463](https://github.com/max-sixty/tend/pull/1463))

### Documentation

- Installation checks consistently target the selected repository and distinguish staged yolo setup from restricted-mode checks. Codex refresh-token setup names the full owner/repository to select on GitHub. ([#1476](https://github.com/max-sixty/tend/pull/1476), [#1484](https://github.com/max-sixty/tend/pull/1484))
- Draft follow-up reviews avoid repeating their review scope. ([#1481](https://github.com/max-sixty/tend/pull/1481))

### Internal

- Historical drafting regression evaluations run through Promptfoo. ([#1474](https://github.com/max-sixty/tend/pull/1474), [#1480](https://github.com/max-sixty/tend/pull/1480))
- Tend's own workflows use Codex, with nightly maintenance checking its model selection. ([#1397](https://github.com/max-sixty/tend/pull/1397), [#1483](https://github.com/max-sixty/tend/pull/1483))

> _This was written by Codex on behalf of max-sixty_

## 0.3.5

### Improved

- **The CI poll waits for checks to settle instead of giving up after 9 minutes.** `poll_pr_checks.py` has no time limit: it returns when every check settles, when checks still pend and the PR head moves off the pinned commit (exit 3, unverified), or when no check registers within 5 minutes. Claude runs raise `BASH_MAX_TIMEOUT_MS` and Codex runs raise `background_terminal_max_timeout` to the job's timeout, so one poll can outlast a slow CI. `rerun_failed_jobs.py` waits for its jobs the same way. ([#1448](https://github.com/max-sixty/tend/pull/1448), [#1450](https://github.com/max-sixty/tend/pull/1450))
- A repo's overlay can name advisory checks for the poll to leave out, passed as `--skip '<check name>'`; the approval check honours the same skips. By default every check gates. ([#1450](https://github.com/max-sixty/tend/pull/1450))
- Dedup lookups in ci-fix, triage, review-runs and review-reviewers search by keyword rather than scanning the newest 200 issues or PRs, and nightly reviews commits since the last successful nightly rather than the last 24 hours. ([#1448](https://github.com/max-sixty/tend/pull/1448))
- The code-review pass ranks findings by a severity bar rather than a count cap. Nightly's issue sweep rotates through every open issue across seven nights, checking the bot's own issues every night. ([#1450](https://github.com/max-sixty/tend/pull/1450))
- The credential proxy installs mitmproxy and its dependencies from Tend's `uv.lock` rather than resolving them from PyPI in each job. ([#1458](https://github.com/max-sixty/tend/pull/1458))

### Fixed

- Marking a notification read after a run reads every page of the repository's notifications; it previously read only the first 50 threads of the bot's whole inbox. ([#1457](https://github.com/max-sixty/tend/pull/1457))
- Relayed `tend-mention` runs are named for their PR, so the notifications poll sees them as owning the thread. ([#1450](https://github.com/max-sixty/tend/pull/1450))
- A paused repository (`TEND_ENABLED` false) no longer starts `tend-mention-relay` runs. ([#1452](https://github.com/max-sixty/tend/pull/1452))
- A bot-authored PR's review applies its own findings rather than only commenting. ([#1433](https://github.com/max-sixty/tend/pull/1433))
- Paginated reads that stopped at the first page now read every page: review threads in `bot_review_state.py`, a rerun's jobs, `token_report`'s workflow list, and review-reviewers' PR reviews. Weekly matches dependency PRs by the `app/dependabot` and `app/renovate` logins `gh` reports. ([#1448](https://github.com/max-sixty/tend/pull/1448), [#1442](https://github.com/max-sixty/tend/pull/1442), [#1435](https://github.com/max-sixty/tend/pull/1435), [#1441](https://github.com/max-sixty/tend/pull/1441), [#1457](https://github.com/max-sixty/tend/pull/1457))
- `list_recent_runs.py` no longer widens its window from a stale cached run listing. ([#1444](https://github.com/max-sixty/tend/pull/1444))
- ci-fix's tracker recurrence comments lead with what changed since the last one. ([#1446](https://github.com/max-sixty/tend/pull/1446))

### Internal

- Scripts use `gh api --paginate --slurp`, GraphQL `--paginate`, `codex plugin add --json` and `git diff -I` in place of hand-written equivalents; the CODEOWNERS preflight is one GraphQL query. ([#1457](https://github.com/max-sixty/tend/pull/1457))
- The installer relies on Claude Code's native `AGENTS.md` loading. Claude Code 2.1.283 and Codex 0.157.1 are pinned. ([#1434](https://github.com/max-sixty/tend/pull/1434), [#1438](https://github.com/max-sixty/tend/pull/1438), [#1439](https://github.com/max-sixty/tend/pull/1439))

## 0.3.4

### Fixed

- Codex subscription setup names each refresh PAT for its target repository and checks environment write access before replacing the saved secret. The installer directs users to select that repository and confirm Environments: Read and write; setup also works when the shell forces colored `gh` output. ([#1421](https://github.com/max-sixty/tend/pull/1421), [#1424](https://github.com/max-sixty/tend/pull/1424))
- Feature-request triage replies lead with the related behavior and remaining decision rather than repeating that the requested capability is absent. ([#1423](https://github.com/max-sixty/tend/pull/1423))
- Tend marks a PR review notification read after answering a relayed review, avoiding a redundant notification-poll session. ([#1425](https://github.com/max-sixty/tend/pull/1425))

## 0.3.3

### Improved

- **Codex subscription refresh credentials have a separate environment from agent jobs.** The refresh job reads and rotates the full login in a default-branch-only environment, then publishes access-only auth to `tend`. Provisioning and `tend check` verify the split and detect incomplete or misplaced secrets. Existing subscription installs must re-run install-tend's subscription provisioning and remove `CODEX_REFRESH_AUTH_JSON` and `CODEX_REFRESH_PAT` from `tend`; until then, the weekly refresh and `tend check` fail. ([#1418](https://github.com/max-sixty/tend/pull/1418))
- Control-plane CODEOWNERS may name multiple independent users per path; checks and preflight verify each owner's access. ([#1413](https://github.com/max-sixty/tend/pull/1413))

### Fixed

- `poll_pr_checks.py` ends with a standalone verdict line so callers can read its result reliably. ([#1417](https://github.com/max-sixty/tend/pull/1417))

### Documentation

- The security model describes exact-workflow verification as a yolo-only gate and clarifies control-plane CODEOWNERS setup. ([#1412](https://github.com/max-sixty/tend/pull/1412), [#1415](https://github.com/max-sixty/tend/pull/1415))

### Internal

- Tend CI skills declare their required companion skills at their entry points. ([#1414](https://github.com/max-sixty/tend/pull/1414))

## 0.3.2

### Improved

- **Yolo mode permits runner-side `setup:` as a trial.** Setup runs on the default or PR base tree, and generated yolo checkouts do not persist the bot token in Git configuration. Action-based setup and workflow or job overrides remain disallowed. ([#1407](https://github.com/max-sixty/tend/pull/1407))
- **The default merge policy is now named `restricted`.** Configs that omit `merge:` keep the same policy; explicit `merge: maintainer` must change to `merge: restricted` or validation fails. Both harnesses and the runtime preflight use the new name. ([#1408](https://github.com/max-sixty/tend/pull/1408))

### Fixed

- **Yolo setup and checks handle the transition from restricted mode.** `tend check --fix` can activate yolo when a credential environment admits the default branch, and workflow verification reports an unknown result when the canonical owner cannot be resolved. Review guidance also checks the PR state and head before merging. ([#1398](https://github.com/max-sixty/tend/pull/1398), [#1396](https://github.com/max-sixty/tend/pull/1396), [#1394](https://github.com/max-sixty/tend/pull/1394))
- The nightly check uses the Tend version stamped into this repository's workflows, so a newer release's checks wait for workflow regeneration. ([#1406](https://github.com/max-sixty/tend/pull/1406))

### Documentation

- Tend's repository instructions now live in `AGENTS.md`, and the installer documents a separate Codex refresh-token chain for each repository. ([#1400](https://github.com/max-sixty/tend/pull/1400), [#1404](https://github.com/max-sixty/tend/pull/1404))
- The yolo example lists agent instructions among paths requiring control-plane approval. ([#1399](https://github.com/max-sixty/tend/pull/1399))

## 0.3.1

### Improved

- **Yolo permits generic deployment credentials on the default branch without a reviewer for each ordinary deployment.** Tend continues to require admin-gated tags and a reviewer for workflows whose event payload the bot can steer; its operational credentials retain their separate checks. ([#1390](https://github.com/max-sixty/tend/pull/1390))
- **Installer guidance now walks through credential rotation as an operational procedure.** It preserves the active auth mode, verifies a replacement bot token before writing it, directs revocation of the old token at its issuer, and reports incomplete rotation when revocation cannot be verified. ([#1385](https://github.com/max-sixty/tend/pull/1385))

### Documentation

- The Worker setup documents its scoped deployment token. ([#1386](https://github.com/max-sixty/tend/pull/1386))

### Internal

- The Claude and Codex harnesses use Claude Code 2.1.280 and Codex 0.156.0. ([#1387](https://github.com/max-sixty/tend/pull/1387), [#1388](https://github.com/max-sixty/tend/pull/1388))

## 0.3.0

### Improved

- **New opt-in `merge: yolo` mode lets the bot merge ordinary pull requests without maintainer approval.** The bot gets a pull-request-only bypass on the default branch and merges through the pull-request API pinned to the head SHA it verified, after `/tend-ci-runner:monitor-ci` reports green; it never enables auto-merge or pushes the branch directly. Changes to `.github/**`, `.config/tend.yaml`, CODEOWNERS, and agent instruction files still need fresh approval from `control_plane_owner`, through a CODEOWNERS block `init` maintains and a ruleset the bot cannot bypass. Yolo refuses runner-side `setup:` and workflow or job overrides, and preflight refuses to run unless the rulesets and CODEOWNERS block match exactly; `tend check` also verifies the generated workflows. `merge: maintainer` stays the default and keeps its current behavior. ([#1172](https://github.com/max-sixty/tend/pull/1172))

### Fixed

- **`tend check` requires the merge ruleset to restrict creation and deletion of protected branches, not only updates**, so the bot cannot delete and recreate one. `--fix` keeps the ruleset's existing target patterns and exclusions when it repairs it. Credential-environment auditing compares environment names case-insensitively and no longer treats a ref-qualified reusable workflow as the current tree's copy, and `setup:` rejects `with:` on a `run` step. An installation that passed 0.2.15's check may fail until `tend check --fix` runs. ([#1382](https://github.com/max-sixty/tend/pull/1382))
- **`tend-install-test`'s drift check catches generator output the PR never committed**: a newly emitted workflow, `.github/actionlint.yaml`, and changes under `.config/`, as well as a workflow the regeneration removes. ([#1381](https://github.com/max-sixty/tend/pull/1381))
- **The CI poll's settle loop shares one sleep budget between polling and confirmation**, capping its sleeps at 570 seconds where checks that keep registering could previously add up to 810. A poll that hits the command timeout counts as unverified, not green. ([#1376](https://github.com/max-sixty/tend/pull/1376))
- **`review-runs` sees every run in its window on a busy repo.** `list_recent_runs.py` fetches up to the Actions pagination ceiling instead of 200 runs per workflow, correction rows keep their author's login, and the skill reads its evidence windows from files rather than a truncated tool result. ([#1377](https://github.com/max-sixty/tend/pull/1377), [#1374](https://github.com/max-sixty/tend/pull/1374), [#1373](https://github.com/max-sixty/tend/pull/1373))
- **A claim about what a past PR proposed is read from its diff**, not its thread, and a truncated read verifies only the part it read. `/tend-ci-runner:open-pr`'s prior-rejection recipe fetches the diff, and `run-tend` points to `/tend-ci-runner:ground-claims` whenever a session is about to state a claim. ([#1379](https://github.com/max-sixty/tend/pull/1379), [#1351](https://github.com/max-sixty/tend/pull/1351))

### Internal

- The Codex harness installs `@openai/codex` 0.155.1. ([#1342](https://github.com/max-sixty/tend/pull/1342))

## 0.2.15

### Improved

- **A follow-up review focuses on what was pushed since the bot's last review**, with the whole PR's diff and the earlier reviews in view. The incremental file carries each new commit's patch and lists the PR's merges from the base branch, and the `code-review` second pass works through it with the PR's diff as context, so code an earlier review covered isn't audited line by line again. A force-push or `ready_for_review` still gets a full review, and a draft-mode review no longer serves as the base for an incremental once the PR is ready. ([#1368](https://github.com/max-sixty/tend/pull/1368))
- **On a PR with no human author, the bar for another fix round rises with each round.** One adjustment is often fine; after a couple, only a problem that would do harm if the PR merged as it stands earns a push, and other findings go in the review. ([#1366](https://github.com/max-sixty/tend/pull/1366))

### Fixed

- **The merge check requires a restrict-updates ruleset the bot cannot bypass.** Branch protection that only requires reviews no longer passes the preflight or `tend check`, since the bot holds write and its own approval counts on a PR someone else opened. The preflight aborts when the branch's rules listing reads cleanly and has no such ruleset, and falls back to requiring that the branch is protected only when GitHub won't answer. `tend check --fix` creates the ruleset for a reviews-only branch, and replaces an existing "Merge access" or "Tag operations" ruleset instead of failing on GitHub's duplicate-name error. ([#1367](https://github.com/max-sixty/tend/pull/1367))
- **`AGENTS.override.md` is restored to the base version on a PR**, at any depth, alongside `AGENTS.md`. Codex reads it in place of `AGENTS.md`. ([#1367](https://github.com/max-sixty/tend/pull/1367))
- **Mention measures its queue delay before checkout and `setup:`**, so a slow setup no longer counts as time spent queued. ([#1365](https://github.com/max-sixty/tend/pull/1365))
- **A review body opens with its first finding.** The Submit step says GitHub labels a review approved or commented above its body, so the body doesn't restate it. ([#1362](https://github.com/max-sixty/tend/pull/1362))

### Documentation

- **The README, the site, and `docs/security-model.md` state the two guarantees the security model rests on**: a hijacked session can't land code (the ruleset), and can't take the bot's credentials past the end of the run (the sandbox, the proxy, and the environment gate). `docs/security-model.md` names the exfiltration channels that remain during a run. ([#1367](https://github.com/max-sixty/tend/pull/1367))

### Internal

- Generated workflows use `astral-sh/setup-uv@v10.2.0`. ([#1359](https://github.com/max-sixty/tend/pull/1359), [#1360](https://github.com/max-sixty/tend/pull/1360))

## 0.2.14

### Improved

- **The agent runs in the job's own checkout and home again, through a copy-on-write view**, as 0.2.12 introduced and 0.2.13 reverted. What `setup:` prepares — a toolchain, a warm cache, a generated file — is there for the agent at the path `setup:` left it, and nothing the agent writes reaches the runner's disk or a later step. The checkout no longer carries the sandbox's write-protection stubs that failed `git add -A` under 0.2.12, and the agent starts in a repository without `.claude/`. Anything `setup:` leaves readable in the runner's home, exports to `$GITHUB_ENV`, or sets in job-level `env:` is readable by the agent, and so by a pull request's own code: log in only in steps tend does not run. A self-hosted runner whose work folder is outside the runner account's home fails in the "Set up credential-isolation sandbox" step, naming both paths. ([#1346](https://github.com/max-sixty/tend/pull/1346))
- **`sandbox_setup:`, `sandbox_path:`, and `sandbox_env:` are deprecated, and `init` migrates them**, since the agent now runs with the job's own PATH and environment. `init` warns, and turns each key into one `setup:` step after the consumer's own: `sandbox_env` values sit in that step's `env:`, where an expression still evaluates, and are exported to `$GITHUB_ENV`; `sandbox_path` entries become `$GITHUB_PATH` lines that keep their order; and `sandbox_setup`'s commands share one bash step. A migrated command no longer has tend's `uv` on PATH, so one that calls `uv` needs `astral-sh/setup-uv` earlier in `setup:`. The actions' `sandbox_env` input is removed, and a later release will refuse all three keys. ([#1346](https://github.com/max-sixty/tend/pull/1346), [#1355](https://github.com/max-sixty/tend/pull/1355))
- **The agent's sandbox is a hardened systemd unit instead of Anthropic Sandbox Runtime.** Jobs no longer install the sandbox runtime, bubblewrap, socat, or ripgrep, or toggle AppArmor's user-namespace restriction. The unit runs as the non-sudo sandbox user in a private network namespace whose only route is the proxy on loopback, with private `/tmp`, `/dev/shm`, and `/dev`, other users' processes hidden, and `AF_UNIX` sockets still refused. It also refuses new namespaces, so a tool that builds its own sandbox from one (bubblewrap, a rootless container runtime, Chromium's sandbox) cannot start. `ALL_PROXY` and `GRPC_PROXY` are no longer set; `rg` is whatever the runner image or the harness provides, so a consumer whose instructions call it installs it in `setup:`; and masked runner files fail with "permission denied" rather than reading as empty. The `sandbox_runtime_version` action input is removed. Requires kernel 5.19, util-linux 2.39, and systemd 247, which `ubuntu-24.04` has. ([#1354](https://github.com/max-sixty/tend/pull/1354))
- **`/tend-ci-runner:open-pr` reserves a closing keyword for a PR that settles the whole report.** A PR that settles part of one writes `Refs #N` and names what it leaves, in the body and the commit message alike, and `triage` no longer ends every fix with `Closes #N`. ([#1353](https://github.com/max-sixty/tend/pull/1353))

### Fixed

- **The sandbox reap waits for the killed sandbox user's processes to exit**, re-issuing the kill until `pgrep` finds none or 10 s pass. It sampled once right after the kill, so a process still tearing down failed the job with `sandbox UID still owns a live process after reap`. ([#1352](https://github.com/max-sixty/tend/pull/1352))
- **`list_recent_runs.py` warns when a run in the census was re-run**, naming each one. A run's conclusion is its latest attempt's, so a failure cleared by a re-run left no row and `review-runs` reported fewer failures than the window had. ([#1337](https://github.com/max-sixty/tend/pull/1337))
- **Generated workflows no longer fold long YAML values across lines.** A long `if:` or `env:` expression stays on one line with no trailing space, and a workflow override no longer adds line breaks to mention's prompt. ([#1355](https://github.com/max-sixty/tend/pull/1355))

### Documentation

- **`docs/security-model.md` records the claude.ai account surface** — skills, plugins, and MCP connectors synced from the bot's account — and the three session settings that refuse it. Its agent-execution-boundary section describes the systemd unit. ([#1349](https://github.com/max-sixty/tend/pull/1349), [#1354](https://github.com/max-sixty/tend/pull/1354))

### Internal

- `test-sandbox` asserts from inside the unit that DNS is unreachable, other users' processes are hidden, `unshare --user` fails, and `/dev/shm` is private, and afterwards that no `tend-*` unit or view mount remains. ([#1354](https://github.com/max-sixty/tend/pull/1354))

## 0.2.13

### Fixed

- **The copy-on-write view from 0.2.12 is reverted, so the agent again works in a disposable clone of the event's tree with its own home, as in 0.2.11.** Under 0.2.12 the sandbox's write protections appeared as `/dev/null` entries in the checkout the agent commits from, so `git add -A` failed in every session, and the experimental memory-gist save failed on every run. The rest of 0.2.12's entry reverts with it. What `setup:` prepares is no longer visible to the agent, so dependency setup moved from `sandbox_setup:` to `setup:` for 0.2.12 needs to move back. `sandbox_env:` values reach the sandbox on `sudo`'s command line again rather than in a `0600` file, and `init` no longer rejects `GITHUB_*` names or `CLAUDE_CONFIG_DIR` in `sandbox_env:`. ([#1339](https://github.com/max-sixty/tend/pull/1339))

## 0.2.12

### Improved

- **The agent runs in the job's own checkout and home, through a copy-on-write view.** What `setup:` prepares — a toolchain, a warm cache, a generated file — is there for the agent at the path `setup:` left it, so `sandbox_setup:` no longer has to rebuild it; `sandbox_setup:` still runs against the event's tree. The agent writes wherever the runner could, and nothing it writes reaches the runner's disk or a later step. Anything `setup:` leaves readable in the runner's home, exports to `$GITHUB_ENV`, or sets in job-level `env:` is now readable by the agent, and so by a pull request's own code: log in only in steps tend does not run. The environment crosses into the sandbox in a `0600` file rather than on `sudo`'s command line, and `sandbox_env` refuses `GITHUB_*` keys and `CLAUDE_CONFIG_DIR` at `init`. Requires kernel 5.19 and util-linux 2.39, which `ubuntu-24.04` has. ([#1333](https://github.com/max-sixty/tend/pull/1333), [#1334](https://github.com/max-sixty/tend/pull/1334))
- **`/tmp` is writable inside the sandbox**, as scratch private to the run, so a tool that hard-codes a `/tmp` path (NuGet's build mutex, zsh's `TMPPREFIX`) needs no override. The `TMPPREFIX` reserved `sandbox_env` key is gone with the override it protected. ([#1324](https://github.com/max-sixty/tend/pull/1324))
- **CI sessions ignore the bot's claude.ai account.** The session's `.claude/settings.local.json` turns off claude.ai skill and plugin sync and claude.ai MCP connectors, so skills, plugins, or connectors enabled on the bot's account don't load into sessions that push and post as the bot. ([#1328](https://github.com/max-sixty/tend/pull/1328))
- **`review-runs` finds a workflow wedged behind a run parked in GitHub's `waiting` state**, which holds its concurrency group without ever concluding, and cancels it once `pending_deployments` shows nothing will release it. ([#1320](https://github.com/max-sixty/tend/pull/1320))
- **`ground-claims` reads a past run's code at that run's commit** through the contents API, so a diagnosis of an old failure cites what the run executed rather than the current default branch. ([#1319](https://github.com/max-sixty/tend/pull/1319))

### Fixed

- **The sandbox launch retries a transient bridge-socket failure**, up to three attempts. SRT gives socat 600 ms to bind its bridge sockets, and a slow runner lost the whole job before the agent started. ([#1327](https://github.com/max-sixty/tend/pull/1327))
- **`poll_pr_checks.py` reports a cancelled or stale gating check as unverified (exit 2), not green.** Green is now the allowlist `SUCCESS`, `NEUTRAL`, `SKIPPED`; `approval` names any check it approves over without a verdict. ([#1323](https://github.com/max-sixty/tend/pull/1323))
- **`run-tend` lists `.agents/` among the instruction paths restored to the base version on a PR**, and says a relayed review event restores them too. ([#1311](https://github.com/max-sixty/tend/pull/1311))

### Documentation

- **`tend.example.yaml` documents two sandbox properties**: `AF_UNIX` sockets are refused, which silently fails a multi-process build like MSBuild's; and a `sandbox_env` value is readable by a pull request's own code, with an expression that withholds it from the events that run one. ([#1313](https://github.com/max-sixty/tend/pull/1313), [#1321](https://github.com/max-sixty/tend/pull/1321))
- **The README says how the generated workflows behave in a fork**: scheduled runs appear in the fork's Actions tab but skip every job. ([#1310](https://github.com/max-sixty/tend/pull/1310))

### Internal

- Claude Code moves to 2.1.278 and `uv` to 0.12.17. ([#1330](https://github.com/max-sixty/tend/pull/1330), [#1331](https://github.com/max-sixty/tend/pull/1331))
- `test-sandbox` drives the copy-on-write view on a hosted runner and asserts its bounds: a job-only variable stays out of `sudo`'s journal, a host `/tmp/claude` is never written, and a root-owned directory stays unwritable. ([#1333](https://github.com/max-sixty/tend/pull/1333), [#1334](https://github.com/max-sixty/tend/pull/1334))

## 0.2.11

### Improved

- **The twelve cross-cutting `references/` files are skills of their own**, and `running-in-ci` is now `run-tend`. `references/posting.md` is `/tend-ci-runner:post-to-github`, `references/pushing.md` is `/tend-ci-runner:push-commits`, and so on for `respond-on-thread`, `open-pr`, `monitor-ci`, `ground-claims`, `check-requester-access`, `dismiss-approval`, `act-in-other-repos`, `read-session-logs`, `propose-instructions`, and `fix-a-bug`; the skill listing every session already holds is the index, and `nightly`, `weekly`, `notifications`, and `ci-fix` cite each skill at the step that takes the action. `review`'s four references stay references — every skill whose steps reach them can be named, `weekly` and `review-runs` among them. ([#1305](https://github.com/max-sixty/tend/pull/1305), [#1306](https://github.com/max-sixty/tend/pull/1306))
- **`model:` accepts any name the harness CLI accepts**, so a consumer can pin an exact id (`claude-opus-5`) rather than an alias that moves when a new model is promoted behind it. Neither harness is enumerated in the generator now; `claude` and `codex exec` judge the name, and a typo fails the job with the bad value named rather than failing `init`. ([#1294](https://github.com/max-sixty/tend/pull/1294))
- **`install-tend` hands the Claude OAuth mint to the user** — two commands in their own terminal, with `gh secret set` run by them so the token never leaves it, or pasted back for the agent to set. The pty wrapper that drove `claude setup-token` and its tests are deleted. ([#1295](https://github.com/max-sixty/tend/pull/1295))
- **The sandbox boundary's Ubuntu and npm packages resolve as of one recorded instant.** apt reads `snapshot.ubuntu.com` and installs bubblewrap, socat, and ripgrep by exact version; npm gets `--before` the same instant, which freezes the Sandbox Runtime dependency tree that builds the bwrap argv and terminates the agent's TLS. The weekly refresh resolves every architecture and stops on a divergence rather than writing a pin that installs on one. ([#1289](https://github.com/max-sixty/tend/pull/1289), [#1291](https://github.com/max-sixty/tend/pull/1291))
- **`tend-mention` no longer wakes on a third-party review bot's approval.** An approval with no inline comments is terminal when its author is a `Bot`, whatever its body says; a `COMMENTED` review from the same bot still runs, since only a reader can tell a real finding from a template. ([#1292](https://github.com/max-sixty/tend/pull/1292))
- **The `tend-outage` tracker names a stale action pin as a remedy** when the workflow that failed pins a release behind tend's newest, and says to run `uvx tend@latest init`. A boot-path failure takes out the regeneration that would pick up its fix, so the tracker is the only artifact a consumer gets in that window. ([#1288](https://github.com/max-sixty/tend/pull/1288))
- **Shipped instructions carry mechanics rather than tend's own calls**, after a survey of every file that reaches a consumer's repo: `review` no longer objects to compatibility layers on a published library's behalf, `nightly`'s checklist no longer applies tend's placement rules to a consumer's instruction files, and the escalation ladder offers a CI job rather than adding one. The autonomy and skill-loading directives move from Python constants into `shared/system-prompt.md`, which reaches both harnesses — so Codex sessions get the autonomy directive for the first time. ([#1284](https://github.com/max-sixty/tend/pull/1284), [#1280](https://github.com/max-sixty/tend/pull/1280), [#1287](https://github.com/max-sixty/tend/pull/1287))

### Fixed

- **`tend check` verifies release immutability without repository admin.** `GET /repos/{repo}/immutable-releases` is admin-only, so the check reported `SKIP` in every scheduled run whether the setting was on or off — which also made the nightly's "every line PASS, close the drift issue" branch unreachable in every consumer. It now reads the `immutable` flag on the most recently published release when the settings endpoint 404s. ([#1290](https://github.com/max-sixty/tend/pull/1290))
- **`review-runs` reads outage trackers a maintainer closed**, not just open ones, since the live scan cannot distinguish a PR whose review died in the outage from one the maintainer merged without waiting. Trackers still open at the end of the drain are closed; one someone else closed stays closed. ([#1299](https://github.com/max-sixty/tend/pull/1299))
- **`token_report.py` admits a run on when it finished, not when it was created**, matching the census window. A run that started before the window's anchor and finished inside it was priced by neither sweep, and those runs are by construction the longest ones — so the published spend was short by exactly the sessions the figure exists to surface. ([#1301](https://github.com/max-sixty/tend/pull/1301))
- **`list_recent_runs.py` asks for 200 workflows and warns on hitting the limit.** `gh workflow list` fetches 50 and says nothing when it truncates, so on a large repo a `tend-*` workflow could fall outside the listing and its runs read as a quiet window rather than an incomplete one. ([#1293](https://github.com/max-sixty/tend/pull/1293))
- **The worktree recipes in `review-runs` and `propose-instructions` keep their `cd`s inside subshells**, so removing the worktree no longer leaves the session standing in a deleted directory with no working directory for the steps after it. ([#1297](https://github.com/max-sixty/tend/pull/1297))
- **`triage` ends the run on a bot-maintained evidence tracker without commenting** — an issue whose body says **Do not close manually** and which later runs append to carries no report. ([#1303](https://github.com/max-sixty/tend/pull/1303))

### Internal

- The CI suite runs every six hours as well as on push and PR. `test-sandbox` installs bubblewrap from the live Ubuntu archive, so it is the check that catches an archive update changing the sandbox boundary — and every other watch that would notice boots an agent inside that same sandbox. ([#1282](https://github.com/max-sixty/tend/pull/1282))

## 0.2.10

### Fixed

- **The disposable agent workspace's container directory is `0o755` rather than `0o711`.** bubblewrap's CVE-2026-87766 fix (`0.9.0-1ubuntu0.2` on noble, `0.12.0` upstream) opens each component of a bind destination with `O_DIRECTORY` where it used to stat it, so an intermediate directory needs read permission and not just search. From the afternoon of 2026-09-17, when the Ubuntu archive began serving the update, every session on every consumer died at sandbox launch with `bwrap: Can't mkdir parents for /tmp/tend-agent-workspace-*/checkout: Permission denied`. ([#1277](https://github.com/max-sixty/tend/pull/1277))
- **The bot-PR conflict gate in `tend-notifications` counts only a settled `CONFLICTING`.** GitHub computes `mergeable` lazily, so a recently pushed PR reads `UNKNOWN`; the gate read that as a conflict and booted an agent session after every merge into the default branch. ([#1276](https://github.com/max-sixty/tend/pull/1276))
- **An abandoned workflow run no longer counts as a subject's owner**, so the notifications poll stops deferring to a dedicated run that will never act on it. ([#1264](https://github.com/max-sixty/tend/pull/1264))
- **`enrich_tend_outage_issues` skips a run with no failed attempt** instead of enriching it as "No failure details could be extracted". ([#1248](https://github.com/max-sixty/tend/pull/1248))

### Improved

- **The sandbox seeds the agent's Git commit identity before the turn starts**, so the bundled skills no longer ask a session to configure `user.name` and `user.email` for itself. ([#1252](https://github.com/max-sixty/tend/pull/1252))
- **Guidance that ships to consumers carries mechanics, not tend's own maintainer calls** — its order of value, its single-maintainer PR budget, and its compute economics have left the bundled skills for `CLAUDE.md`, which gains **Shipped guidance and tend's own** to say which repo a given file governs. What work is worth doing in a consumer's repo is now that repo's call. ([#1265](https://github.com/max-sixty/tend/pull/1265), [#1267](https://github.com/max-sixty/tend/pull/1267), [#1268](https://github.com/max-sixty/tend/pull/1268), [#1269](https://github.com/max-sixty/tend/pull/1269), [#1272](https://github.com/max-sixty/tend/pull/1272))
- **A session reads its draft as its reader would before posting it**, and `running-in-ci` states the goal for reader-facing prose rather than a required shape. ([#1263](https://github.com/max-sixty/tend/pull/1263))
- **"State the rule, not the incident" is its own section in `running-in-ci`**, covering skills, overlays, and project instruction files, in a review suggestion as well as a commit. It previously sat inside the skill-PR mechanics, which a session reached only when a maintainer's correction was becoming guidance. ([#1262](https://github.com/max-sixty/tend/pull/1262))
- **An exhaustiveness claim ships only on a method that could have falsified it.** A set difference over two `--help` outputs answers which options one command rejects, not which must not be forwarded to it, and a truncated listing answers nothing about the rows it cut. ([#1275](https://github.com/max-sixty/tend/pull/1275))

### Documentation

- **`code-review` and `review` scale by coverage rather than by subagent fan-out**: the caller is told how much was covered, not which mechanism ran. `CLAUDE.md`'s **What waste is worth fixing** judges a token saving by its share of total spend, estimated before the change is proposed. ([#1266](https://github.com/max-sixty/tend/pull/1266))
- A truncated comment in `claude/action.yaml` and a migration test's stale docstring. ([#1271](https://github.com/max-sixty/tend/pull/1271))

### Internal

- Two generator tests filtered a generated workflow's steps for the agent step and asserted inside that loop, so an unmatched filter passed green while asserting nothing. Both now fail on an unmatched step, and the mention filter gains coverage. ([#1256](https://github.com/max-sixty/tend/pull/1256))

## 0.2.9

### Improved

- **A session reviews its own change before the push that opens a PR, and before pushing a fix to a PR under review.** A docs, config, or mechanical change gets a read-through. A change to the project's logic, to what it writes on a user's behalf, or to a helper with other call sites gets `/tend-ci-runner:code-review` over the diff and a search for the same pattern elsewhere. The step lives in `running-in-ci`'s `references/pushing.md`, and `triage`, `ci-fix`, and `review`'s push step point at it. ([#1259](https://github.com/max-sixty/tend/pull/1259))

### Fixed

- **Tend's Python `gh` readers set `NO_COLOR=1` and `CLICOLOR_FORCE=0` for the child process**, so an inherited `CLICOLOR_FORCE=1` no longer wraps the JSON in ANSI escapes. Each reader treated the resulting decode error as transient: `tend check` reported a branch as protected without verifying the bot cannot merge its own PRs, the notifications poll reported an empty inbox every cycle, and mentions on review events went unanswered. The generated `tend-notifications` and `tend-mention` workflows carry the change. ([#1254](https://github.com/max-sixty/tend/pull/1254))
- **The references index in `running-in-ci` names `references/posting.md` alongside `references/pr-creation.md` for `gh pr create` and `gh issue create`**, so PR and issue bodies follow its line-wrapping and link rules. The index is now a table keyed by action that requires reading every file a row names before that action, and it also indexes `review`'s four references. ([#1253](https://github.com/max-sixty/tend/pull/1253))

### Documentation

- The generated `tend-mention-relay.yaml` records why its job has no `TEND_ENABLED` check: the variable gates jobs that boot the agent, the relay boots none, and in a paused repository the `tend-mention` run it dispatches skips its jobs. ([#1258](https://github.com/max-sixty/tend/pull/1258))

## 0.2.8

### Improved

- **Pause tend by setting the `TEND_ENABLED` repository variable to `false`; deleting it resumes.** Every job that can boot the agent checks the variable in its job-level `if:`, so GitHub skips the job before a runner starts, with no commit or regeneration. Set it on the repository or organization, since GitHub evaluates a job's `if:` before the job enters the `tend` environment. ([#1233](https://github.com/max-sixty/tend/pull/1233), [#1231](https://github.com/max-sixty/tend/pull/1231))
- **Top-level `enabled` is removed.** A config still carrying it fails with an error naming `TEND_ENABLED`, so a repository paused through its config sets the variable before deleting the key. An `if:` override on an agent job replaces the rendered condition, so `init` refuses one that drops the `TEND_ENABLED` check. ([#1233](https://github.com/max-sixty/tend/pull/1233))
- **A PR review adds one check row, from the new `tend-mention-relay` workflow, in place of three `tend-mention` rows.** The relay that forwards review events to `tend-mention` is generated as its own `tend-mention-relay.yaml`, the only workflow subscribed to `pull_request_review` and `pull_request_review_comment`; on a fork PR its row is skipped. It is generated only while `mention` is enabled, and it takes its overrides from `workflows.mention-relay`. ([#1230](https://github.com/max-sixty/tend/pull/1230))

### Fixed

- **`review-runs` re-reads each listing of red default-branch runs until two consecutive reads agree.** GitHub intermittently serves a stale page of these listings that omits the newest runs. The sweep is now `red_default_branch_runs.py`, which unions up to four reads per listing, reports any listing that never settled, and closes a generated `dynamic/…` run, such as a CodeQL analysis, against a later green run of the same name. ([#1243](https://github.com/max-sixty/tend/pull/1243), [#1245](https://github.com/max-sixty/tend/pull/1245), [#1247](https://github.com/max-sixty/tend/pull/1247))
- **The notifications poll defers to a dedicated `tend-*` run that is queued or waiting at an environment gate**, as it already did for one in progress, so the poll and a queued `tend-mention` run no longer both act on the same comment. ([#1235](https://github.com/max-sixty/tend/pull/1235))
- **`resolve-conflicts` merges the base branch as fetched** instead of the PR's `baseRefOid`, which trails the branch and can merge cleanly without reaching the conflict. ([#1232](https://github.com/max-sixty/tend/pull/1232))
- **Dedup scans in `triage`, `ci-fix`, `review-runs`, and `review-reviewers` pass `--limit 200`**, and their `--state all` PR listings request only `number,title,state`, so the session receives the whole listing instead of a truncated preview. ([#1239](https://github.com/max-sixty/tend/pull/1239))
- `running-in-ci` says writes land only in `$TMPDIR` and the checkout, and that `/tmp` is read-only ([#1244](https://github.com/max-sixty/tend/pull/1244)); `ci-fix` names the job-level `if:` that skips `tend-outage` issues ([#1238](https://github.com/max-sixty/tend/pull/1238)).

### Internal

- Claude Code moves to 2.1.270, Codex to 0.154.0, Anthropic Sandbox Runtime to 0.0.76, `uv` to 0.12.13, and `setup-uv` to v10.1.0; repo-local pins and the worker's dependencies move with them. ([#1223](https://github.com/max-sixty/tend/pull/1223), [#1228](https://github.com/max-sixty/tend/pull/1228), [#1224](https://github.com/max-sixty/tend/pull/1224), [#1225](https://github.com/max-sixty/tend/pull/1225), [#1226](https://github.com/max-sixty/tend/pull/1226), [#1227](https://github.com/max-sixty/tend/pull/1227), [#1220](https://github.com/max-sixty/tend/pull/1220), [#1229](https://github.com/max-sixty/tend/pull/1229))
- The weekly pin sweep installs dependencies before running `npm outdated`, which reports nothing without `node_modules`. ([#1221](https://github.com/max-sixty/tend/pull/1221))

## 0.2.7

### Improved

- **Tend sessions load less skill text up front.** `running-in-ci` and `review` keep the rules every session needs and move guidance for rarer actions — opening a PR, pushing, monitoring CI, posting, dismissing an approval, draft mode, re-targeting, approving, inline suggestions — into `references/` files, each listed with the action that calls for reading it. `running-in-ci/SKILL.md` shrinks from 52 KB to 20 KB and `review/SKILL.md` from 41 KB to 25 KB. ([#1215](https://github.com/max-sixty/tend/pull/1215))
- **Review scripts make the pre-flight and pre-approval decisions.** `review_preflight.py start` emits `already_reviewed` and `self_authored`; `already_reviewed` reads the rewrite-aware review anchor, so a force-pushed head no longer counts as reviewed. `poll_pr_checks.py approval <pr> <sha>` replaces `snapshot` and prints one `approve:` or `withhold:` verdict: it waits for pending checks to settle and, at the poll cap, approves past a red check only when every failing check's run was cancelled. ([#1215](https://github.com/max-sixty/tend/pull/1215), [#1217](https://github.com/max-sixty/tend/pull/1217))
- **`review-runs` checks open Dependabot security alerts.** An alert open for more than a few days with no PR naming its package is live work, and a red `dynamic/dependabot/...` run for that package means the manifest or lockfile needs a direct bump. ([#1214](https://github.com/max-sixty/tend/pull/1214))

### Fixed

- **zsh here-documents work inside the sandbox.** `TMPPREFIX` points at the agent's writable temp directory instead of zsh's default under the read-only root `/tmp`. `TMPPREFIX` is now a reserved `sandbox_env` key. ([#1211](https://github.com/max-sixty/tend/pull/1211))
- **`review-runs` re-queries the latest successful run once before reporting a workflow as still red.** That lookup can return a cached row weeks old. ([#1210](https://github.com/max-sixty/tend/pull/1210))

### Documentation

- `CLAUDE.md` requires the classic PAT's `repo` scope on public and private repositories alike, matching the installer and the nightly scope audit. ([#1174](https://github.com/max-sixty/tend/pull/1174))

### Internal

- Tests no longer assert wording in skills and docs, and no longer read the enclosing tend session's sandbox environment. ([#1212](https://github.com/max-sixty/tend/pull/1212), [#1207](https://github.com/max-sixty/tend/pull/1207))

## 0.2.6

### Improved

- **The review session applies its own findings on PRs the bot authored.** As on Dependabot and renovate PRs, the review run submits its review, pushes the fixes in one batch, and polls CI to green. The queued `synchronize` run then reviews the pushed head. A review the bot wrote no longer dispatches a `tend-mention` author session. Human-authored PRs are unchanged. ([#1203](https://github.com/max-sixty/tend/pull/1203))

### Fixed

- **Sandboxed agents get a writable `TMPDIR` under the sandbox home.** Bundled scripts and skill recipes use it instead of `/tmp/claude`, and root `/tmp` stays read-only. `TMPDIR` is now a reserved `sandbox_env` key. ([#1199](https://github.com/max-sixty/tend/pull/1199))
- **Nightly bases its workflow-regeneration branch on the fetched default branch** rather than the checkout's current `HEAD`, so a regeneration PR opened after the sweep's survey PR no longer stacks on it. ([#1201](https://github.com/max-sixty/tend/pull/1201))

### Documentation

- The `authorAssociation` reference shows the field nested on comment and review objects in `gh --json` output, with the REST form for the issue or PR author's own tier. ([#1178](https://github.com/max-sixty/tend/pull/1178))

## 0.2.5

### Improved

- **Codex sessions receive Tend's setup and diagnostic skills alongside the CI runner.** Shared guidance now uses harness-neutral model and tool language, the repository exposes the same local skills and agent instructions to both harnesses, and Codex log diagnostics match the current rollout event schema. ([#1188](https://github.com/max-sixty/tend/pull/1188))

## 0.2.4

### Fixed

- **Claude and Codex can start from GitHub's private action cache.** The runner stages the trusted lifecycle bundle in a sandbox-traversable runtime directory before changing users, and the hosted sandbox test exercises the same unreadable-cache boundary. ([#1189](https://github.com/max-sixty/tend/pull/1189))

## 0.2.3

### Fixed

- **Agent uv installation works across the sandbox user boundary on GitHub-hosted runners.** The runner opens the shared installer before passing it to the sandbox shell, so both harnesses can install uv without traversing the private action cache. The hosted sandbox test now exercises this boundary directly. ([#1185](https://github.com/max-sixty/tend/pull/1185))

## 0.2.2

### Fixed

- **Mentions on issue threads and closed PRs select the current default-branch workspace.** An issue-body edit no longer sends its issue number to the pull-request endpoint and aborts on a 404. A closed PR no longer pins the fallback checkout's instruction files to the PR's old base commit. ([#1175](https://github.com/max-sixty/tend/pull/1175))

## 0.2.1

### Improved

- **Both harnesses run the event tree in a disposable sandbox workspace.** The reviewed runner checkout stays intact while `sandbox_setup:` and the full agent turn run together under one Sandbox Runtime process tree. Teardown reaps the sandbox user before exporting bounded outputs and deleting the per-run checkout and runtime. ([#1173](https://github.com/max-sixty/tend/pull/1173))
- **Codex subscription authentication has an end-to-end install flow.** An isolated device login writes separate refreshable and access-only bundles to the gated environment without printing them, and a pre-scoped fine-grained PAT form supplies the weekly refresh workflow. Generated Codex installs pin `gpt-5.6-sol`; a per-workflow harness change now selects that harness's default model unless the workflow names one. ([#1179](https://github.com/max-sixty/tend/pull/1179))
- **`tend check` verifies release integrity.** It requires an admin-gated all-tags ruleset and GitHub's immutable-release setting, and `tend check --fix` configures both. ([#1160](https://github.com/max-sixty/tend/pull/1160))
- **Codex agents run as the sandbox user, with the bot PAT outside their environment.** API-key model requests use a narrow Responses API proxy, while subscription sessions receive only the expiring access token. ([#1160](https://github.com/max-sixty/tend/pull/1160))
- **ci-fix handles cancelled watched workflows as well as failures**, using the same agent-driven diagnostic path for every unsuccessful run. ([#1160](https://github.com/max-sixty/tend/pull/1160))

### Fixed

- **`review-runs` finds failed default-branch workflows outside ci-fix's configured watch list.** It searches the full red-run history rather than the current review window, and uses each affected workflow's latest successful run to close older failures. ([#1170](https://github.com/max-sixty/tend/pull/1170))
- **Outage enrichment keeps the diagnosis when a failed run is rerun successfully.** It reads annotations across all attempts and requests the failing attempt's log instead of defaulting to the latest, green attempt. ([#1166](https://github.com/max-sixty/tend/pull/1166))
- **Codex token summaries parse cumulative rollout events.** Independent rollout totals are summed without double-counting, turns come from assistant responses, and the model is recovered from turn context when the action did not supply one. ([#1180](https://github.com/max-sixty/tend/pull/1180))
- **Bundled CI restrictions describe both harnesses' current credential and privilege boundaries.** They cover the shared non-sudo sandbox, runner-owned proxies, Codex's subscription access token, and the values still exposed by process command lines. ([#1181](https://github.com/max-sixty/tend/pull/1181))

### Internal

- Weekly maintenance now reviews stable Claude Code and Codex releases for changes to Tend's integration surfaces, and Codex moves to 0.153.4. Tend's own generated and hand-maintained workflow pins were also advanced to 0.2.0 after that release. ([#1162](https://github.com/max-sixty/tend/pull/1162), [#1154](https://github.com/max-sixty/tend/pull/1154), [#1165](https://github.com/max-sixty/tend/pull/1165))

## 0.2.0

### Improved

- **Codex can authenticate with a ChatGPT Plus or Pro subscription.** This is experimental; API-key auth is unchanged. A generated weekly workflow rotates the full credential bundle through Codex's own refresh path, and jobs that run concurrently read an access-only bundle. `tend check`, the install guidance, and the security model cover the new secret set. ([#1159](https://github.com/max-sixty/tend/pull/1159))
- **Both harnesses accept `effort` and `args`.** `effort` sets reasoning effort and is validated against what each CLI supports; Claude previously had no setting for it. `args` passes exact CLI arguments, globally or per workflow. Each list item is one argv element, so a value containing spaces stays intact and nothing is shell-evaluated. ([#1161](https://github.com/max-sixty/tend/pull/1161))
- **`enabled: false` pauses Tend without regenerating.** Every operational job reads the setting from the default branch before checkout, setup, reactions, or the agent, so a PR cannot disable its own review. Missing or invalid runtime config fails closed, and `tend check` reports when jobs are paused. ([#1132](https://github.com/max-sixty/tend/pull/1132))
- **ci-fix runs one session per branch and watched workflow.** A red default branch fails every push that follows it, each on its own commit, so each failure used to boot its own agent and several could open competing fix PRs. The job-level concurrency group keys on the branch and the watched workflow, and does not cancel a session mid-fix. ([#1148](https://github.com/max-sixty/tend/pull/1148))
- **What the bot posts is organized around the reader's decision.** PR descriptions, reviews, and replies carry the current conclusion and the evidence needed to act on it, in place of the body layouts the skills used to mandate. A draft review is identified by a hidden marker rather than by fixed visible wording. ([#1157](https://github.com/max-sixty/tend/pull/1157))
- **A bug found by reading earns a PR only where a caller can reach it.** Where a doc comment and the code disagree, the bot reports the discrepancy for a maintainer to settle, since a test asserting the current output would freeze behavior nobody has called intended. ([#1134](https://github.com/max-sixty/tend/pull/1134))

### Fixed

- **Codex reads the repository's skills, and a fork PR cannot substitute its own.** Tend's repository skills are exposed through `.agents/skills`, so Codex discovers the same files Claude does. On a fork PR, `.agents` is pinned to the base branch alongside `.claude`, and a path whose type changed is restored from its topmost component, so a fork cannot replace the symlink with skills it supplies. ([`1454e60`](https://github.com/max-sixty/tend/commit/1454e60a91138249b0cbda69832e3cf0101b0353))
- **A standing bot approval is dismissed once it no longer reflects the PR.** A review that withholds its verdict dismisses the earlier approval, and a rule in `running-in-ci` covers an approval invalidated from outside the PR — most often by another PR merging and superseding it. ([#1136](https://github.com/max-sixty/tend/pull/1136), [#1139](https://github.com/max-sixty/tend/pull/1139))
- **`tend check` reads every page of the repository and environment secret listings**, so a secret on page two no longer passes as absent. ([#1137](https://github.com/max-sixty/tend/pull/1137))
- **A dependency-bot PR this bot has already pushed to resolves through the configured-bot flow.** `resolve-conflicts` tells this bot's own commit apart from a third party's, rather than offering only a rebuild that would overwrite the fix `review` pushed. ([#1140](https://github.com/max-sixty/tend/pull/1140))
- **Every SHA in a composed body is resolved against the API before the body is posted**, so a fabricated OID cannot ship a permalink that 404s. ([#1143](https://github.com/max-sixty/tend/pull/1143))
- **The Codex harness passes the OpenAI key through the environment** rather than into the run body. ([#1128](https://github.com/max-sixty/tend/pull/1128))
- **The notifications poll marks read only the threads it resolved.** Marking the whole repository read was clearing unrelated unread threads along with them. ([#1121](https://github.com/max-sixty/tend/pull/1121))
- **The session-log upload copies the agent's tree as root and chowns the copy.** Making the source readable would let a symlink the agent planted aim the `chmod` at whatever tree it named. ([#1149](https://github.com/max-sixty/tend/pull/1149))
- Nightly regeneration records the commit OID before removing its worktree ([#1119](https://github.com/max-sixty/tend/pull/1119)); the `review-runs` corrections script inherits `errexit`, so a failed `gh` call can no longer shrink the window it examines ([#1124](https://github.com/max-sixty/tend/pull/1124)); the independent code-review pass no longer reads as the session's final output ([#1127](https://github.com/max-sixty/tend/pull/1127)).

### Internal

- Runner behavior with deterministic state or parsing moved from Bash and skill prose into tested Python. The runner plugin has 15 Python commands and no shell scripts; review state, CI polling, evidence storage, nightly regeneration, run listing, PAT checks, link checks, and token reporting all have behavior tests. ([#1158](https://github.com/max-sixty/tend/pull/1158))
- Pre-commit lints the generated workflow snapshots directly and matches actionlint's ShellCheck coverage. ([#1122](https://github.com/max-sixty/tend/pull/1122), [#1123](https://github.com/max-sixty/tend/pull/1123))
- Claude Code moves to 2.1.263 and `uv` to 0.12.10; repo-local pins and the worker's dependencies move with them. ([#1153](https://github.com/max-sixty/tend/pull/1153), [#1155](https://github.com/max-sixty/tend/pull/1155), [#1156](https://github.com/max-sixty/tend/pull/1156), [#1129](https://github.com/max-sixty/tend/pull/1129), [#1130](https://github.com/max-sixty/tend/pull/1130), [#1146](https://github.com/max-sixty/tend/pull/1146))

## 0.1.24

### Fixed

- **Generated notifications workflows pass actionlint.** The literal GraphQL `$q` variable now carries a scoped ShellCheck directive, avoiding SC2016 without allowing the shell to expand it. ([#1112](https://github.com/max-sixty/tend/pull/1112))

## 0.1.23

### Improved

- **Claude runs can opt into persistent auto memory.** The experimental `memory_gist: true` setting restores and saves Claude Code's model-authored memory through a bot-owned secret Gist for public repositories. Gist ownership, repository binding, file shapes, signed baselines, and remote conflicts are checked; synchronization failures remain warnings. ([#1110](https://github.com/max-sixty/tend/pull/1110))
- **The 15-minute notifications poll repairs conflicts on bot-authored PRs.** It boots for possible conflicts even with an empty inbox, verifies each merge locally, and either pushes against an exact head lease or leaves a per-head deferral for the nightly retry. ([#1108](https://github.com/max-sixty/tend/pull/1108))
- **Both harnesses provide a pinned `uv` fallback to agent sessions.** Project-installed `uv` stays ahead on `PATH`, while Claude's credential proxy keeps its isolated copy. ([#1109](https://github.com/max-sixty/tend/pull/1109))

### Fixed

- **Review conclusions are bound to the current PR state.** A required independent code-review pass and a final tested preflight gate every post and edit, safely retarget descendant pushes, reject duplicates, and withhold approval when the author says the PR is not ready to merge. ([#1080](https://github.com/max-sixty/tend/pull/1080), [#1087](https://github.com/max-sixty/tend/pull/1087), [#1104](https://github.com/max-sixty/tend/pull/1104), [#1107](https://github.com/max-sixty/tend/pull/1107))
- **Generated workflow overrides remain valid through rendering and prechecks.** Multi-line prompts and sandbox inputs preserve their indentation, adopter setup conditions narrow Tend's precheck guard, and `init` merges a scoped actionlint ignore for the supported `concurrency.queue` syntax. ([#1095](https://github.com/max-sixty/tend/pull/1095), [#1103](https://github.com/max-sixty/tend/pull/1103), [#1106](https://github.com/max-sixty/tend/pull/1106))
- **Claude OAuth setup reports TUI failures immediately.** It distinguishes the normal localhost callback from the paste fallback and surfaces rejected codes instead of waiting for the full approval window. ([#1105](https://github.com/max-sixty/tend/pull/1105))

### Internal

- The consumer review matrix covers every tracked adopter, and the weekly refresh retains known repositories that code search misses. ([#1093](https://github.com/max-sixty/tend/pull/1093), [#1096](https://github.com/max-sixty/tend/pull/1096))
- Claude Code moves to 2.1.251, Codex to 0.151.0, uv to 0.12.7, Ruff to 0.16.5, and Astro to 7.2.9; repo-local action pins move with them. ([#1097](https://github.com/max-sixty/tend/pull/1097), [#1098](https://github.com/max-sixty/tend/pull/1098), [#1099](https://github.com/max-sixty/tend/pull/1099), [#1100](https://github.com/max-sixty/tend/pull/1100), [#1101](https://github.com/max-sixty/tend/pull/1101), [#1102](https://github.com/max-sixty/tend/pull/1102))

## 0.1.22

### Fixed

- **Generated workflows no longer carry whitespace an adopter's pre-commit rewrites.** A multi-line `prompt:` padded its blank lines out to the block scalar's indent, so a repo running the `trailing-whitespace` or `end-of-file-fixer` hooks could never commit a file matching `init` output — and the nightly regeneration opened a PR over that difference which failed its own lint job. `tend-notifications` was the first workflow to reach it. ([#1090](https://github.com/max-sixty/tend/pull/1090))

## 0.1.21

### Improved

- **A review survives a push that lands while it runs.** The session re-targets its findings onto the new head and posts there, instead of discarding the review and leaving the queued run to redo it. Every posted review now pins `commit_id` to the commit it read, so the anchor names code the session actually saw and the queued run recognises that head as reviewed. ([#1082](https://github.com/max-sixty/tend/pull/1082))
- **Review runs are less visible, and Claude transcripts are now opt-in everywhere.** A review no longer adds a PR-scoped commit status, so it stays out of a reviewed commit's check list. Rendering the transcript into the job summary became opt-in for *every* Claude workflow, not just review — `show_full_output` on the action now defaults to `false`. Raw session artifacts remain for deliberate diagnosis. The same change removed `tend-review`'s pre-boot pre-check, which read that commit status: `setup:` steps now run on every review event, and a redundant queued run boots the agent to exit early rather than skipping. ([#1078](https://github.com/max-sixty/tend/pull/1078))
- **Spend groups by subject without a hand-rolled join.** `token-usage.json` records `repo`, `workflow`, `run_id`, `run_attempt`, `event`, the PR or issue number, and `head_sha` beside the counts. `token-report.sh` leads with cost and adds a per-subject table. ([#1081](https://github.com/max-sixty/tend/pull/1081))
- **Notification work missed while the bot was unsubscribed is recoverable.** Installation and every poll enable repository watching, and the poll captures every unread page before its cutoff rather than the first. ([#1074](https://github.com/max-sixty/tend/pull/1074))
- **`review-runs` reads the run census as a second input** when draining stranded triggers. ([#1073](https://github.com/max-sixty/tend/pull/1073))

### Fixed

- **A malformed `watched_workflows` or `branches` fails at `init`, not at runtime.** Both are validated as lists of strings, so a scalar or a nested list produces a clear error instead of a broken workflow. ([#1076](https://github.com/max-sixty/tend/pull/1076))
- **`poll-pr-checks.sh` no longer waits on itself.** A pending `tend-review` can't gate its own poll, and an unresolvable commit fails fast instead of polling a SHA that does not exist. ([#1053](https://github.com/max-sixty/tend/pull/1053), [#1055](https://github.com/max-sixty/tend/pull/1055))
- **`ci-fix` checks the default branch for an already-landed fix** before opening a PR. ([#1070](https://github.com/max-sixty/tend/pull/1070))

### Documentation

- **The README names `.husky` among the config paths restored from the base branch.** It held git hooks — a code-execution path on a fork PR — and the action had always pinned it; only the README's list was short. A test now asserts the script's `SENSITIVE` array, the README, and `docs/security-model.md` agree. ([#1077](https://github.com/max-sixty/tend/pull/1077))

### Internal

- Event-payload readers move to `shared/steps/_common.py`, so the outage-issue row and the usage record resolve a trigger the same way. ([#1081](https://github.com/max-sixty/tend/pull/1081))

## 0.1.20

### Fixed

- **Claude sandbox setup keeps tools installed by adopter setup actions.** The action now carries the runner's original `PATH` across its fixed-path privilege boundary as data, so tools added through `GITHUB_PATH` remain available to `sandbox_setup:` and the agent. The hosted sandbox test executes the action's production launcher, closing the test gap that allowed 0.1.19 to discard those paths. ([#1071](https://github.com/max-sixty/tend/pull/1071))

## 0.1.19

### Improved

- **`sandbox_setup:` receives the agent's GitHub context and uses an explicit home boundary.** Safe `GITHUB_*` values now cross through one shared launch-environment helper, after adopter `sandbox_env:` values so the run context wins. Claude's sandbox inherits shared system and hosted-toolcache paths plus independently seeded sandbox-home tools; later home-scoped installs belong in `sandbox_setup:`. ([#1041](https://github.com/max-sixty/tend/pull/1041), [#1047](https://github.com/max-sixty/tend/pull/1047), [#1048](https://github.com/max-sixty/tend/pull/1048), [#1057](https://github.com/max-sixty/tend/pull/1057), [#1059](https://github.com/max-sixty/tend/pull/1059))
- **An all-defaults install starts with one three-question dialog.** A connected Chrome session drives signup and registry steps until it reaches a password, CAPTCHA, or 2FA prompt; OAuth and API-key fallbacks keep credentials out of chat. The flow resumes incomplete installs, repairs overlay frontmatter, and runs `tend check` after its prerequisites exist. ([#1009](https://github.com/max-sixty/tend/pull/1009), [#1010](https://github.com/max-sixty/tend/pull/1010), [#1011](https://github.com/max-sixty/tend/pull/1011), [#1012](https://github.com/max-sixty/tend/pull/1012), [#1017](https://github.com/max-sixty/tend/pull/1017), [#1018](https://github.com/max-sixty/tend/pull/1018))
- **Review depth follows the behavior a change asserts.** Documentation about code behavior gets a core review; a review of the bot's own PR stops at the review so the successor session applies it. Compute-only changes require observed recurrence and one local knob or removal, judged across the whole change. ([e909680](https://github.com/max-sixty/tend/commit/e90968095c68459735e3446ee44d911d64bfc38d), [#1007](https://github.com/max-sixty/tend/pull/1007), [acd9d32](https://github.com/max-sixty/tend/commit/acd9d32bbcb46b23c42817dc0d4922c3044142b5), [#1024](https://github.com/max-sixty/tend/pull/1024))
- **Bots carry maintainer decisions forward.** Before proposing a fix they search closed PRs and issue comments for rejected attempts, and reusable corrections route to tend's bundled skills instead of a consumer overlay. PR, issue, and commit titles use literal descriptions that stand on their own. ([#1014](https://github.com/max-sixty/tend/pull/1014), [#1022](https://github.com/max-sixty/tend/pull/1022), [#1060](https://github.com/max-sixty/tend/pull/1060), [#1062](https://github.com/max-sixty/tend/pull/1062))

### Fixed

- **Fork PR instruction files are pinned at every depth.** Both harnesses restore `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, and `.claude/**` from the base tree, without following fork-created symlinks or changing the index. The Claude sandbox also globally ignores its generated `.claude/settings.local.json` so broad staging does not sweep `bypassPermissions` into a PR. ([#1005](https://github.com/max-sixty/tend/pull/1005), [#1029](https://github.com/max-sixty/tend/pull/1029), [#1034](https://github.com/max-sixty/tend/pull/1034))
- **CI polling handles large check rollups and rejects unusable commit IDs immediately.** `poll-pr-checks.sh` paginates past 100 contexts, preserves fail-closed behavior if a page is unusable, and rejects abbreviated, uppercase, or missing OIDs before sleeping or falsely reporting that the branch advanced. ([#999](https://github.com/max-sixty/tend/pull/999), [#1046](https://github.com/max-sixty/tend/pull/1046))
- **Scheduled recovery keeps the evidence it needs.** `review-runs` now collects review bodies as well as thread comments and dispositions in a tested script; `nightly` leaves outage trackers for that workflow to drain, and rechecks conflict resolution against freshly fetched `main` before polling CI. `ci-fix` scopes outage escalation by the tracker title as well as its label. ([#1015](https://github.com/max-sixty/tend/pull/1015), [#1021](https://github.com/max-sixty/tend/pull/1021), [#1027](https://github.com/max-sixty/tend/pull/1027), [#1032](https://github.com/max-sixty/tend/pull/1032))
- **Workflow generation writes valid UTF-8 on non-UTF-8 locales.** All generator text I/O and the OAuth helper now specify UTF-8 explicitly, avoiding cp1252-corrupted workflow YAML on Windows. ([#1058](https://github.com/max-sixty/tend/pull/1058))
- **The activity feed now uses four GitHub Search requests per refresh.** Each bucket folds every bot into one query instead of making one query per bot, while preserving counts and recent links. ([#1040](https://github.com/max-sixty/tend/pull/1040))

### Documentation

- **Security guidance matches both harnesses' credential surfaces.** It points adopter-specific policy at the pinned overlay, describes the Claude credential proxy and Codex's live credentials, and forbids process or environment output that can expose either harness's values. ([#997](https://github.com/max-sixty/tend/pull/997), [b850ced](https://github.com/max-sixty/tend/commit/b850ced2625d9db2007c95bd1e8133b784cf8f21), [#1044](https://github.com/max-sixty/tend/pull/1044), [#1056](https://github.com/max-sixty/tend/pull/1056))

### Internal

- Claude Code moves to 2.1.241, Codex to 0.149.0, uv to 0.12.5, and `astral-sh/setup-uv` to v10.0.1; repo-local hooks and action pins are refreshed with them. ([#1000](https://github.com/max-sixty/tend/pull/1000), [#1001](https://github.com/max-sixty/tend/pull/1001), [#1002](https://github.com/max-sixty/tend/pull/1002), [#1003](https://github.com/max-sixty/tend/pull/1003), [#1037](https://github.com/max-sixty/tend/pull/1037), [#1038](https://github.com/max-sixty/tend/pull/1038), [#1039](https://github.com/max-sixty/tend/pull/1039))
- Proxy tests assert that the `--allow-hosts` argument and credential-injection host sets stay in sync. ([#1049](https://github.com/max-sixty/tend/pull/1049))

## 0.1.18

### Improved

- **A PR description's claims are scoped to the merge base.** A review run reads its diff from the last commit it reviewed, but the description it edits describes the whole PR, so an increment's conclusion went in as if it covered everything. The two bases sit far apart on a long-lived branch, where nightly's rolling `tend/update-workflows` PR accumulates a release per run, and a wrong description never turns a check red. `running-in-ci` carries the scope rule where the description edit happens; a session that can only verify the increment names that base instead of writing an unscoped claim. ([#992](https://github.com/max-sixty/tend/pull/992))
- **A session on a fork PR actions its own review's findings.** `tend-mention`'s relay is gated on the PR's head repo, so a review on a fork PR dispatches no successor session, and the notifications poll can't see it either, since GitHub doesn't notify an actor of their own activity. A session that pushed the commits under a maintainer directive now actions its own review before ending; otherwise it names the findings as unowned in its closing comment. `running-in-ci` also records why `reviews` has to stay in the `--json` projection the pre-post recheck reads. ([#985](https://github.com/max-sixty/tend/pull/985))

### Fixed

- **`repo-secret-allowlist` reports only the org secrets the repo can read.** It flagged every org-level secret as available to all workflows without consulting visibility, so a repo where all of them are `visibility: selected` and none list it got a FAIL nothing could clear. That repo is already at the tightest scoping GitHub offers, and the one remaining lever, a `secrets.allowed` entry, would mute those names permanently. `_list_org_secrets` now drops what this repo can't reach: `selected` whose repositories list omits it (paginated), `private` against a public repo, and all of them against a private repo in a GitHub Free org. A secret whose reach can't be determined stays in the reported set, since under-reporting hides real exposure, and `check_secrets` reads the same helper. ([#994](https://github.com/max-sixty/tend/pull/994))
- **Both halves of the 👀 reaction sit in one job.** `tend-mention` put the eyes on in `verify` and took them off in `handle`, but `always()` only governs steps in a job that started, and GitHub evicts a *pending* job when a newer run arrives. So a burst of mentions on one thread left a 👀 claiming a session was working, with no session behind it and nothing left to remove it. `react_eyes` moves to `handle`'s first step, matching `review` and `triage`. The removal step's lookup also paginates now, because 👀 is the ordinary "watching this" reaction too: on a busy issue the bot's own fell past the first page, and the step exited 0 having kept it. ([#990](https://github.com/max-sixty/tend/pull/990))

### Internal

- The `uv_build` range moves to the 0.12 line, matching the uv that runs the build. The old `<0.12` bound left every `uv build` and workspace `uv sync` printing a version warning; `test_repo_pins.py` now asserts the range contains the `uv_version` pinned in `claude/action.yaml`, so the weekly sweep that bumps that pin carries the build backend along. ([#988](https://github.com/max-sixty/tend/pull/988))
- The Codex Cloud setup script calls `wt config approvals add --yes` instead of rendering `approvals.toml` by hand, at Worktrunk 0.74.0, where that command no longer refuses a non-TTY. ([#986](https://github.com/max-sixty/tend/pull/986), [#987](https://github.com/max-sixty/tend/pull/987))
- `publish-site.yaml` runs its build job on any PR touching `site/` or the workflow itself, so an astro bump can't merge green and then break on the way to Pages. ([#986](https://github.com/max-sixty/tend/pull/986))

## 0.1.17

### Improved

- **👀 marks a session in flight and comes off when it ends.** The bot reacts on the issue or PR as a session picks it up — triage on an opened issue, review on every run that clears its gate — and on a comment that mentions the bot, as before. The reaction is released at the end of the run under `always()`, so a failed or cancelled session doesn't strand it. Mention's comment target is computed from `github.event_name` rather than probed across both endpoints, so an unrelated issue comment that happens to share a review comment's id can no longer take the reaction. ([#974](https://github.com/max-sixty/tend/pull/974), [#979](https://github.com/max-sixty/tend/pull/979))

### Fixed

- **`credential-environments` verifies the tag ruleset from the bot's own token.** GitHub serves a ruleset's `bypass_actors` only to repo admins, so a run as the bot could never confirm the all-tags ruleset tend prescribes: the check parked at `SKIP` on every repo whose credential-holding environments admit tags, and the nightly's drift issue stayed open indefinitely. Where the caller is the bot, the check now reads `current_user_can_bypass` — GitHub's own evaluation of the caller against the full bypass list, principals the actor-list inference can't resolve included — and credits `"never"` as gated. Any other caller's verdict says nothing about the bot and falls through to the existing inference. ([#976](https://github.com/max-sixty/tend/pull/976))
- **The Codex harness pins `.claude/` to the base branch on a fork PR.** `codex/agents-tail.md` tells the agent that repo-local skills live at `.claude/skills/<name>/SKILL.md` and to read them in full, while the fork-PR defense restored only `CLAUDE.md` and `AGENTS.md` — so a fork-authored `running-tend` skill loaded as trusted repo guidance. `shared/steps/pin-instruction-files.sh` restores the whole of `.claude/` alongside those files, through git and without following destination symlinks, so a fork symlink can't redirect a write outside the checkout. The Claude harness was unaffected: `restore-sensitive-config.sh` already covered `.claude`. ([#978](https://github.com/max-sixty/tend/pull/978), [#980](https://github.com/max-sixty/tend/pull/980))

### Internal

- One `uv run pytest` from the repo root runs every Python suite. The root is a uv workspace with `generator/` as its only member, so `generator/`, `proxy/`, and the install-tend scripts share one environment — the pinned mitmproxy the proxy addon imports included. `dev/test.sh` is deleted, `wt test` is four named steps in `.config/wt.toml`, and CI's three Python jobs become one; `test_pinned_mitmproxy_matches_the_action` asserts the installed distribution matches `claude/action.yaml`'s default. ([#977](https://github.com/max-sixty/tend/pull/977))
- A Codex Cloud setup script installs pinned Worktrunk, verifies the `.config/wt.toml` command approvals, syncs the generator, site, and worker dependencies, and installs `pre-commit` without git hooks. `.config/codex-cloud/README.md` documents the Cloud environment settings. ([#978](https://github.com/max-sixty/tend/pull/978))
- `nightly` records why the `commits(first: 100)` cap can't truncate its human-commit guard: the guard runs only on `dependabot[bot]` / `renovate[bot]` PRs, whose branches carry one or two commits. ([#975](https://github.com/max-sixty/tend/pull/975))

## 0.1.16

### Improved

- **A finding clears a cost gate before the bot acts on it.** Gate 3 classifies each failure by what the observed occurrence left on the public record. A wrong outward action (something posted, approved, merged, or closed in error) justifies real mechanism; wasted compute (a no-op session, a duplicated survey, a run a later tick retries) supports only a fix that is itself nearly free: a cadence value, a deleted step, a one-line condition. That holds at any occurrence count, and a hypothetical chain from waste to a wrong action doesn't upgrade the class; aggregated waste escalates to the maintainer as a number instead. `running-in-ci` carries the value order behind the gate and a five-open-PR budget on self-initiated improvements, which never holds requested work or product fixes. ([#960](https://github.com/max-sixty/tend/pull/960))
- **The CI-poll recipes are tested scripts, and they poll the commit the session is accountable for.** `poll-pr-checks.sh` reads the status-check rollup by commit OID rather than through the PR, so a push by another actor mid-poll can't return a green verdict for code this session never pushed. It buckets the terminal-and-red conclusions that previously fell through as green (`STARTUP_FAILURE`, `ACTION_REQUIRED`), reports UNVERIFIED rather than green for a null rollup or a context list past the query's one 100-node page, and reads a check group with any non-terminal entry as pending. `rerun-failed-jobs.sh` finds the new attempt's jobs by `run_attempt`, so a fast rerun no longer reads as "nothing re-queued" and an unregistered one can't report stale conclusions as fresh. ([#965](https://github.com/max-sixty/tend/pull/965))
- **`list-recent-runs.sh` anchors its window on the last successful run.** The floor is that run's start time, clamped 6h back, and when the clamp bites or no successful run exists a warning on stderr tells the caller to record a coverage gap rather than an all-clear. Consecutive windows overlap by construction at any cadence, which retires the cron parsing, tick tiling, dropped-tick recovery, and the retry wrapper: a transient failure now fails loudly, and the next tick's floor reaches back past the lost window. ([#965](https://github.com/max-sixty/tend/pull/965))
- **One resolver answers which review anchors the current head.** A reply to a review thread makes GitHub wrap the reply in a synthetic zero-body review at the then-current head, and a force-push re-points earlier reviews' `commit_id` at the new one, so every caller has to discount both. Five did, in untested shell that had drifted far enough for `weekly` to document its filter order as deliberately different from `review`'s. `bot-review-state.sh` emits the answer as JSON (the newest substantive review, whether a rewrite postdates it, what anchors the current head, the orphan body a partially-failed review POST left behind, and the fresh and stale approvals), and each call site reads one field. ([#971](https://github.com/max-sixty/tend/pull/971))
- **`tend-mention`'s verify gate keeps two structural rules where it had four.** A bot-authored review summons a session only as the reviewer-to-author handoff (fresh content on a PR the bot authored), and a contentless approval is terminal whoever submitted it. GitHub rejects self-approvals, so the empty-body `APPROVED` gate was already covered by the author-keyed rule. Outward behavior is unchanged and each rendered workflow drops about 52 lines. ([#965](https://github.com/max-sixty/tend/pull/965))
- **`review-reviewers` runs on `workflow_dispatch` alone.** Its recent output had converged on maintaining its own evidence machinery at the fleet's highest per-run cost, and its seven-day quota ceiling twice took the user-facing workflows down with it; each adopter's daily `tend-review-runs` reviews that repo's runs from the inside and routes bundled-skill defects upstream. The skill describes the window `list-recent-runs.sh` hands it rather than calling itself hourly, and scopes its claims to that window. Dispatch it after a change that could move bot behavior fleet-wide: a release, a harness switch, a model bump. ([#966](https://github.com/max-sixty/tend/pull/966))

### Fixed

- **Head-keyed guards work on a PR past 100 commits.** `gh pr view --json commits` issues an unpaginated, oldest-first `commits(first: 100)`, so `.commits[-1]` was commit #100 rather than the head. Every head-keyed field then matched nothing and fell silent rather than failing loudly: the pre-post guard stopped firing, so a fold-in re-run posted a second review on a commit it had already reviewed; the 422 recovery found no orphan and duplicated instead of editing; `review`'s moved-head check inverted, so a push that did move the head read as "HEAD hasn't moved" and the review posted against a stale commit; and `weekly`'s redundant-approval guard collected an approval per weekly run on one commit. Four sites read `headRefOid`, which is the head by definition and can't truncate. ([#971](https://github.com/max-sixty/tend/pull/971))
- **A rebased dependency PR no longer carries an approval nothing earned.** `weekly` skipped re-approving when the last approval's commit matched the head, but a force-push re-anchors the prior review at the new head, so that comparison read true for a commit the bot never saw. Dependency PRs are the population `nightly` rewrites on purpose, through `@dependabot recreate` and renovate's `rebase-check`. Approvals older than the newest `head_ref_force_pushed` are now dropped, and the two paths that skip without approving (CI failing, major version bump) dismiss a stale approval rather than leaving a rebased-into-red PR reading as bot-approved. ([#890](https://github.com/max-sixty/tend/pull/890))
- **`review-runs` appends to the live evidence log.** jq's `^` anchors to the start of the string, so `test("^## Run [0-9]")` matched no log comment whose body opens with a blank line or a `---` separator, which is the ordinary shape its own rollover branch posts. The selector then fell back to an older comment, in practice the one rolled over for nearing GitHub's 65 KB body limit, and from there a run appended out of chronological order or took the rollover branch again every run, both silently. The selector anchors with `(^|\n)`. ([#963](https://github.com/max-sixty/tend/pull/963))

### Documentation

- `claude_version` tracks npm's `latest` dist-tag, with the reason `stable` isn't the safer-looking pin recorded in `CLAUDE.md`: `install.sh` downloads the `latest` build as its bootstrap installer whatever the target, so only the agent session runs the pin. ([#959](https://github.com/max-sixty/tend/pull/959))
- The worker README's `/activity` description names all five bookkeeping labels the filter drops; `tend-rate-limit` was missing. ([#969](https://github.com/max-sixty/tend/pull/969))

### Internal

- The mention engagement gate moves from `mention.yaml.j2` into `generator/src/tend/templates/mention-verify.sh`, the shape `review-gate.sh` and `notifications-check.sh` already use, unchanged line for line. 38 tests run the script against a fake `gh` whose `--jq` goes through real jq, where the rendered YAML could only be checked for substrings in a certain order. Generation keeps the `env:` block pinned by exact value, with a scan proving nothing the script reads is left unset: an unwired name is empty at runtime, so the gate would answer on a blank while the job stayed green. ([#970](https://github.com/max-sixty/tend/pull/970))
- `running-in-ci` moves grounded-analysis depth, the other-repos rules, and the bar for proposing a skill PR into `references/`, which load on demand. ([#965](https://github.com/max-sixty/tend/pull/965), [#971](https://github.com/max-sixty/tend/pull/971))
- pre-commit's shellcheck covers `plugins/**/*.sh`, which it previously skipped entirely, and the shell-script suites share one fake-`gh` scaffold in `generator/tests/__init__.py`. ([#965](https://github.com/max-sixty/tend/pull/965))
- CI's `test-worker` job runs on Node 22, matching the deploy job that re-runs it, and `worker/package.json` declares `"engines": {"node": ">=22.0.0"}`, the floor Wrangler enforces itself. ([#961](https://github.com/max-sixty/tend/pull/961))

## 0.1.15

### Improved

- **A maintainer can release the spike rate limit without waiting for the UTC rollover.** A trip files or reopens a `tend-rate-limit` issue listing the runs it refused: opening it is the notice, closing it is the approval, and each close doubles the day's ceiling, so the breaker re-arms after use. An approval counts only from a non-bot, non-App actor closing the preflight's own pause issue after the label went on, so the bot can't arrange one for itself; the burst limit stays non-resumable and files no issue at all. The bot's identity for both the counts and the approval filter now comes from the credential (`gh api user`) rather than config. ([#874](https://github.com/max-sixty/tend/pull/874), [e5f0f9b](https://github.com/max-sixty/tend/commit/e5f0f9b5))
- **`tend-review` folds a mid-review push into the running session instead of cancelling it.** The workflow moves to `cancel-in-progress: false`, the session stamps each HEAD it examines as a `tend-review/<pr>` commit status, and a pre-check skips a queued run whose live HEAD already carries the stamp. A push mid-review no longer discards what the session had read. ([#903](https://github.com/max-sixty/tend/pull/903))
- **`tend check`'s `credential-environments` reads repo shapes it previously misread.** Environment names are read one per line and addressed URL-encoded, so a name containing a space or a `/` no longer 404s and skips the whole check ([#879](https://github.com/max-sixty/tend/pull/879)); a workflow declaring `workflow_call` beside its own triggers is reachable rather than external-only ([#932](https://github.com/max-sixty/tend/pull/932)); a call out of the repo is followed, and a workflow only an outside caller can start is no longer treated as this repo's surface ([#940](https://github.com/max-sixty/tend/pull/940)); a ruleset bypass list the token can't read reports unknown instead of ungated ([#825](https://github.com/max-sixty/tend/pull/825)); and the failure's remedy no longer names branch protection, the one setting the gate rejects ([#900](https://github.com/max-sixty/tend/pull/900)).
- **`install-tend` loads for a repo that already has tend installed.** Its description read as install-time only, so a session clearing a failing `tend check` — the case it covers best — skipped it and reconstructed the procedure by hand. ([#928](https://github.com/max-sixty/tend/pull/928))
- **The four `secrets.*` name overrides are removed.** The operational secret names are module constants the templates and `tend check` share, so the names a workflow reads can't drift from the names the check verifies; a config still carrying an override fails with the rename to make. `install-tend` creates the `tend` environment and fills it from scratch, so there is no pre-existing secret whose name is worth keeping. ([#861](https://github.com/max-sixty/tend/pull/861))

### Fixed

- **`tend init --dry-run` no longer runs the legacy TOML→YAML migration.** The migration ran before the flag was consulted, so the preview wrote `.config/tend.yaml` and deleted `.config/tend.toml` — unrecoverable if the TOML was uncommitted. `--dry-run` now renders the migrated config in memory and reports what it would do, and a config that wouldn't round-trip still fails loudly. ([#942](https://github.com/max-sixty/tend/pull/942))
- **A generated review prompt no longer doubles its braces.** `generate_review` escaped them for `format()` on the path that never calls it. ([#935](https://github.com/max-sixty/tend/pull/935))
- **`tend-review` and `tend-mention` restore the adopter's local `setup:` composite before POST cleanup.** Both load the composite from the workspace and then land the PR's tree over it, so at job end the runner re-read the PR's version of the action file and dispatched the wrong POST steps. ([#847](https://github.com/max-sixty/tend/pull/847))
- **The `review` skill submits before it pushes.** A fix pushed ahead of the review cancelled the run that was about to post it, and the author side batches its pushes for the same reason ([#834](https://github.com/max-sixty/tend/pull/834), [#868](https://github.com/max-sixty/tend/pull/868)). The pre-APPROVE rollup dedupes checks by name and decides cap expiry on provenance, so a superseded cancellation artifact no longer sits alongside its replacement and holds up approval ([#821](https://github.com/max-sixty/tend/pull/821)). The mandated `/tend-ci-runner:code-review` second pass is unconditional after four of four sessions reached step 4 and skipped it ([#937](https://github.com/max-sixty/tend/pull/937)), and a withheld approval no longer cites a repo review policy that isn't written down ([#930](https://github.com/max-sixty/tend/pull/930)).
- **`tend-review` re-reviews after a force-push.** GitHub re-points a prior review's `commit_id` at the new head, so the pre-flight guard read `LAST_REVIEW_SHA == HEAD_SHA`, exited, and left a stale APPROVE standing as the verdict on code nothing had read. ([#884](https://github.com/max-sixty/tend/pull/884))
- **`tend-mention` no longer starts a session that can only no-op.** Three triggers are gated: the synthetic zero-body review container the bot's own inline reply creates ([#849](https://github.com/max-sixty/tend/pull/849)), a third party's empty-body `APPROVED` with no inline comments ([#955](https://github.com/max-sixty/tend/pull/955)), and the bot's own review on a PR someone else authored ([#916](https://github.com/max-sixty/tend/pull/916)) — in each case the run had no role to act in, and each was a billable session.
- **The Claude action accounts a cancelled session from its session JSONL** instead of writing an all-zeros `token-usage.json` for a run that may have posted a review, and it names the cause in the exited-non-zero outage annotation rather than exiting before the verdict is read. ([#873](https://github.com/max-sixty/tend/pull/873), [#818](https://github.com/max-sixty/tend/pull/818))
- **A run that fails ahead of the agent step reports an outage.** `Report failure` was gated on the agent step, so a failure in checkout, setup, or preflight left no tracker row at all. ([#857](https://github.com/max-sixty/tend/pull/857))
- **Outage trackers reconcile to one issue and append without losing rows.** A duplicate created in a race is reconciled by probing the numbers around the one just filed rather than re-reading the list that lost the race ([#836](https://github.com/max-sixty/tend/pull/836)); a failed `gh issue list` is told apart from "no issue is open", so a transient read no longer files a second tracker ([#901](https://github.com/max-sixty/tend/pull/901)); a matrix workflow posts one comment per run instead of one per leg ([#809](https://github.com/max-sixty/tend/pull/809)); and a failed row append warns instead of aborting the step ([#947](https://github.com/max-sixty/tend/pull/947)).
- **`mark-notification-read` treats a `null` `run_started_at` as absent.** `gh --jq` prints the literal string `null` for a 200 whose body lacks the field, which passed the `-z` guard added for the failure case. ([#862](https://github.com/max-sixty/tend/pull/862))
- **The `nightly` skill test-merges bot PRs with `git merge-tree`** rather than filtering on GitHub's lazily-computed `mergeable` field. A cold read returns `UNKNOWN`, which the filter dropped, so the step read "I don't know" as "no conflicts" and skipped the rebase pass entirely. ([#898](https://github.com/max-sixty/tend/pull/898))
- **A session in `running-in-ci` re-reads state immediately before an action that can't be taken back.** The branch is re-read before a PR is closed or merged, after one session closed a PR another had just pushed the review's remedy to ([#944](https://github.com/max-sixty/tend/pull/944)); a comment's dedup re-fetch happens immediately before the post rather than earlier in the step, and a sweep counts as a sibling ([#893](https://github.com/max-sixty/tend/pull/893)); a recipe is read before it's run and never extracted by position, after a session closed a live issue by running the wrong block ([#899](https://github.com/max-sixty/tend/pull/899)); a review's inline comments are fetched as part of reading it, after a bot published the exact thing a maintainer's inline comment had ruled out ([#950](https://github.com/max-sixty/tend/pull/950)); and a review that lands mid-poll is left to `tend-mention` instead of being fixed by both actors at once ([#870](https://github.com/max-sixty/tend/pull/870)).
- **`running-in-ci`'s poll caps are terminal in both loops.** The CI monitor and the `gh run rerun --failed` loop each exit non-zero on exhaustion and print every job's conclusion, so an agent reading the transcript can tell "all jobs finished" from "the budget ran out". ([#876](https://github.com/max-sixty/tend/pull/876), [#951](https://github.com/max-sixty/tend/pull/951))
- **A GitHub-status probe that doesn't answer with JSON no longer reads as no open incident.** The recipe printed nothing either way, so an upstream outage looked clear and the run filed the workaround PR the check exists to prevent. ([#913](https://github.com/max-sixty/tend/pull/913))
- **A fully scoped fix opens a PR rather than an issue `tend-triage` converts into one**, and an overlay proposal states the rule rather than the incident behind it. ([#914](https://github.com/max-sixty/tend/pull/914), [#842](https://github.com/max-sixty/tend/pull/842))
- **Bundled skills pass `--limit` on the dedup and survey `gh list` calls.** The default 30 capped exactly the scans that decide whether an artifact already exists, with no signal that they had truncated. ([#931](https://github.com/max-sixty/tend/pull/931))
- **The `--body` exemption is keyed on shell hazards rather than line count.** A one-line comment containing markdown inline code was passed as a double-quoted shell argument and bash ran the backticks, deleting the comment's leading words. ([#882](https://github.com/max-sixty/tend/pull/882))
- **`token-report` raises the per-workflow run limit and says when it's hit.** `gh run list --limit 100` stops silently, so a busier workflow's oldest runs were dropped and totalled at zero. ([#887](https://github.com/max-sixty/tend/pull/887))
- **`install-tend`'s OAuth wrapper answers the paste prompt.** `claude setup-token` can finish on the hosted callback page, where the TUI waits for a pasted `code#state`; the wrapper ran the child with stdin from `/dev/null`, so that path hung until killed with nothing in its output to say why. ([#881](https://github.com/max-sixty/tend/pull/881))
- **The `review-runs` and `review-reviewers` audit passes survey the window they claim to.** The run census pages instead of stopping at the first 30 runs, which had reported an hour as a day ([#886](https://github.com/max-sixty/tend/pull/886)), and covers every workflow prefix priced downstream, not `tend-*` alone ([#889](https://github.com/max-sixty/tend/pull/889)). A window a survey reports empty is swept repo-wide before that's believed ([#885](https://github.com/max-sixty/tend/pull/885)), Step 4 looks for in-thread maintainer corrections rather than only PR dispositions ([#833](https://github.com/max-sixty/tend/pull/833)), and a trigger stranded by a failed session is drained ([#851](https://github.com/max-sixty/tend/pull/851), [#949](https://github.com/max-sixty/tend/pull/949)). The window itself is anchored on the predecessor run's start rather than "24 hours before now", which had opened it after the predecessor closed and dropped every run in the gap ([#939](https://github.com/max-sixty/tend/pull/939)), and dropped-tick recovery anchors on the last *successful* run, so a run that died before producing analysis no longer advances the floor past an hour nothing examined ([#838](https://github.com/max-sixty/tend/pull/838)).
- **Their shared evidence log is found, sized, and attributed by what it's about.** It is located by its heading rather than by "newest bot comment" ([#875](https://github.com/max-sixty/tend/pull/875)); an append is sized against the combined body rather than the existing comment, against the 65 KB limit ([#945](https://github.com/max-sixty/tend/pull/945)); output counts as accepted only when a named non-bot actor accepted it ([#864](https://github.com/max-sixty/tend/pull/864)); a run is credited for an output from its own log rather than from wall-clock inclusion ([#869](https://github.com/max-sixty/tend/pull/869)); a relayed `repository_dispatch` run is mapped from its verify-job payload ([#941](https://github.com/max-sixty/tend/pull/941)); and people are named without `@`, so a log doesn't ping and subscribe them ([#892](https://github.com/max-sixty/tend/pull/892)).
- **A `review-reviewers` matrix leg no longer takes the others down with it.** Each leg gets its own PR branch name instead of sharing one derived from the run id ([#858](https://github.com/max-sixty/tend/pull/858)), a skipped init-tracking step doesn't cancel the matrix ([#877](https://github.com/max-sixty/tend/pull/877)), and dedup covers merged PRs and checks tend before filing upstream ([#891](https://github.com/max-sixty/tend/pull/891)).

### Documentation

- Scheduled-workflow intervals are described as a requested cadence: GitHub runs `schedule` triggers best-effort and drops ticks under load. ([#934](https://github.com/max-sixty/tend/pull/934))
- Every reserved `sandbox_env` key is named, with a test that fails when the list and the code diverge. ([#936](https://github.com/max-sixty/tend/pull/936))
- The marketplace description names Codex ([#863](https://github.com/max-sixty/tend/pull/863)); the release and consumers-search notes point at the harness-scoped action ref ([#894](https://github.com/max-sixty/tend/pull/894)); `site/README.md` no longer tells readers to start a dev server `wt` already started ([#952](https://github.com/max-sixty/tend/pull/952)).

### Internal

- `wt test` runs all four suites CI runs rather than `generator/` alone ([#896](https://github.com/max-sixty/tend/pull/896)), ruff covers every Python file ([#895](https://github.com/max-sixty/tend/pull/895)), the shell-script tests resolve `bash` and `jq` from the developer's PATH so the suite runs off the CI image ([#956](https://github.com/max-sixty/tend/pull/956)), and `notifications-check.sh`'s sweep, cleanup, and deferral layers get behaviour tests ([#948](https://github.com/max-sixty/tend/pull/948)).
- CI smokes the pinned Codex CLI surface, and `codex_version` moves off the alpha line. ([#923](https://github.com/max-sixty/tend/pull/923))
- Weekly pin refreshes: `claude_version` 2.1.226 ([#918](https://github.com/max-sixty/tend/pull/918)), `actions/cache` v6 in the Claude action ([#919](https://github.com/max-sixty/tend/pull/919)), `astral-sh/setup-uv` v9.0.0 in the generated `tend-install-test` workflow and the `setup:` example ([#921](https://github.com/max-sixty/tend/pull/921)), `actions/setup-node` v7 in the same example ([#924](https://github.com/max-sixty/tend/pull/924)), and the refs this repo runs itself ([#920](https://github.com/max-sixty/tend/pull/920)). `setup-uv` dropped its floating major, so `@v9` doesn't resolve — future bumps in a copied `setup:` block are full-version edits.
- A `claude_version` bump now skims the claude-code CHANGELOG for slash-command and `Skill`-tool handling. ([#933](https://github.com/max-sixty/tend/pull/933))

## 0.1.14

### Improved

- **`tend check` sweeps credential-holding environments rather than secret-holding ones**, and the check is renamed `credential-environments`. An environment holds a credential if it stores a secret *or* a job requesting `id-token: write` deploys to it, so a repo publishing through a trusted publisher no longer passes unexamined. A ref policy no longer counts as a gate under `release: published`, `repository_dispatch`, or `workflow_dispatch` with inputs, where a write-scoped actor supplies the run's payload and fires it at an admitted ref; only a required reviewer covers those. `id-token: write` outside any environment is reported on its own line. ([#815](https://github.com/max-sixty/tend/pull/815))

### Fixed

- **Generated workflows name the environment as `{name: tend, deployment: false}`, so a job no longer files a deployment record.** GitHub files one for every job that names an environment, against the run's own head — under `pull_request_target` that is the PR's head, so every push to every PR added a `<bot> deployed to tend` line to its timeline. The deployment-branch policy that gates the operational secrets is unaffected. `tend check` grows an `environment-deployments` check that fails a job naming the environment without it. ([#852](https://github.com/max-sixty/tend/pull/852), [#853](https://github.com/max-sixty/tend/pull/853))
- **`tend-mention` counts the bot's engagement outside `jq`.** `gh` applies `--jq` once per page, so a reduction inside a `--paginate`d call emitted one count per page; past 100 reviews or comments on one thread the variable held a multi-line value and the numeric guard below it errored, so the step fell through to `should_run=false`. The bot went silent on exactly the threads it had engaged with most, with nothing going red. ([#840](https://github.com/max-sixty/tend/pull/840))
- **The `review` skill ignores synthetic reply containers when reading the bot's own review records.** Replying to a review thread wraps the reply in a zero-body `COMMENTED` review anchored at the then-current HEAD, so all three guards derived from those records counted it: `LAST_REVIEW_SHA` advanced past commits nothing had reviewed, the already-posted check discarded a review the run had already formed, and the 422 recovery pointed at an unrelated reply. A record now counts only if it carries a body, owns a top-level inline comment, or is `APPROVED`. ([#835](https://github.com/max-sixty/tend/pull/835))
- **The review's second pass reaches a code-review skill again.** The built-in `/code-review` carries `disable-model-invocation`, so invoking it returned a tool-use error and the pass silently degraded to the manual review alone. The prompt is now a tend-owned `/tend-ci-runner:code-review`, which the Codex harness resolves too — it previously skipped the second pass entirely. ([#819](https://github.com/max-sixty/tend/pull/819))
- **`mark-notification-read` tolerates a transient run-metadata fetch failure.** The unguarded `gh api` call ran under `set -eo pipefail` in a step gated on `if: success()`, so a dropped request turned an otherwise successful run red. It now skips the cycle and leaves the thread to the scheduled `tend-notifications` poll. ([#843](https://github.com/max-sixty/tend/pull/843))
- **A `tend-outage` row names the trigger it points at.** `repository_dispatch` — the path every relayed review event takes — had no branch and recorded `N/A`, `workflow_run` discarded the id of the run it was dispatched to fix, and an absent field rendered as `#null`. ([#823](https://github.com/max-sixty/tend/pull/823))
- **The triage skill's `gh pr create` recipes substitute the issue number into the PR body.** Both blocks ended with a literal `#<issue-number>` while the commit message and title on the surrounding lines used `$ARGUMENTS`, so a run following them verbatim shipped the placeholder and left the issue unlinked. ([#844](https://github.com/max-sixty/tend/pull/844))

### Internal

- `claude-smoke` and the `tend-manual` environment it required are removed. It ran four times, all while the headless proxy harness was under construction, and CI's `test-proxy` job covers its deterministic half at the production-pinned mitmproxy. ([#820](https://github.com/max-sixty/tend/pull/820))
- The weekly bump rule covers third-party `uses:` refs. Dependabot has never run on this repo, and it reaches neither the composite actions nor `macros.yaml.j2`, which renders `actions/checkout` into every adopter's workflows. ([#814](https://github.com/max-sixty/tend/pull/814))

## 0.1.13

### Improved

- **The operational secrets move into a gated `tend` deployment environment.** Generated workflows name `environment: tend`, so `TEND_BOT_TOKEN` and the model credential are released only to a job whose ref the environment's deployment-branch policy admits, where before any workflow on any branch could read them. `tend check` grows an `environment` check (the policy must admit exactly the branches whose protection passes) and a `secret-environments` check (any other secret-holding environment needs a gate of its own), and `check --fix` creates the environment. Migration is per repo and manual, since a secret can't be read back: `tend check --fix`, then `gh secret set <NAME> --repo <repo> --env tend` for each operational secret, then delete the repo-level copies. ([#810](https://github.com/max-sixty/tend/pull/810))
- **`tend-mention` handles review events through a secretless relay.** A review or review-comment event runs on `refs/pull/N/merge`, a ref no branch policy can admit, so the triggered job now holds no secrets and re-posts only identifiers (`{kind, pr, id}`) as a `repository_dispatch`; the dispatched job re-reads the record from the API and applies the same engagement checks, so a forged dispatch gains nothing. ([#810](https://github.com/max-sixty/tend/pull/810))
- **`tend check` verifies that the bot cannot bypass the merge restriction.** Each `update` rule is traced to its ruleset and every bypass actor must outrank write — unknown role IDs fail closed, and a `bypass_actors` list GitHub withholds reports as a skip rather than a pass. The bot's own level is read from the `permissions` booleans instead of the legacy `.permission` string, which reports a maintain-role collaborator as `"write"`, and the preflight step re-proves the restriction as the bot on every run via `current_user_can_bypass`. ([#795](https://github.com/max-sixty/tend/pull/795))
- **The `claude-interactive` harness is removed**, leaving `claude` and `codex`. It existed to sidestep a metering change Anthropic paused and has not resumed, and the default `claude` harness now runs the same binary headless, so nothing selected it; `harness: claude-interactive` no longer validates. ([#804](https://github.com/max-sixty/tend/pull/804))

### Fixed

- **`tend-review` runs the adopter's `setup:` steps on the base tree, not the PR's.** Setup executes as the runner user, which holds sudo and the checkout PAT, so a fork's build backend or added dependencies ran with that access ahead of the sandbox; review now checks out the base tree, runs `setup:`, then lands the PR's tree with `clean: false`. Setup that must see the PR's own manifests belongs in `sandbox_setup:`. Adopters with no `setup:` generate byte-identical workflows. ([#806](https://github.com/max-sixty/tend/pull/806))
- **tend's uv no longer shadows the adopter's.** The proxy gets a pinned uv (new `uv_version` input) installed into `$RUNNER_TEMP` and addressed absolutely, and the sandbox step installs the Claude binary alone; skills needing `uvx tend@...` go through a wrapper that installs into `$HOME/.tend-uv` on first use. Before this an unpinned uv landed ahead of every PATH entry derived from the runner, so the process holding the PAT and the model credential started from whatever version happened to be there. ([#807](https://github.com/max-sixty/tend/pull/807))
- **The proxy readiness check waits for the port to accept a connection.** mitmdump writes its CA certificate before it binds the port and before it loads the addon, so the previous check could report the proxy up and launch the agent against a process that had already exited. ([#811](https://github.com/max-sixty/tend/pull/811))
- **A mid-flight check rollup no longer holds back the bot's approval.** The pre-APPROVE guard now separates a settled red from a `FAILURE` alongside checks still in flight — a cancellation cascade makes an `if: always()` merge-gate check resolve to `FAILURE` rather than `cancelled` — and polls to settlement before deciding. On a genuine terminal red with no prior substantive review it posts a brief COMMENT recording why approval is held. ([#798](https://github.com/max-sixty/tend/pull/798))

### Documentation

- **Corrected stale `claude-code-action` attributions** in the integration-test recipe and the `running-in-ci` skill. ([#793](https://github.com/max-sixty/tend/pull/793))

### Internal

- `review-reviewers.yaml` runs the default `claude` harness on a current pin. It was the last caller of `claude-interactive` anywhere, left at `0.1.9` by a rollback that only regenerated the generated workflows. ([#803](https://github.com/max-sixty/tend/pull/803))
- The weekly run gains a bump rule for the `mitmproxy_version` and `uv_version` pins, which dependabot can't reach (it updates `uses:` refs, never a `default:` under `inputs:`), and CI gains a `test-proxy` step that installs uv through `install-proxy-uv.sh` and starts mitmdump through `setup-sandbox.sh`. ([#811](https://github.com/max-sixty/tend/pull/811))
- Two `review-reviewers` Non-issues entries: a silent `tend-review` on a clean draft PR, and the `tend-triage` no-op when the bot's own tracking issue is created. ([#787](https://github.com/max-sixty/tend/pull/787), [#802](https://github.com/max-sixty/tend/pull/802))

## 0.1.12

### Improved

- **The default harness timeout rises from 3 hours (10800s) to 5h50m (21000s)** in both Claude harnesses (`claude/action.yaml` headless, `claude-interactive/action.yaml` PTY), leaving a 10-minute buffer under GitHub Actions' hard 6-hour job cap instead of cutting long sessions off at 3 hours. ([#790](https://github.com/max-sixty/tend/pull/790))

### Fixed

- **The bot no longer asks an upstream maintainer to do verification work it couldn't do itself.** When a check needs hardware or an environment CI doesn't have, the `running-in-ci` skill now escalates in order — do it yourself, add the capability to your own repo, ask a contributor, ask your own maintainer — and never hands the ask outward to someone reviewing the bot's change as a favor. ([#789](https://github.com/max-sixty/tend/pull/789))
- **`list-recent-runs.sh` fails loud on a transient `gh` API error instead of silently reporting zero runs.** A dropped `gh workflow list`/`gh run list` call previously read as a false all-clear that permanently skipped that window; it now retries with backoff and exits non-zero if every attempt fails. ([#784](https://github.com/max-sixty/tend/pull/784))
- **The notifications workflow tolerates a transient non-JSON response from the GitHub API** instead of failing the step outright. ([#780](https://github.com/max-sixty/tend/pull/780))

### Internal

- Bumped pinned `claude_version` to 2.1.220 in both Claude harnesses. ([#794](https://github.com/max-sixty/tend/pull/794))
- Bumped pinned `claude_version` to 2.1.215. ([#782](https://github.com/max-sixty/tend/pull/782))

## 0.1.11

### Improved

- **Adopters get levers to reach inside the Claude-family sandbox before the agent launches.** New top-level `.config/tend.yaml` keys — `sandbox_path` (dirs prepended to the sandbox `PATH`), `sandbox_env` (extra launch-env vars, reserved keys rejected), and `sandbox_setup` (commands run as the sandbox user before the agent starts) — cover cases runner-side `setup:` can't reach, e.g. `sandbox_path: ["~/.cargo/bin"]` for a cargo toolchain installed off the sandbox's fixed `PATH`. Claude-only; Codex already runs `setup:` directly on the runner. ([#768](https://github.com/max-sixty/tend/pull/768))
- **The sandbox `PATH` is derived from the runner's own `PATH`.** `setup-sandbox.sh` now translates each runner-home toolchain dir (`.cargo/bin`, `.dotnet/tools`, `composer/vendor/bin`, …) to its sandbox-home sibling and keeps it only if it exists and the sandbox UID can traverse it, replacing a hardcoded base `PATH` — so `/etc/skel`-seeded toolchains reach the agent automatically, with no per-language allowlist to grow. ([#767](https://github.com/max-sixty/tend/pull/767))
- **The bot may contribute to other repos on explicit invitation.** The `running-in-ci` skill's scope restriction now carves out an exception when a maintainer of the target repo asks for the contribution in-thread (or its published contributing policy welcomes it) and the contribution serves the bot's home repo — e.g. upstreaming a fix for a dependency bug it's working around. Inferred welcome (agent signals, an open "help wanted" label) isn't enough; the unsolicited-contribution default still holds otherwise. ([#770](https://github.com/max-sixty/tend/pull/770))

### Fixed

- **`tend-mention` skips the no-op session it used to spin up on the bot's own comments.** The bot's own PAT-based account isn't caught by the existing GitHub-App/Bot-account check, so its comments (e.g. gist-link updates on its own tracking issue) fell through to the engagement heuristics and spun up a session the self-loop guard could only exit after the fact. ([#751](https://github.com/max-sixty/tend/pull/751))
- **The bot now responds to actionable content in a review it left on its own PR**, instead of treating every self-authored review as a self-loop to exit silently — only a plain approval or a review between other participants still exits without acting. ([#762](https://github.com/max-sixty/tend/pull/762), [#775](https://github.com/max-sixty/tend/pull/775))
- **Duplicate `tend-outage` issues from a wide, concurrent-leg outage now self-heal.** When several matrix legs fail within the same jitter window, `report-failure.sh` settles briefly after creating an issue, lists every open `tend-outage` issue, keeps the lowest-numbered, and closes the rest as duplicates — convergent even when several legs race the same reconciliation. ([#744](https://github.com/max-sixty/tend/pull/744))
- **`list-recent-runs.sh` recovers completions from a dropped cron tick**, not just a delayed one, by anchoring its window to the previous *actually completed* run instead of assuming every scheduled tick fired — a dropped tick previously left that hour's runs unaudited with no visible error. ([#753](https://github.com/max-sixty/tend/pull/753))
- **The bot no longer appends a self-authored attribution sign-off** to PR/issue bodies or comments — the bot account already conveys authorship, and the harness action adds any needed footer automatically. ([#773](https://github.com/max-sixty/tend/pull/773))

### Documentation

- **The `weekly` workflow's example config now says it approves, not auto-merges, dependency updates** — a maintainer merges; the bot never does. ([#776](https://github.com/max-sixty/tend/pull/776))
- **Fixed the Codex session-log jq recipe for message content items**, which pointed at a stale `.payload.content[].input_text.text` path instead of selecting the `input_text`-typed item. ([#771](https://github.com/max-sixty/tend/pull/771))

### Internal

- Bumped pinned `claude_version` to 2.1.207. ([#774](https://github.com/max-sixty/tend/pull/774))

## 0.1.10

### Improved

- **The system prompt gains an explicit priority ordering.** A new `Priorities` section in the shared system prompt, loaded by every harness, ranks (1) being pro-social, (2) making the project excellent, and (3) helping individual users — so when an individual's workaround and the durable project-level fix pull apart, the bot foregrounds the durable fix. The triage skill adds a matching "apply the project lens" step before replying. ([#758](https://github.com/max-sixty/tend/pull/758))
- **The `tend-outage` failure reporter renders every entry as one table.** Follow-up failures on an open outage issue now append the same one-row `When | Run | Trigger` table the issue body uses, instead of a bespoke one-liner, so a single outage issue reads uniformly. ([#748](https://github.com/max-sixty/tend/pull/748))
- **Both Claude harnesses update to claude-code 2.1.201.** ([#755](https://github.com/max-sixty/tend/pull/755))

### Fixed

- **Bot commits and PRs are attributed solely to the tend bot.** Both Claude harness actions now set `attribution: {commit: "", pr: ""}` in the agent's settings, emptying Claude Code's auto-added `Co-Authored-By` commit trailer and "Generated with Claude Code" PR footer, and the triage, ci-fix, and review skill templates drop their hard-coded `Co-Authored-By` lines. ([#760](https://github.com/max-sixty/tend/pull/760))
- **`tend-mention` no longer runs a no-op session on the bot's own APPROVED review.** The bot's empty-body approval is terminal, but its `pull_request_review` event passed the engagement check (which counts that very review) and spun up a session with nothing to do. The verify job now skips when the review is the bot's own approval with an empty body — a bot review requesting changes, commenting, or approving with body text still fires. ([#749](https://github.com/max-sixty/tend/pull/749))

## 0.1.9

### Improved

- **PR review runs a `/code-review` pass alongside its manual checks.** The bundled `review` skill now pairs its manual read with a `/code-review` over the diff, with the effort tier scaled to how core the change is — peripheral or mechanical changes (docs, config, dependency bumps, test-only) get `low`/`medium`, core-logic changes get `high`/`max`. The "core" definition is left to each adopter's own guidance, so the bundled skill hardcodes no one project's components. ([#741](https://github.com/max-sixty/tend/pull/741))
- **The default harness timeout rises from 60 minutes to 3 hours.** Both Claude harness actions (`claude` headless and `claude-interactive` PTY) bump `timeout_seconds` from `3600` to `10800`, so genuinely long sessions finish instead of hitting the cap and surfacing as "Bot temporarily unavailable"; short tasks are unaffected. Codex has no harness-level timeout and is unchanged. ([#739](https://github.com/max-sixty/tend/pull/739))
- **The Recheck-Before-Posting guard catches a new directive, not just a duplicate.** The bundled `running-in-ci` skill now treats a comment that arrived mid-session as a possible maintainer follow-up — a correction or narrowed scope to fold into the same run — rather than only checking for redundant posts, and runs the re-fetch before ending the turn, not only before commenting. ([#738](https://github.com/max-sixty/tend/pull/738))
- **Both Claude harnesses update to claude-code 2.1.195.** ([#740](https://github.com/max-sixty/tend/pull/740))

### Fixed

- **Incremental PR review no longer leaks the base-merge delta.** The `review` skill's "what changed since my last review" pre-flight switched from a two-endpoint `A...B` compare to a three-dot diff with `git log --no-merges`, so a `Merge branch '<default>'` landing between review points no longer drags the entire merged-in base delta into the diff and makes the bot critique code the PR never authored. ([#735](https://github.com/max-sixty/tend/pull/735))

### Documentation

- **A composite-action comment drops a disproved security claim.** The surviving `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` comment no longer asserts that bubblewrap / the scrub knob "was hiding the model auth from the agent" — the evidence in [#637](https://github.com/max-sixty/tend/pull/637) showed Claude Code strips its own Anthropic credentials from bash subprocesses regardless of the knob. ([#737](https://github.com/max-sixty/tend/pull/737))

## 0.1.8

### Fixed

- **Bundled skills configure a git identity before committing in fresh worktrees.** The `nightly`, `running-in-ci`, and `review-runs` skills now set `git config --global user.name/email` (to the bot's noreply identity) before the bot's first commit. A `/tmp` worktree inherits no identity, so `git commit` previously failed with `Author identity unknown`, pushed an empty branch, and left `gh pr create` to error with `No commits between main and <branch>`. ([#730](https://github.com/max-sixty/tend/pull/730))

## 0.1.7

### Improved

- **Generated workflows pin `actions/checkout` to v7.** All generated workflows (and tend's own) move from checkout v6 to v7. The review workflow opts into v7's fork-PR checkout guard (`allow-unsafe-pr-checkout: true`), which otherwise refuses to check out a fork's `refs/pull/N/{merge,head}` under `pull_request_target` (the "pwn request" guard), so fork-PR reviews keep running. ([#725](https://github.com/max-sixty/tend/pull/725))
- **Both Claude harnesses update to claude-code 2.1.185.** ([#719](https://github.com/max-sixty/tend/pull/719))
- **The bot surfaces a blocking scope rule instead of silently routing around it.** When a `running-in-ci` scope restriction blocks the right action — e.g. engaging an existing upstream thread in another repo — the bot now surfaces the blocker on the triggering thread and offers either to take the upstream action on approval or to relax the rule via the consuming repo's `running-tend` overlay, rather than substituting a second-best local workaround without signaling it hit a wall. ([#717](https://github.com/max-sixty/tend/pull/717))

### Fixed

- **CI-poll loops fit the Bash tool's 10-minute cap.** The bundled `running-in-ci` poll recipes cap their `sleep` loops at 9 iterations and call the Bash step with `timeout: 600000`, so the harness no longer auto-backgrounds a longer loop and strands the gated follow-up (dismissing a stale approval, posting failure analysis). ([#695](https://github.com/max-sixty/tend/pull/695))
- **Nightly workflow-regen bases its worktree on an open PR, not branch-ref existence.** The `nightly` skill's regen step now bases on the `tend/update-workflows` branch only when an open PR rides it, and otherwise bases on `HEAD` and drops any leftover remote branch. A PR previously closed without merge no longer leaves a stale branch that inflates the diff, produces an inaccurate PR body, or defeats the no-value skip. ([#721](https://github.com/max-sixty/tend/pull/721))

### Documentation

- The codex `effort` value list in the README and the install-tend skill is corrected to `low | medium | high | xhigh`. ([#710](https://github.com/max-sixty/tend/pull/710))

### Internal

- Composite-action step bodies are de-duplicated into scripts under `shared/steps/`, and each harness action lives under a harness-named path. Generated workflows now invoke `max-sixty/tend/claude@X.Y.Z` (and `claude-interactive`) rather than the bare-root default; existing pinned refs keep resolving and the nightly regen stamps the new path automatically. ([#712](https://github.com/max-sixty/tend/pull/712))
- `review-reviewers` documents the `pull_request_review` self-trigger as expected (non-)behavior, and the `worker-deploy` comment corrects the live-stream count to two. ([#707](https://github.com/max-sixty/tend/pull/707), [#711](https://github.com/max-sixty/tend/pull/711))

## 0.1.6

### Improved

- **The default `claude` harness runs the official binary headless behind the credential proxy.** The root `action.yaml` was rewritten to run `claude -p` as a non-sudo `tend-sandbox` user behind the same credential-injecting mitmproxy the interactive harness uses, replacing the `anthropics/claude-code-action@v1` wrapper that handed the bot PAT and the Anthropic credential to the agent directly. Both credentials now live only in the proxy and never enter the agent's environment or disk; completion is the `claude -p` exit code. The action gains `claude_version`, `timeout_seconds`, and `mitmproxy_version` inputs and drops the unused claude-code-action passthroughs. ([#704](https://github.com/max-sixty/tend/pull/704))

### Internal

- Bundled skills replace guidance duplicated from `running-in-ci` — triage's recheck-before-posting and review-runs' read-only-mount workaround — with references to the canonical sections. ([#703](https://github.com/max-sixty/tend/pull/703))
- The `claude-smoke` workflow that exercises the headless harness end-to-end becomes `workflow_dispatch`-only, matching `interactive-smoke`. ([#706](https://github.com/max-sixty/tend/pull/706))

## 0.1.5

### Improved

- **Interactive harness isolates both credentials behind the proxy.** Phase 2 extends the credential-injecting proxy to the Anthropic model credential, so the sandboxed agent holds only dummies for both the GitHub PAT and the model token while the runner-owned proxy injects the real values per host. The agent toolchain now installs directly as the non-sudo sandbox user (dropping a ~200 MB per-run copy), and the proxy also injects the PAT for `raw.githubusercontent.com`. ([#686](https://github.com/max-sixty/tend/pull/686), [#683](https://github.com/max-sixty/tend/pull/683), [#684](https://github.com/max-sixty/tend/pull/684))
- **install-tend isolates each bot's auth in a per-bot `GH_CONFIG_DIR`.** Bot credentials live in a dedicated `~/.config/gh-bots/<bot-name>` dir selected per command and stored outside the OS keychain, removing the `gh auth switch` choreography that could strand a bot as the active account and 403 a maintainer's pushes. ([#688](https://github.com/max-sixty/tend/pull/688))
- **Interactive harness updated to claude-code 2.1.179.** The pinned `claude` binary resolves `--model opus` to Opus 4.8. ([#697](https://github.com/max-sixty/tend/pull/697))

### Internal

- Bundled skill refinements: nightly skips stamp-only workflow-regen PRs and scopes "Notable changes" to adopter-relevant entries, review-reviewers keeps an audit trail on empty-window cycles, and over-prescriptive guidance is reframed as examples and open frames. ([#693](https://github.com/max-sixty/tend/pull/693), [#692](https://github.com/max-sixty/tend/pull/692), [#689](https://github.com/max-sixty/tend/pull/689), [#690](https://github.com/max-sixty/tend/pull/690), [#675](https://github.com/max-sixty/tend/pull/675))
- tend-repo maintenance: a weekly task keeps the pinned agent binaries current, integration-fixture secrets reseed outside the sandbox, and the secret env-gating rejection analysis is recorded alongside a CLAUDE.md restructure. ([#696](https://github.com/max-sixty/tend/pull/696), [#685](https://github.com/max-sixty/tend/pull/685), [#687](https://github.com/max-sixty/tend/pull/687))

## 0.1.4

### Improved

- **Claude harnesses run with `bypassPermissions`.** The previous `dontAsk` mode hard-denies writes to Claude Code's protected paths (`.github/`, dotfiles), blocking autonomous fixes that touch those files. Everything the bot writes still lands through a reviewed PR. ([#677](https://github.com/max-sixty/tend/pull/677))
- **GitHub Releases publish on tag push.** The release workflow extracts the version's section from `CHANGELOG.md` and creates the release; 0.1.1–0.1.3 are backfilled. Nightly workflow-update PRs now summarize notable upstream changes instead of pasting a file list. ([#678](https://github.com/max-sixty/tend/pull/678))
- **install-tend triages an existing bot PAT before minting a new one.** The bot-token step runs the scope audit and routes to reuse, scope refresh, or first-time login. ([#680](https://github.com/max-sixty/tend/pull/680))
- The review skill checks the PR's check rollup before approving, so visible CI failures aren't rubber-stamped. ([#667](https://github.com/max-sixty/tend/pull/667))

### Fixed

- The interactive harness passes GitHub Actions context env vars (`GITHUB_RUN_ID`, `GITHUB_REPOSITORY`, …) into the sandbox; skill recipes for run self-reference and URL construction depend on them. ([#664](https://github.com/max-sixty/tend/pull/664))

### Documentation

- README clarifies that the weekly workflow approves dependency PRs rather than auto-merging them. ([#673](https://github.com/max-sixty/tend/pull/673))

### Internal

- Skill refinements across running-in-ci, triage, and ci-fix: end the turn only when work is shipped, defer test suites to PR CI, split CI monitoring into gated/ungated cases, label transient-tracker issues `tend-outage`, and carve out bot-authored machine-report issues. ([#661](https://github.com/max-sixty/tend/pull/661), [#671](https://github.com/max-sixty/tend/pull/671), [#669](https://github.com/max-sixty/tend/pull/669), [#670](https://github.com/max-sixty/tend/pull/670), [#666](https://github.com/max-sixty/tend/pull/666))

## 0.1.3

### Improved

- **Interactive harness isolates the GitHub PAT.** The agent runs as a non-sudo `tend-sandbox` user; the PAT lives only in a local credential-injecting proxy that adds it for GitHub hosts, so it never enters the agent's environment. ([#652](https://github.com/max-sixty/tend/pull/652))
- **Prior-run context recall.** The bot recalls context from earlier runs on the same issue or PR instead of starting cold each invocation. ([#649](https://github.com/max-sixty/tend/pull/649))
- tend now dogfoods the `claude-interactive` harness for its own review/mention/triage/ci-fix workflows. ([#622](https://github.com/max-sixty/tend/pull/622))

### Fixed

- **Worker reliability:** throw on Search failures instead of caching an empty payload, return 503 (not a 200 all-zero payload) on cold-cache failure, and share the `/activity` payload across colos via a KV tier. ([#648](https://github.com/max-sixty/tend/pull/648), [#650](https://github.com/max-sixty/tend/pull/650), [#653](https://github.com/max-sixty/tend/pull/653))
- Site `liveData` polling self-schedules so ticks can't overlap. ([#655](https://github.com/max-sixty/tend/pull/655))
- Mention workflow skips no-op sessions for undirected bot comments. ([#608](https://github.com/max-sixty/tend/pull/608))
- `review-reviewers` pre-creates the monthly tracking issue to eliminate a matrix race. ([#657](https://github.com/max-sixty/tend/pull/657))

### Internal

- Skill refinements across running-in-ci, notifications, review-runs, ci-fix, and running-tend; dead-input and template cleanups in the actions and generator.

## 0.1.2

### Improved

- **`claude-interactive` harness.** A PTY-supervised alternative to the Agent SDK: runs the official `claude` binary under a `script(1)` supervisor with a Stop-hook sentinel. ([#609](https://github.com/max-sixty/tend/pull/609))
- **Per-workflow harness override.** Trial a different harness (and matching model) on one workflow at a time. ([#612](https://github.com/max-sixty/tend/pull/612))

### Fixed

- Mention workflow uses `comment.updated_at` so edit events report accurate queue delay. ([#595](https://github.com/max-sixty/tend/pull/595))
- Interactive harness: token-usage jq parser double-iterator fix, and the `-newer` filter dropped from the session-JSONL parser. ([#616](https://github.com/max-sixty/tend/pull/616), [#614](https://github.com/max-sixty/tend/pull/614))

### Internal

- Skill hardening: close the env-filter loophole for `ALL_INPUTS` secrets, recheck PR state before pushing follow-up commits, raise the bar for repo-overlay PRs, and trigger upstream-bot rebases instead of manual conflict resolution. ([#599](https://github.com/max-sixty/tend/pull/599), [#573](https://github.com/max-sixty/tend/pull/573), [#604](https://github.com/max-sixty/tend/pull/604), [#605](https://github.com/max-sixty/tend/pull/605))

## 0.1.1

### Internal

- Skill refinements: a weekly integration-test recipe and a release-workflow fix. ([#590](https://github.com/max-sixty/tend/pull/590), [#589](https://github.com/max-sixty/tend/pull/589))
