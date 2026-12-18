# Blending implementation plan

Proposed 15 December 2026. This follows the [original integration proposal](../onset-blending-haiyang-integration.md)
and covers the weekly blend and the optional day-level forest.

## What a forecaster should be able to do

1. Choose the study area, issue dates and local definition of onset. See which
   models can contribute rainfall and which can also be evaluated on their own.
2. Compare candidate blends on the same historical forecasts. Choose a formula
   using cross-validation, then assess the selected blend on untouched seasons.
3. See where and when the blend improved on climatology, how often predicted
   events occurred and which inputs actually contributed.
4. Use the selected blend for a live forecast or schedule with the same scientific
   settings. Reopen the run later and understand exactly what was tested.

Keep the current single-formula **Train blend** path. Put advanced choices in
the workspace and offer the same choices through the assistant. No existing
blend, forecast or schedule should change when these features ship.

## Delivery order

The numbered items describe the work in each phase. Group them into pull
requests as implementation proceeds, splitting where review or rollout
requires it. Phase 1 combines improvements to existing results with changes
to how new runs score individual models. The final phase covers work in
the package repositories.

| Phase | Deliverable | Depends on |
| --- | --- | --- |
| 1 | Correct score labels, partial results and dates | Existing artifacts and pinned packages |
| 2 | Annual results, training details and day-level controls | 1 for date and count semantics |
| 3 | Matched comparisons, historical forecasts and reliability | 2 for shared results and run settings |
| 4 | Compare formulas and train the chosen blend | 3 for comparable scores |
| 5 | Local onset definitions, climatology periods and model horizons | 1–3, can proceed alongside 4 |
| 6 | Common grids and additional administrative areas | 5 for thresholds and input coverage |
| 7 | Further evaluation methods and configurable lead intervals | Relevant earlier phases and package changes |

Three choices deserve scientific review with the example runs before release.
Item 2 treats the reference date as the first eligible onset. Item 4 distinguishes
missing observations from evidence of no onset. Item 5 keeps Traditional
Climatology as the initial comparison while making Conditional Climatology
selectable. Record the agreed definitions in the run summary and fixtures.

## Evidence to turn into regression tests

The review used AI-Almanac `f2269762`, `onset_blending-adm3` at `0a216aa4`
and `onset-forest` at `61a7f5a`. Check the [local source pin](../../src/ai_almanac/envs/manager.py),
[forest dependency](../../src/ai_almanac/envs/blending.pixi.toml) and
[shared workflow](../../modal/blending_app.py) together before changing them.
These local runs used synthetic inputs to check software behavior. Assess
forecast quality separately on historical data.

| Fixture | Observed in the review | Required regression check |
| --- | --- | --- |
| 12 locations, 3 issues, 6 cross-validation years and 1 true holdout | 252 scored rows, 84 location-years | Show both units correctly and account for all seven years |
| 12 cases with no week 1 or week 3 events | The web parser dropped the model despite valid overall scores | Keep the model, map and other leads |
| 8 mm daily, May 18 issue, May 1 search start, reference dates May 20, June 1 and June 8 | Observations followed the reference, individual fixed-cutoff forecasts stayed at June 2 | New runs agree on the earliest eligible onset in all three cases |
| Additive and interaction formulas evaluated together | Both scored 252 cases | Verify identical case keys, including after introducing missing inputs |
| 15-day rainfall-only member alongside a 45-day member | Weekly formula resolution kept 252 rows, the current forest filter would keep zero | Keep usable rows and report unavailable predictors precisely |

Add a deterministic, small input generator and expected summaries to the test
suite. Exercise both training functions in the managed blending environment.
Keep the [NetCDF preprocessing check](../../tests/test_blend_fixture_smoke.py)
separate from the [synthetic training and scoring checks](../../tests/blending_smoke.py).

## Phase 1 — Make the current results trustworthy

### 1. Keep partial scores and label the sample correctly

- In [the summary parser](../../web/src/lib/components/blend/blend-summary.ts),
  make AUC nullable overall and by lead. Render unavailable values as gaps.
  A missing metric must not suppress another metric, an entire model or the map.
  Match the assistant's handling of missing values and explain why AUC can be
  undefined when a lead has no events or no negatives.
