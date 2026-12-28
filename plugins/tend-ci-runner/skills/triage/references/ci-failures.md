# CI failure reports and their causes

When a watched workflow fails on a watched branch, the generated `tend-ci-failures` workflow opens a **report** with the bot token: an issue labeled `tend-ci-failure`, at most one open per workflow, branch and triggering event. Opening it starts ordinary issue triage. The report's session closes it once its failures are diagnosed (step 6), and the next failed run files a new report, which starts triage again; earlier reports keep their diagnoses (step 3). A failed run while the report is open only adds a comment: a running session reads it, and when none is running, because a session failed or left a failure without an owner, `/tend-ci-runner:nightly` revisits the report. A passing run closes an open report; its linked repair issues and PRs keep their own lifecycle. A passing run alone does not establish that a durable cause is fixed.

A report's session diagnoses its failures, then fixes them directly or fans out distinct causes into ordinary **cause issues** whose creation starts their own triage sessions. Choose the route that makes useful repair progress, weighing the investigation already done and whether separate sessions can advance independent work. An issue or repair PR owns each durable cause beyond the report's closing. A cause can affect several reports; link its owner from each diagnosis without a parent hierarchy or its child limit. `/tend-ci-runner:nightly` restarts stalled cause issues and continues stalled bot PRs.

## A report

Load `/tend-ci-runner:ground-claims` before reading the failures.

1. **Read what is new.** This session owes the runs the report and its comments name since the last triage diagnosis, or all of them when it has none. Automated run-record comments are evidence, not diagnoses, even though both are authored by the bot. Work from the newest; an older run matters only for a failure the newest doesn't show. A closed report needs nothing.

   ```bash
   gh issue view <report> --json state,body,comments
   gh run view <run-id> --json conclusion,jobs,url
   gh run view <run-id> --log-failed  # save it if truncated; read the deciding diagnostic
   ```

2. **Group the failures into causes.** A cause is one mechanism that one fix addresses: several failing tests can share one, and one job can hold several. Establish each current failure per **Claims of recurrence** in `/tend-ci-runner:ground-claims` before matching it to earlier work.

3. **Find each cause's existing owner.** Read the shared inventories once for this diagnosis and reuse them across causes, updating them as this session files or links work:

   ```bash
   gh pr list --state open --limit 200 --json number,title,headRefName,author
   # earlier reports for this lane, with their diagnoses and linked causes
   gh issue list --label tend-ci-failure --state closed --search "<workflow> in:title" \
     --json number,title,closedAt --limit 20
   ```

   For each cause, match evidence per **Claims of recurrence**, not titles or run ids. Search for owners the shared inventories do not identify:

   ```bash
   # <term>: a failing test or job name, or a distinctive phrase from the error;
   # search matches titles and bodies, so run one per term. Use a test's complete
   # name: search matches a snake_case identifier only as a whole word, so a
   # prefix of it finds nothing
   gh issue list --state all --search "<term>" --json number,title,state,author --limit 100
   gh pr list --state closed --search "<term>" --limit 100 --json number,title,state
   ```

   Candidates include causes linked in this or other reports' diagnoses, and issues and PRs of any author. A closed PR a maintainer rejected ends that cause's work here: read the closure's rationale, and don't re-derive the fix. Recheck ownership before filing new work, following `/tend-ci-runner:open-pr`'s dedup recheck for a PR.

