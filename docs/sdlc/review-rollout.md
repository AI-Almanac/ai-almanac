# Review coverage and staged protection

## What counts as reviewed

The `claude-review` workflow has independent general, frontend and security jobs.
The final `review-complete` check verifies coverage. Critical and Major findings
on changed lines still require resolved threads. A complete review can have findings.

On a PR to develop the general job checks changed code and tests. Ordinary
Markdown, docs, fixtures and generated files are exempt. Changes to review
instructions are in scope. Security review includes the Python runtime,
shared packages, browser authentication, dependency manifests, container
build inputs, scripts, CI and deployment configuration. Main
hotfixes get security review only. A develop-to-main promotion is exempt.

The frontend job takes all eligible web files including tests when runtime
changes reach 100 added plus removed lines, touch a high-risk path or dependency
manifest, or change interaction, rendering or reactive code identified in
`scripts/review.mjs`. This initial threshold controls seat use. Inspect missed
triggers and costs before adjusting it. The first passes allow at least 50,
30 and 40 turns for general, frontend and security respectively. Each role
can make one follow-up with a minimum allowance of 40 turns. For larger
reviews, each pass allows one turn per file in its current scope plus ten
turns for context and reporting, capped at 100. A short evidence field or finding description
sends just that file back for review and preserves the other valid entries
and findings. Only source search and reading are enabled for the models.
The workflow handles API writes and keeps the raw transcripts private.

Each role starts from its last complete bot-authored report on the same
merge base. No role borrows another's marker. The validator checks the head,
role, paths, changed line references and coverage evidence. It retries just
outstanding paths, or the full scope after an unusable report. Unfinished
coverage fails the job without a marker. The next run recomputes from the
last complete head, so even an untouched omission stays in scope. A rebase,
unavailable ancestor, changed merge base or legacy marker triggers full review.
The wider security scope uses a new marker so existing PRs get one full
security pass without discarding completed general or frontend reviews.
The digest detects accidental edits. The author check is the trust boundary.
A valid citation cannot prove the model understood the code.

## Verification before enforcement

1. Deploy the workflow and helper scripts while both checks remain advisory.
   If the target predates the validator, the workflow verifies pinned hashes
   of the two helpers and rubric before using them. Remove this bootstrap
   exception after promotion to main. Targets with the validator always
   use the trusted base revision. Missing or mismatched helpers fail closed.
2. On fresh PRs verify the following cases in actual Actions runs. Inspect
   the head SHA, reviewer comments, inline threads and job summaries. Confirm
   the pinned action accepts the source restrictions and returns structured
   results with the configured seat. Test a failed review and rerun before
   requiring the completion check.

| Case | Expected result |
| --- | --- |
| Ordinary docs or generated files only | Both checks report. No model call for an empty scope. |
| Draft, then ready | Explicit draft exemption, then a fresh evaluation on ready. |
| Title or description edit | A separate `review-metadata` check leaves the source review and its result alone. Changing the target branch still evaluates the PR. |
| Same-repo UI and server changes | All three roles when the UI trigger matches, plus browser checks for web changes. |
| Partial, malformed or absent report | One follow-up. Remaining gaps fail without advancing the marker. |
| Same-head rerun, new push, force push | Reuse identical bot threads from the same head after a partial publication. Skip completed roles, inspect the delta, or restart from the full diff as appropriate. A stale head fails. |
| Fork | Explicit exemption from AI, no reviewer credentials. CI runs read-only subject to repository approval. Arrange human review. |
| Dependabot PR and bot-authored head | Exempt even on a title edit. A human-authored head is evaluated again. |
| Claude push or formatting fixup | Claude synchronizes normally. The autofix job dispatches CI and review on its new branch head. Verify both checks on that SHA. |
| Unknown bot or missing credentials | No implicit success. Investigate the actor or token and rerun on a trusted head. |

3. Check the effective rules and app IDs again. On December 15, 2026,
   develop required PRs and thread resolution, blocked force pushes and
   deletion, and had no required statuses. Ruleset 19632849 had both an
   organization-admin and a user bypass. The checked-in template does not
   capture the live user bypass. **Do not import it over the live ruleset.**

```bash
gh api repos/AI-Almanac/ai-almanac/rules/branches/develop
gh api repos/AI-Almanac/ai-almanac/branches/develop --jq .protection
gh api repos/AI-Almanac/ai-almanac/rulesets/19632849
gh api "repos/AI-Almanac/ai-almanac/commits/$HEAD_SHA/check-runs" \
  --jq '.check_runs[] | [.name,.app.id,.conclusion]'
```

4. Only after explicit approval, preserve the current rules and bypass actors
   and add `check-and-test` first. Verify a fresh passing and failing head.
   Then add `review-complete` after the same checks. Confirm GitHub Actions
   app ID 15368 for both. The target template also requires an up-to-date
   branch. Confirm that choice as part of approval. Save the previous
   ruleset before each step. Roll back only the newly added requirement
   if it blocks legitimate merges. Keep thread resolution in place.

Neither workflow path-filters PR events at the workflow level. GitHub can
still suppress entire workflows for skip directives, merge conflicts or
pending approvals. An absent required check stays pending. Resolve conflicts,
approve eligible fork CI, or push a new commit without a skip directive.
For a same-repo head with deployed workflows, dispatch on that exact branch
if needed. Rerun an existing failed run for transient failures.

```bash
gh workflow run ci.yml --ref "$HEAD_BRANCH"
gh workflow run claude-review.yml --ref "$HEAD_BRANCH" -f pr="$PR_NUMBER"
```

## Reproducing the evidence

Run from a full checkout with Pixi and jq. The historical tests use the
squash commits for #416, #422 and #423. They exercise scope and deliberately
incomplete synthetic reports. No model quality score follows from these tests.

```bash
pixi run node --test scripts/review.test.mjs
pixi run -e dev pytest tests/test_review_workflow.py
pixi run node evals/review/prepare.mjs 423 frontend
```

For a blind evaluation, repeat the export for each case and role (general or
frontend). Give a fresh source-only reviewer **only** the exported directory,
the instructions and schema inside its `.pr-review` folder, and the same turn
cap. No repository history, PR discussion, grading file or posting tools.
After collecting responses, compare against `evals/review/cases.json`. Record
coverage, citations, missed work, unsupported claims, turns and follow-up
success separately. Never post replays on the historical PRs.

```bash
pixi run build-web
pushd web
pixi run npm exec -- playwright install chromium --only-shell
pixi run npm exec -- playwright test performance --workers=1
popd
```

Set `BASELINE_BUILD` to an absolute path to a separate develop web build for
the comparison. CI builds both on the same runner. The test uses the built
workspace, Chromium, a local basemap style, synthetic API responses, 9,600
cells per field, two issue dates, three rainfall models and two onset blends
plus climatology. It checks hover, wheel zoom, drag, Products during movement,
stack/grid switching, forecast and window switching, and repeated open/close cycles. Extra forecast reads,
excessive context creation or resizes, and lingering canvases or workers are
gated. Frame interval p95, long tasks and Products latency are diagnostic.
The table includes the observed frame counts for each p95. Hover covers
three sweeps of 32 pointer steps. Pan and zoom use 12 wheel events and 60 drag steps.
A missing baseline is reported separately. These timings include browser
automation and software graphics. Collect repeated runs on comparable runners
before proposing a timing threshold.