- Call the package's `n` **forecast cases** in the table, map, tooltip, export
  and assistant. A case is one location and issue date with a scored outcome.
  Show distinct locations, years and issue dates only when measured. Revisit
  the low-count map warning so multiple issues cannot masquerade as independent
  seasons.
- [Workspace headlines](../../src/ai_almanac/server/services/workspace_summary.py)
  currently use only `cv_holdout_years` for a pooled weekly score. Identify the
  blend, reference and both kinds of years. Prefer scored years from annual
  rows. If only configured years are available, label them as planned.
  Preserve gaps in non-contiguous year lists.

**Acceptance.** Exercise the first two fixtures in the TypeScript parser, server
summary, workspace and assistant. An old run with a missing yearly file still
shows its pooled scores without claiming every planned year was scored.

### 2. Align the observation, forecast and issue calendars

Proposed scientific default for new runs: use the same earliest eligible onset
for observations and individual raw and calibrated forecasts. Today the
package takes the later of the search start and reference for observations,
while the member comparison silently falls back to June 2. The default weekly
formula uses rainfall and climatology. The June 2 discrepancy directly affects
member comparisons.

- Distinguish **First issue date**, **Last issue date** and **Earliest onset
  date** in setup and results. Preserve the existing request names
  `cutoff_month_day`, `issue_end_month_day` and `ref_onset_month_day` and
  accept the old `mok_month_day` alias. Explain that an issue can precede
  the first eligible onset. Remove the promise of a separate
  “onset before reference” score.
- Resolve explicit inputs, then [workspace defaults](../../src/ai_almanac/server/services/workspace_settings.py),
  then platform defaults. Preserve May 1, July 31 and June 1 for an ordinary
  unconfigured season. For a later start with no reference, propose the later
  of June 1 and the first issue, and show it before submission. Reject an
  explicit reference before the start. Allow onset after the last issue.
- Supply the same eligible date to observed processing and the package's
  `fixed_cutoff_month_day`. Pass the last issue through training as well as live
  scoring. Reject reversed issue ranges before staging files. Keep the current
  single-calendar-year limit and avoid seeding partial dates from a winter season.
- Freeze the resolved dates and date semantics in the job, cache keys and
  forecast snapshot. Preserve the old behavior when replaying an unversioned
  job. When copying one into a new run, disclose the changed comparison dates.
  Existing schedules retain their original blend. A change to the workspace
  season can narrow the issue period for a new forecast without redefining the
  onset rule used for training.

**Acceptance.** Reproduce the three reference dates above through the real
observation and member processors. Train an August–October season, verify
the first and last issue in a subsequent forecast and reject a cross-year
blend. Replay a pre-change blend and confirm unchanged scoring inputs.

## Phase 2 — Make results and run settings accessible

### 3. Share one yearly results view and explain what was fitted

- Extract the annual table from [BlendOutputs](../../web/src/routes/blends/BlendOutputs.svelte)
  into [BlendResults](../../web/src/lib/components/blend/BlendResults.svelte).
  Render it once in each host. Use the existing `blend-summary?table=yearly`
  response for absolute Brier score, ranked probability score and AUC. Mark
  true holdouts, cross-validation years and grouped forest folds. Refresh when
  the separately trained forest finishes. Offer the same summary to the assistant.
- Build a small typed training summary from `formula_sample_support*.json`,
  `manifest.json`, the saved settings and final coefficient CSV. Show requested
  and effective formulas, dropped terms, required predictors, exclusions by
  cause, outcome counts and actual training years. Separate formula exclusions
  from missing outcomes and earlier spatial filtering. A missing file means
  information is unavailable.
- Offer coefficients by outcome and predictor in advanced details. Explain
  scaling and interactions. Coefficients are not model percentage shares.
  Export the forest's retained features, omitted empty columns, imputation
  medians, settings and fold membership from the training process for new runs.
  Preserve downloadable originals.

**Acceptance.** Compare the rendered numbers with both annual CSVs and the
formula JSON. Cover old weekly-only runs, an incomplete forest, malformed
optional diagnostics, a failed forest and late publication without a reload.

### 4. Give users control over day-level training

- Expose the existing `train_day_level_blend` opt-out where the deployment
  offers the forest. Preserve omission as “use deployment default” and retain
  explicit false through assistant drafts, copy, retry and submission. Show
  estimated fits and whether the two blends use different fold sizes.
