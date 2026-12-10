# Benchmark your own model

Status: proposed (2026-12-10).

## Problem

A team with forecasts from a new weather model wants to see how it scores
against the models already in the Almanac. Today that is hard:

- **Private data has no path.** On shared deployments a user's source must be
  a `gs://` prefix the platform's service account can read
  (`data_sources.location_error`). Many teams will not grant that, and many
  keep their data on AWS or a university cluster, not in GCS.
- **The file format is implicit.** The rules live in
  `data_sources._finalize_inspection` and surface one validation error at a
  time (see [Appendix: forecast archive format](#appendix-forecast-archive-format)).
- **A valid archive can still be unusable.** Benchmarks only offer models on
  the same grid as the chosen observations (`gridsMatch` in
  `setup-form.svelte.ts`), and a mismatched model just disappears from the list.
- **It happens outside the workspace.** Registration lives on the Data page;
  the workspace's benchmark setup has no step for bringing a model.

## Decision

Two paths, chosen by where the user's data is:

| Data | Path |
|---|---|
| Public, or in GCS and fine to share | **Cloud**, as today: register a `gs://` source. |
| Private, on AWS, or on a cluster | **On your machine**: the local install pulls the Almanac's observations and baseline models, scores the new model locally, and optionally publishes its scores, never its forecasts, to the shared Almanac. |

We do not add uploads to platform buckets (privacy-minded teams would not
upload either, and it reverses the [pointer-only registry](#non-goals)), and we
do not store users' AWS or cluster credentials.

## Phases

Each phase ships on its own. Phase 1 helps both paths and goes first. Phases 2
and 3 share the reference version (below), so they are designed together.

1. **Easier archive format**: every validation problem at once, fewer rejected
   layouts, onset scoring across grids.
2. **Reference data on your machine**: `ai-almanac data pull` and a matching
   setup step.
3. **Publish results**: send a local run's scores to the shared Almanac,
   labelled self-reported.
4. **"Add your model" in the workspace**: one entry point that routes to the
   cloud or to running locally.

---

## Phase 1: easier archive format

### Report every problem at once

`_finalize_inspection` returns on the first failure. Change it to collect
problems into a list and return them together, so `validation_error` becomes a
short list the form renders as bullets. The `status` contract (`ready` /
`invalid`) is unchanged, and `validation_error` stays a string column (lines
joined), so previous code still reads new rows.

The API also returns them as `validation_problems: list[str]`, so the web app
doesn't need to know how they are joined.

### Accept more layouts

ROMP opens the registered files itself, by formatting the file pattern with
each year, and reads the variable with `forecast_dims`. So the validator can only
accept what ROMP can open as-is; anything else needs a conversion step that
writes new files first.

| Today | Change | Status |
|---|---|---|
| Precipitation units: 11 fixed strings | Add rates (`kg m-2 s-1`, `mm/s`, `mm/h`, `m s-1`), each read as the mean over its lead day and scaled to a daily total through `unit_cvt`. | Done |
| A single-valued extra dim (e.g. `height`) is rejected | Squeeze it during a conversion step before ROMP. | Needs the conversion step |
| NetCDF only | Convert a Zarr store per year to NetCDF in the same step. | Needs the conversion step |
| Coverage years come from a 4-digit year in each filename | Not possible without the conversion step: ROMP finds each year's file by name. | Dropped for now |
| No units override for files with a missing or odd `units` attribute | A form field that sets the units when the file's attribute can't be used. | Later |

A conversion step (stage, normalize, write NetCDF that ROMP accepts) would make
the last three possible, but it copies every model's data on every run. Design
it once there is a real archive that needs it.

### Stage the files the pattern names

Found while scoping: Modal staged model files named exactly `{year}.nc`,
whatever the registered file pattern, so a `gs://` model registered as
`my_model_{}.nc` staged no files. Staging now uses the same pattern ROMP opens
files by (`romp_params.file_pattern`, then `model_config.file_pattern`), and
still fetches only names the source's folder lists. *Done.*

### Score models on a different grid

Rainfall verification metrics already interpolate the model onto the
observation grid (`extended_metrics.py`, `model_da.interp(..., "linear")`).
Onset scoring does not: the setup form hides models on another grid. Add a
regrid step in the benchmark runner, before ROMP, that puts each model on its
observations' grid, and stop filtering by grid in `availableModels`.

This changes what a score means, so it needs a decision (open question 4):
rainfall totals should use conservative regridding, not bilinear
interpolation. Until it is decided, the model list names the models it leaves
out for being on another grid, and the observations' grid. *Done.*

---

## Phase 2: reference data on your machine

A local install has no observations and no baseline models, so a local
benchmark has nothing to compare against. Phase 2 lets it download the
Almanac's built-in sources.

### What is offered

Only **admin-registered, `ready`** sources that an admin has marked
redistributable. Never another user's data, and never run caches
(`registered_by_admin`, `platform_bucket_error` already draw that line).

A new admin-set metadata key, `redistribution`, holds the terms shown at
download:

| Source | Offered | Terms shown |
|---|---|---|
| CHIRPS v3 daily, IMERG | yes | Free use with attribution |
| AIFS family | yes | CC BY 4.0 |
| NeuralGCM | yes | CC BY-SA 4.0 |
| GenCast, GraphCast, FuXi (deterministic) | yes | CC BY-NC-SA 4.0, non-commercial |
| FuXi-S2S | **no** | Its terms need the authors' permission for competitions. |
| IFS-S2S (S2S database) | **no** | CC BY-NC 4.0; left out. |

For GenCast, GraphCast and FuXi we pass on the weights' CC BY-NC-SA terms
rather than assume outputs are unrestricted. That license allows
non-commercial redistribution with attribution, so we lose nothing by being
conservative, and the share-alike clause reaches the user.

Leaving out IFS-S2S means local runs have **no physics-based baseline**. That
is a known gap, not an oversight.

### How it is fetched

The local app never gets bucket access. It asks the shared Almanac, which
signs short-lived download links:

```
local app                                shared Almanac                    GCS
GET  /api/reference-data?region=…&years=…    → offered sources: name, terms,
                                               files, bytes, reference version
POST /api/reference-data/{id}/download       → signed URL per file (~15 min)
GET  <signed url>  ─────────────────────────────────────────────────────→ bytes
```

- **Signing already works.** Chat figures use signed URLs
  (`storage.py`, `generate_signed_url` via IAM `signBlob`), and the backend
  service account holds `roles/iam.serviceAccountTokenCreator` on itself
  (`terraform/modules/almanac-env/main.tf`).
- **Login is the user's Almanac account.** The local backend signs in with
  Globus (the `globus_sdk.UserApp` flow from the CLI design) and keeps the
  token in its secrets file. Anonymous downloads are not offered.
- **Limits.** Download routes are rate-limited per user, with a daily byte
  quota setting, and every grant is logged (user, source, version, bytes).
- **Granularity.** Built-in archives are already split by region and year, so
  a pull takes the files for the chosen region and years. No server-side
  cropping.

### Reference version

Each offered source has a **reference version**: a hash over its sorted
`(file name, crc32c, size)`. GCS already stores `crc32c` for every object, so
computing it needs no download. Archives get rebuilt and corrected, and the version is how a local install knows its copy is
stale and how a published score says what it was scored against.

### On the local install

```bash
ai-almanac data pull chirps-v3 aifs-single-v2 graphcast --region ethiopia --years 2000-2022
```

and the same choice as a "Get reference data" step in the setup wizard
(personal mode only).

1. Download into `<data dir>/reference/<source>/<version>/`, checking each
   file's crc32c.
2. Register it as a local source through the normal path
   (`data_sources.create_source`), so one validator covers every source. The
   manifest supplies the registration *inputs* (variable, file pattern,
   live forecast model link, configured init days), not the inferred metadata.
3. Store `metadata.reference = {almanac_url, source_id, version}` on the local row.
4. `ai-almanac data status` lists pulled sources and any newer versions.

A new setting, `shared_almanac_url` (default `https://ai-almanac.org`), says
where to pull from.

When the external hindcast archive lands on AWS Open Data, its sources are
offered the same way but fetched straight from the public bucket (no signing,
no egress cost to us).

---

## Phase 3: publish results

A local benchmark's scores stay on the user's machine. Phase 3 lets them
publish **scores only** to the shared Almanac, where they appear alongside
cloud runs, labelled as self-reported.

### The results bundle

`ai-almanac results publish <run name>` (and a "Publish results" action on a
local run) sends:

- **Run settings**: the benchmark spec and ROMP config as submitted.
- **Scores**: the skill score files `skill_scores.is_skill_score_file` already
  recognises, and rainfall verification metrics if computed.
- **Observation fingerprints**: the reference version of each observation and
  baseline source used.
- **Model description**: name, grid step, years, ensemble or not. Its file
  fingerprints are recorded but never checked; the forecasts stay private.
- **Code version**: the `ai-almanac` and ROMP versions that ran it.

Gridded outputs (onset maps) are left out by default because they are
derived from the private forecasts; the user can opt in.

### What the shared Almanac checks

At the publish route, the same boundary rules as a cloud submission:

- The bundle parses into the same spec types; anything else is a `422` with a
  plain message.
- Settings pass the same guardrails as a cloud benchmark
  (`guardrails.check_benchmark`).
- Every observation and baseline fingerprint matches a known reference
  version. Otherwise the scores are not comparable: `422`, "These results were
  scored against observations the Almanac doesn't have."

### How it appears

A published run is a benchmark run with **origin `self_reported`**,
private to its owner until they share it. It shows a label wherever its scores
appear:

> Self-reported: scored on the submitter's machine. The observations match
> the Almanac's; the forecasts were not seen by the Almanac.

Self-reported scores can be tuned on the test years, which a cloud run's
guardrails prevent. The label is the defence; a team that later registers
their data in the cloud gets a platform run, which replaces the label.

### Rollback compatibility

Origin is a new `jobs.origin` column, default `platform`. (Not "provenance",
which already names the workspace ledger's `provenance_steps`.) Code one version back ignores the column and would show a self-reported run unlabelled,
so the label ships one release **before** the publish route is switched on.

---

## Phase 4: "Add your model" in the workspace

*Done.* The registration form is shared by the Data page and the dialog; models refresh, and the new one is selected when it fits the observations' grid. Naming the service account is still open: the readers are the backend's account and Modal's GCP secret, which may differ.

A panel opened from benchmark setup ("Add your model") asks one question:
*where are your forecasts?*

- **Google Cloud Storage** → the registration form (moved from the Data page
  into a workspace panel), with the format rules shown up front and the
  service account it must be readable by named.
- **Somewhere else, or private** → the install command, the
  `ai-almanac data pull` line for the region in view, and how to publish
  results back.

The Data page stays for managing sources but stops being the only way in.

---

## Non-goals

- Uploads into platform buckets.
- Storing users' AWS, cluster or other cloud credentials.
- Pointers to private `s3://` or `https://` locations. Public ones may come
  later; they need no credentials.
- Verifying a self-reported model's forecasts.

## Open questions

1. **Egress cost.** Internet egress from GCS is paid per GB. Measure the
   offered archives (`gcloud storage du -s` per source) before setting the
   daily quota.
2. **Where published runs live.** An `origin` column on `jobs` puts them in
   the workspace and comparisons for free, but they have no runner. A separate
   table avoids that at the cost of teaching every view about it.
3. **Public pages.** Can a self-reported run appear on the public Almanac
   (`visibility='example'`), or only for signed-in users? Admin approval
   either way?
4. **Regridding method** for onset scoring: conservative (correct for totals,
   new dependency) or bilinear (matches rainfall verification metrics today).
5. **CLI dependency.** Phases 2 and 3 assume the Globus login and HTTP client
   from the CLI design (`hholb/cli-skill-spec`, not merged). Land that first,
   or build a minimal login just for these commands?

---

## Appendix: forecast archive format

What `_finalize_inspection` accepts today, and what Phase 1 changes.

| Rule | Today | After Phase 1 (done / later) |
|---|---|---|
| Files | NetCDF matching the file pattern (default `{}.nc`) | Zarr after a conversion step (later) |
| Coverage years | A `19xx`/`20xx` year in each filename | Same: ROMP finds files by year |
| Variable | One precipitation variable (default `tp`) | Same |
| Units | `units` attribute from a fixed list of totals, or none | Rates too (done); a form override (later) |
| Start date | Exactly one datetime dim | Same |
| Lead time | One timedelta dim, or an integer dim named with `day`/`step`/`lead` | Same |
| Lat/lon | 1-D, named `lat`/`latitude` and `lon`/`longitude` | Same |
| Other dims | At most one, with ≥ 2 values (ensemble member) | Size-1 dims squeezed after a conversion step (later) |
| Grid | Must match the observations' grid to be offered | Mismatches named in the model list (done); regridding (open question 4) |
| Season | Within one calendar year | Same (year-wrapping seasons are separate work) |