4. **Act on each cause.**
   - **An open issue or PR owns it.** Post there only evidence its thread lacks, per `/tend-ci-runner:post-to-github`.
   - **A closed cause recurs.** Reopen its cause issue with the new run as evidence. If only a merged repair PR exists, use it as diagnosis evidence and treat the recurrence as unowned work below.
   - **Transient**: infrastructure rather than anything the project's code does, such as runner-disk corruption, an isolated network blip or an upstream incident since resolved, with the same path passing on runs around it. File nothing; the report's comment carries the diagnosis. Earlier transient diagnoses of the same shape are leads, not proof. A reproducible project or upstream defect stays durable even when it first appeared today or some reruns passed, and a cause you can't place as transient is durable. A re-run of the report's runs that fails after the report closes files a new report and another triage, so run any re-run worth its cost before closing, per **Rerunning failed jobs** in `/tend-ci-runner:monitor-ci`, and diagnose its result here. A failure the same conditions would repeat, such as a runner never acquired during a capacity shortage, is rarely worth one: leave its coverage to the branch's next run and name the unverified jobs in the diagnosis.
   - **Nothing owns it.** Repair it here per `/tend-ci-runner:fix-a-bug`, or delegate it by filing a cause issue per `/tend-ci-runner:open-pr`. A direct repair PR is the owner; it needs no extra cause issue. Link the report in its body, using the closing-keyword rules in `/tend-ci-runner:open-pr` when work remains. For a delegated cause, title its issue for the failure (`test_merge_order: <short cause>`) and label it `tend-ci-cause`. Write the body for whoever fixes it: the failing tests or jobs, the deciding error, the runs that show it, the diagnosis so far, and the line `Cause of a failure tracked in #<report>.`

     ```bash
     gh label create tend-ci-cause --color fbca04 \
       --description "A root cause of a CI failure report" 2>/dev/null || true
     gh issue create --label tend-ci-cause --title "<title>" --body-file "$TMPDIR/cause.md"
     ```

     Report triages of other lanes run concurrently and can file or repair the same cause between step 3 and here. As the last step before `gh issue create`, recheck the open cause issues and PRs, matching locally rather than through the search index:

     ```bash
     # <term>: the complete failing test or job name the cause issue would carry
     match='.[] | select((.title + .body) | contains($t)) | {number, title}'
     gh issue list --state open --label tend-ci-cause --limit 200 --json number,title,body | jq --arg t "<term>" "$match"
     gh pr list --state open --limit 200 --json number,title,body | jq --arg t "<term>" "$match"
     ```

     A match is a candidate, not an owner: one test or job can fail for different causes. Read each matching issue or PR and match its evidence per **Claims of recurrence**, as in step 3. Treat it as the open owner above only when that evidence shows the same cause; otherwise file.

5. **Record the diagnosis on the report.** Name the runs diagnosed and link each cause's issue or repair PR, or explain its transient resolution. Leave unfinished diagnosis or repair with a durable owner rather than only in the report, which closes once diagnosed. If creation is refused, follow **Creation allowance** in `/tend-ci-runner:open-pr` and record what remains unowned; do not count it as handled. This comment tells the next session which runs are handled, including when their causes were already linked. When no run or evidence is new, there is nothing to record.

6. **Close the diagnosed report.** Re-read the report and diagnose any run that arrived after the ones you read. Then, once the runs this session owes (step 1) are diagnosed and each of their failures has an owner, a transient resolution or work a maintainer ended (step 3), close it (`gh issue close <report> --reason completed`); the next failed run files a new report. A repair merged into the report's branch owns the failures it addresses in runs that predate it, until a run that includes it fails the same way, which step 4 treats as a recurrence. Don't keep the report open to wait for a run to confirm a repair. Leave it open while a failure has none of these, so `/tend-ci-runner:nightly` sees unhandled work.

## A cause issue

A cause issue is labeled `tend-ci-cause`, and its body names its report. It is a bug report whose reproduction starts from its runs, and triage's steps 3 to 6 apply with these specifics.

- **An existing fix.** Follow **Share ownership of a proven cause** in `/tend-ci-runner:fix-a-bug` when evidence connects this issue to other reports or an existing repair.
- **Reproduce** with the test commands from the project's instruction files. Apply **Reconcile existing work** in `/tend-ci-runner:triage` to evidence of resolution.
- **Fix** per `/tend-ci-runner:fix-a-bug`, at the level the cause lives, after searching for the same pattern elsewhere. Before `gh pr create`, follow **Dedup recheck immediately before `gh pr create`** in `/tend-ci-runner:open-pr`. Use **Closing keywords** there so a partial repair leaves its unfinished cause open.
- **Several causes in one issue.** A cause issue filed before its failures were diagnosed can hold several causes. Work all of them in this session, running independent ones in parallel subagents, or file a distinct unowned cause as its own cause issue per **Nothing owns it** in step 4 of **A report**; filing it starts that cause's own triage session.
- **Unfinished diagnosis or verification.** Follow **Retain engineering ownership** in `/tend-ci-runner:fix-a-bug`.