- Round-trip all existing forest fields plus missing-onset policy, predictors
  per split (square root or all) and random seed. Keep worker counts managed.
  Encode “all” distinctly from “unset” because the package uses `None` for all.
  Preserve the default of counting no onset as later, offer exclusion, and
  distinguish genuinely missing observations from an observed season without
  onset before assigning a target. Carry observation coverage through preprocessing.
  Exclude unknown outcomes from verification. Report how many rows each policy
  affects and explain any difference between training and scoring targets.
- Share the resolved settings across [submission](../../src/ai_almanac/server/services/job_submission.py),
  [assistant configuration](../../src/ai_almanac/server/services/blend_state.py),
  [workspace actions](../../src/ai_almanac/server/services/primitives/runs.py),
  [setup and retry](../../web/src/lib/workspace/setup-start.ts) and the
  [form](../../web/src/lib/components/blend-setup/blend-form.ts). Show the
  choices in the approval preview and saved run.

**Acceptance.** Verify UI and assistant requests produce the same stored
configuration. An explicit opt-out starts no forest. Disabled deployments
reject an explicit opt-in. Repeating a seeded fit gives the same predictions.

## Phase 3 — Compare forecasts on the same evidence

### 5. Compute comparable scores and expose the reference choice

- Extend the evaluator at the point where it still has predictions for the
  blends, individual models and both climatologies. Save compact aggregate
  tables by year, split, lead and location. Use stable location and issue date
  keys, reject duplicates and count exclusions. Include a fold identifier and
  separate training years from test years. Never infer a match from equal counts.
- Calculate comparisons on common cases. Separate cross-validation, true
  holdout and combined scores. Recompute pooled skill from matched losses
  using `1 − model loss / reference loss`. Return unavailable for a zero or
  missing reference. Recompute pooled AUC from predictions. Do not average
  yearly AUCs or skill ratios. Verify the package's treatment of earlier
  probability mass for unconditional climatology when reproducing RPS.
- Keep Traditional Climatology as the initial reference. Offer Conditional
  Climatology on the same cases. Apply the selection consistently across
  the summary, lead chart, map, exported captions and assistant. Include
  individual raw and calibrated models on the map. Add absolute scores,
  AUC difference with explicit units and the optional Pietra statistic in details.
- Extend [summary merging](../../src/ai_almanac/server/services/blend_summaries.py)
  and [map scoring](../../src/ai_almanac/server/services/blend_cells.py) so a
  late forest uses its matched baseline. Retain original scores on legacy
  runs. Where matching cannot be verified, limit comparisons and say why.

**Acceptance.** Compare against hand-computed losses on different-sized
years and equal-sized samples with different dates. Test zero baseline loss,
missing leads, grouped folds and both grid and named-area maps. Switching
the reference must not change the underlying absolute scores on a fixed sample.

### 6. Show historical forecasts and reliability

- During training, derive probability bins with case counts, mean predicted
  probability and observed frequency for each split, lead and model. Keep
  empty bins empty. Display calibration curves alongside counts. Export
  Platt calibration coefficients and identify folds that used raw forecasts
  because calibration lacked data. The pinned evaluator needs instrumentation
  for that fallback information.
- Publish compact, date-indexed historical predictions for the selected
  blends and references. Let a forecaster pick a past issue and place, see
  the observed outcome and compare predictions with climatology. For the
  forest, include cumulative onset probability through each day and the
  probability remaining after day 28. Keep “later” separate from a calendar date.
- Reuse the forecast map's controls with explicit historical labels. Fetch
  one issue or location at a time. Derive large outputs in the trusted runner.
  The web server and browser should never unpickle training artifacts.

**Acceptance.** Check probabilities sum to one including “later”, cumulative
curves never decrease, days 1–7 sum to week 1 and reliability bins reconcile
with eligible cases. Verify sparse bins, missing outcomes and a forecast made
before the earliest eligible onset. Measure storage and request sizes on a
representative large region before enabling historical maps by default.

## Phase 4 — Compare formulas before committing to a blend

### 7. Run a comparison using cross-validation alone

Offer additive, interaction, user-defined and leave-one-model-out formulas.
Preview predictors, formula expansion, expected fits and warnings before
submission. Validate names and supported terms against the selected models.
Keep the single-formula override working. Use the same scientific inputs and
case set across candidates, including the ablations. Report any cases lost
by requiring all candidate predictors.

Use the package's named formulas in one evaluation. Exclude true holdouts
from comparison, calibration, climatology fitting and model selection. Show
gains or losses when each model is omitted, plus annual variation and
coefficient stability from fold fits. Do not expose a comparison as a
forecastable trained model.

Keep the split explicit in the workflow. For example, with 2015–2020 as
training and cross-validation years and 2021 reserved, every candidate gets
six validation years. A 2018 fold trains on the other five. No candidate
sees 2021 scores, including through downloads or the assistant. The selected
formula trains on all six years and is then tested on 2021.

### 8. Train the chosen formula for operational use

**Train selected blend** creates a new run linked to the comparison. Freeze
the candidate, source versions, case policy and year split. Reuse compatible
intermediates. Record any change in usable cases when fitting just the selected
formula. Score the selected blend on untouched seasons and fit operational
weights on the allowed training years. Keep the existing final model filename
and live forecast loader. Never replace a model already used by a schedule.
If a user compares more formulas after inspecting the final results, flag
that the same holdout has already informed a decision. Keep the link to the
original comparison so the assessment is reproducible.

**Acceptance for 7–8.** Changing only the true holdout outcomes must leave
candidate scores and fitted production weights unchanged. Confirm that a
selected non-default formula survives serialization and produces the same
predictions when reapplied locally and on Modal. A comparison alone cannot
start a forecast or schedule.

## Phase 5 — Adapt training to local science and available data

### 9. Configure onset definitions and local thresholds

Start with the current three-day wet spell, 1 mm wet-day minimum, 21-day
follow-up and five consecutive dry days. Offer trigger length, first-day or
all-days wet, strict or inclusive wet-day comparison, follow-up length and
anchor, and consecutive-dry or rolling-total vetoes. Allow fixed thresholds
or a registered threshold table keyed by target location. Check units, unique
keys and coverage before training.

Reuse [benchmark rule names](../../src/ai_almanac/server/config/onset_rule_names.json)
only after example rainfall sequences agree in both implementations. Include
Moron–Robertson. Only offer rules the blending package can reproduce. When
starting from a benchmark, show unsupported settings explicitly. Apply the
resolved rule to observations, forecasts, climatology and live scoring.

**Acceptance.** Test equality at thresholds, dry spells on either edge,
missing days, insufficient follow-up, month boundaries and missing or
duplicate location keys. Check that changes invalidate affected caches.

### 10. Choose the climatology period

Show actual reference years, eligible locations and exclusions. Expose a
fixed historical range and optional alternative windows. Default to the
eligible record before the first staged forecast year. Provide a second
mode that rebuilds climatology per fold with every test year in that fold
and all true holdouts excluded. A single-year exclusion is insufficient for
grouped forest folds. Record the final reference period for live applications.

Use explicit climatology fields. Keep the previously unused `obs_years`
field inert for old jobs. Apply server guardrails in setup and training.
Explain inadequate coverage before submitting when metadata allows, and
report actual exclusions after processing.

**Acceptance.** Perturb held-out observations and confirm they cannot change
the fitted reference for their fold. Verify early records, sparse locations,
alternative windows and replay with a later live issue.

### 11. Support model-specific rainfall predictors and short horizons

Offer each model's usable days, exact or truncated coverage, rolling minimum,
maximum or difference from the threshold, window length and optional rainfall
transform. Default to the current three-day difference. Keep transformations
confined to predictors. Preview which weeks each member can support and
which formula terms would be omitted.

Pass each horizon through raw processing, combination, weekly conversion,
formula resolution and live application. Distinguish a structural absence
from a missing value inside the advertised horizon. Require the full onset
and follow-up window for standalone member comparisons. Omit unsupported
probability series and their calibration tasks while retaining usable
rainfall. Check the forecast archive and corresponding live model separately.

Replace the forest's blanket `_multinomial_scoreable` prefix filter with
explicit case selection from the effective predictors. Preserve the forest's
own feature and imputation rules. Use matched cases for comparisons and
report additional forecasts the forest can make independently.

**Acceptance.** Run the 15-day fixture through preprocessing, both fits and
live application. Check that truncation ignores later rain, exact mode rejects
extra days, a missing interior day fails clearly, and explicitly requested
unavailable terms fail before a costly fit. No fabricated member probabilities.

## Phase 6 — Expand spatial coverage

### 12. Align rainfall on a common target and publish coverage

Keep identical grids on the existing path. For mismatched grids, offer the
observation grid or supported administrative units as the target. Resolve
registered weights or compute them from source coverage and boundaries.
Apply weights to rainfall before onset detection. Key transforms on grids,
target geometry, coverage mask and weight versions. Keep the mismatch
rejection until a verified transform exists for each affected member.

### 13. Enable administrative areas beyond Ethiopia

Replace the country-specific switch with registered target identifiers,
boundaries, centroids, thresholds and dissemination coverage. Use stable
target IDs with legacy name fallback. Keep study areas as the user selection.
Summarize missing-area fractions and excluded units in setup and results.
Use the same transforms for training and live forecasts. Mark a blend as
historical-only when live coverage cannot match.

**Acceptance for 12–13.** Preserve the existing Ethiopia outputs. Test
constant rain, a known weighted example, a masked coastline, non-overlap
and two distinct units sharing a name. Verify an additional country and
both same-grid and mixed-grid runs against reference calculations.

## Phase 7 — Extend the packages where needed

These are separate changes with scientific acceptance tests. Keep each
unavailable in setup until its evaluator and operational behavior agree.

| Item | Package work | Evidence required before exposure |
| --- | --- | --- |
| 14. Fair Brier score | Wire the existing helper into evaluation. The current flag alone produces no score. Use the actual eligible ensemble size per case. | Match hand calculations for varying ensemble sizes. Mark single-member and inapplicable forecasts unavailable. |
| 15. Spatial validation | Apply the global method's training-year and true-holdout exclusions to local, neighboring and clustered fits. Define sparse-area fallback and save the mapping from location to fitted model. | No excluded year affects a fit. Serialized models reproduce predictions for each spatial strategy, including unseen locations. |
| 16. Optimized probability ensemble | Remove the optimizer's dependency on the exact 2000–2024 split or pre-existing weights. Fit weights using out-of-fold predictions inside the training split and save them for live use. | Verify nonnegative weights summing to one, arbitrary splits and an untouched outer evaluation. Compare with equal weights on the same cases. |
| 17. Alternative lead intervals | Version the bin definition in both packages, saved models, scores, API, labels, exports and forecast maps. Keep four seven-day weeks plus “later” as the default. | Round-trip an alternative supported interval layout end to end. Preserve day-zero exclusion, legacy forecasts and schedules. Reject comparisons across incompatible bins. |

## Release and verification checklist

- **Input and output contracts.** Parse new options at submission. Reject
  unsupported combinations with field-specific 422 responses. Persist resolved
  values, source identity and package versions. Use one mapping for local and
  Modal training, forecast replay and scheduled updates. Include every input
  that changes a cached result in that result's key.
- **Compatibility.** Follow the [rollback runbook](../sdlc/rollback.md).
  For a new setting that changes predictions, first ship readers and runners
  that understand it with creation disabled. Enable creation in the following
  release so a one-version rollback can still serve scheduled forecasts. Keep old
  artifact names and request defaults. Use additive, versioned summaries.
  Exercise old jobs on new code and new records on the previous release.
  Prevent a runner that cannot honor an option from silently ignoring it.
  Disabling a new choice must leave existing results accessible.
- **Access.** Use the existing readable-job checks on every summary, history
  and map request. Enforce source permissions for thresholds and weights.
  Test private, shared and anonymous example access. Avoid exposing private
  source paths or internal job identifiers in summaries.
- **Tests.** Extend the blend submission, forest, cache, summaries, cells,
  forecast and schedule tests plus the web form, workspace, chart and map
  suites. Regenerate types with `pixi run generate-api-types` for schema
  changes. Run `pixi run check` and `pixi run test` for implementation PRs.
  Review affected backend and Modal changes against [REVIEW.md](../../REVIEW.md).
- **Staging.** Exercise the real workspace with local and Modal outputs,
  including a legacy run, a late forest and a historical-only blend. Verify
  desktop and mobile layouts, optional assistant use, downloads and a live
  forecast update. Compare unchanged defaults with a saved reference run,
  document intended score differences, and record runtime, peak memory,
  artifact sizes and cache reuse before widening availability.
