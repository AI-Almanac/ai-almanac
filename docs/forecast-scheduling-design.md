# Forecast Scheduling System Design

Automatic, season-aware forecast updates that trigger as new operational initialization data (GFS / IFS) becomes available.

## Motivation

Forecasters using AI Almanac at the start of a rainy season want to configure a forecast once (either ahead of `onset_search_start` or once the season is underway) and have the platform automatically generate updated forecasts on a regular cadence without manually clicking refresh every few days.

The primary deployment target is **local-first on DGX Sparks** (single GPU, single process), while still supporting **shared cloud deployments** (Cloud Run + Postgres + Modal).

## Core Principles

1. **First-class schedule entity**: `forecast_schedules` is its own table (not overloaded onto `follow_ups`), optionally attached to a `workspace_id`. It works both standalone on `/forecasts` and inside a workspace.
2. **Blend vs. standalone cadence**:
   - **Blend-backed schedules** are locked to the blend's archive issue-date cadence (`init_weekdays` / `schedule_month_days`) and canonical 45-day rollout (`CANONICAL_LEAD_DAY`), preserving scoring fidelity and maximizing shared `trajectory_sets` cache reuse.
   - **Standalone (raw model) schedules** allow user-selected cadence (`daily`, `weekly`, or specific weekdays) and rollout horizon (`lead_day`, default `45`, bounded to `1..45`).
3. **Immutable run history**: Each firing submits a new `job_type='forecast'` job rather than mutating a previous run in place, so forecasters can track how the onset outlook evolves over the season. When `workspace_id` is set, each newly created job is automatically attached to the workspace.
4. **Functional core, imperative shell**: Pure scheduling math (next due date computation, cadence resolution, catch-up target selection, resource-load estimation) lives in pure functions independent of DB/HTTP/job-submission I/O.
5. **Local-first, cloud-safe**: Local installs (`personal` mode) get scheduling through their admin operator and surface upfront GPU resource warnings; shared cloud installs keep it to admins via the `forecast_scheduling_audience` setting.

---

## Feature Flag & Permissions

The audience setting `forecast_scheduling_audience` (`Audience`, listed under "Features" on the admin Settings page) controls access, and only applies while `enable_forecasting` is on:

- `"admins"` (default): only admins can create, view, modify, or trigger schedules. A personal install's operator is an admin, so a local install has scheduling out of the box; a shared deployment keeps it to admins.
- `"everyone"`: any authenticated user can create and manage their own schedules.
- `"off"`: scheduling disabled (the background loop does not run).

Outside the audience every `/forecast-schedules` route answers `404`, like the other audience gates. Exposed to the SPA via `GET /config/capabilities` as `forecast_scheduling: bool` (evaluated for the current user).

Schedules are private to their owner: every route answers `404` for another user's schedule, and listings only include the caller's own.

---

## Data Model

Migration `0034_forecast_schedules.py` (additive-only, `down_revision = "0033"`):

### Table: `forecast_schedules`

| Column | Type | Notes |
|---|---|---|
| `id` | `Text` PK | UUID |
| `user_id` | `Text` NOT NULL | Owner |
| `workspace_id` | `Text` NULL | Optional workspace attachment |
| `name` | `Text` NOT NULL | Display name (e.g. `"Kiremt 2026 — Ethiopia Blend"`) |
| `status` | `Text` NOT NULL | `active`, `paused`, `completed` |
| `source_forecast_id` | `Text` NULL | Original forecast job if created via "Enable automatic updates" |
| `blend_id` | `Text` NULL | Set for blend-backed schedules |
| `model_source_ids` | `JSON` NULL | Set for standalone model schedules |
| `init_source` | `Text` NOT NULL | `"gfs"` or `"ifs"`; every run starts from the issue date's 00Z analysis |
| `cadence_kind` | `Text` NOT NULL | `"blend"`, `"daily"`, `"weekly"`, or `"weekdays"` |
| `cadence_weekdays` | `JSON` NULL | `list[int]` (Python weekday `0=Mon..6=Sun`) for `weekly`/`weekdays`/`blend` |
| `lead_day` | `Integer` NOT NULL | Default `45`; locked to `45` when `blend_id` is set |
| `season_window_json` | `JSON` NULL | Frozen `SeasonWindow` |
| `season_year` | `Integer` NULL | Target season year |
| `start_date` | `Text` NOT NULL | ISO `YYYY-MM-DD` (first eligible issue date; may be in the future for pre-season setup) |
| `end_date` | `Text` NULL | ISO `YYYY-MM-DD` (last eligible issue date; NULL = run until paused, standalone only) |
| `params_json` | `JSON` NOT NULL | Frozen `ForecastParams` dict |
| `next_issue_date` | `Text` NULL | Next target issue date (`YYYY-MM-DD`) |
| `next_due_at` | `Text` NULL | UTC ISO timestamp (`next_issue_date 00Z + publish_delay`) |
| `active_job_id` | `Text` NULL | Currently `queued`/`starting`/`running` job ID (in-flight guard) |
| `claimed_at` | `Text` NULL | Submission lease: set while a fire submits, cleared once it records the job; reclaimable after 10 minutes |
| `last_job_id` | `Text` NULL | Most recently submitted job ID |
| `last_run_issue_date` | `Text` NULL | Latest issue date successfully submitted |
| `last_checked_at` | `Text` NULL | Last upstream probe timestamp |
| `waiting_since` | `Text` NULL | Set when upstream probe returned not-ready past `next_due_at` |
| `waiting_reason` | `Text` NULL | Human-readable warning shown in UI (cleared once data lands) |
| `last_error` | `Text` NULL | Last failure/skip message |
| `consecutive_failures` | `Integer` NOT NULL | Default `0`; auto-pauses schedule at `3` |
| `created_at` | `Text` NOT NULL | UTC ISO timestamp |
| `updated_at` | `Text` NOT NULL | UTC ISO timestamp |

Indexes:
- `ix_forecast_schedules_user` on `(user_id)`
- `ix_forecast_schedules_workspace` on `(workspace_id)`
- `ix_forecast_schedules_due` on `(status, next_due_at)`

---

## Scheduling Semantics & State Machine

### Cadence & `next_due_at`
- Expected publish lag per init source prevents false delay warnings before upstream centers have published:
  - `gfs`: `+4 hours` after 00Z
  - `ifs`: `+6 hours` after 00Z
  - Kept with each source's probe URL in `forecast_pipeline.INIT_DATA_FEEDS`, keyed like `INIT_SOURCES`.
- **Pre-season setup**: Creating a schedule before `start_date` sets `status = "active"`, `next_issue_date = first_issue_date_on_or_after(start_date)`, and `next_due_at = next_issue_date 00Z + publish_delay`.
- **Season end**: After submitting a run whose target issue date is `>= end_date` (or when no subsequent cadence date exists `<= end_date`), `next_issue_date` and `next_due_at` become `NULL`; once that job finishes, `status` transitions to `"completed"`. If that final job fails, the schedule still completes (unless the failure auto-paused it), keeping the failure in `last_error`; "Update now" retries the last issue date.

### Scheduler Tick (`run_scheduler_tick`)
Executed every **5 minutes** (configurable via `forecast_scheduler_interval_seconds`, default `300`) under an in-process lock. Across processes, each fire first takes the row's `claimed_at` lease (`UPDATE ... WHERE active_job_id IS NULL AND (claimed_at IS NULL OR claimed_at < now - 10 min)`), so concurrent ticks and "Update now" never double-submit:

1. **Settle finished runs**: One query joins schedules with `active_job_id IS NOT NULL` to their `jobs` row and keeps those no longer active (`queued | starting | running | canceling`). "Update now" settles a finished run the same way before firing.
   - `complete`: clear `active_job_id`, reset `consecutive_failures = 0`, clear `last_error`; if `next_issue_date is None`, mark `status = "completed"`.
   - `failed | canceled` (or the job is gone): clear `active_job_id`, increment `consecutive_failures`, record `last_error`; if `consecutive_failures >= 3`, transition to `status = "paused"` with an explanatory `last_error`.
2. **Find due schedules**: Query `status = 'active' AND active_job_id IS NULL AND next_due_at <= now()`.
3. **Catch-up resolution**:
   - If the server was offline across multiple cadence slots:
     - **Blend-backed**: compute the latest elapsed issue date `<= min(today, end_date)` (the forecast pipeline naturally fills all missing elapsed issue dates in one cumulative run).
     - **Standalone**: coalesce to the single latest elapsed cadence date `<= min(today, end_date)` so booting a local machine never unleashes a multi-day GPU backlog.
4. **Upstream availability probe** (deduplicated per `(init_source, target_date)` per tick):
   - Lightweight CPU-only HTTP `HEAD` check (timeout 10s, no GPU, no `forecast` pixi env):
     - **GFS**: `https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{YYYYMMDD}/00/atmos/gfs.t00z.pgrb2.0p25.f000`
     - **IFS**: `https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/{YYYYMMDD}/00z/ifs/0p25/oper/{YYYYMMDD}000000-0h-oper-fc.grib2`
   - **If available**:
     - Submit the forecast job via `submit_forecast_job` (reusing existing trajectory-set deduplication and `job_manager.py` GPU queueing + `local_llm.park_for_gpu_job()`).
     - If `workspace_id` is set, attach the job to the workspace.
     - Update `active_job_id`, `last_job_id`, `last_run_issue_date`, clear `waiting_since` / `waiting_reason`, and advance `next_issue_date` / `next_due_at` to the next cadence slot (only if no edit moved `next_issue_date` since the row was read).
   - **If not available**:
     - Record `last_checked_at = now()`, set `waiting_since` (if unset), and set `waiting_reason` (e.g. `"Waiting for GFS 2026-05-14 00Z initialization data (last checked 14:05 UTC)"`).
     - If `now() - due time of the target slot > 48 hours`, record a missed-date warning in `last_error` and advance `next_issue_date` to the next slot so the schedule never stalls indefinitely.

### Deployment Wiring
- **Personal / DGX Spark**: An `asyncio` loop started in FastAPI's `lifespan` alongside `_job_reconciler_loop` (skipping ticks while `forecast_scheduling_audience` is `off` or forecasting is disabled).
- **Shared / Cloud Run**: `POST /internal/scheduler/tick` authenticated via a configured bearer token (`scheduler_tick_token`) or admin user (`require_scheduler_tick`). Cloud Run has no in-process loop (and staging scales to zero), so a per-env Cloud Scheduler job in `terraform/modules/almanac-env` POSTs the tick with the token from Secret Manager; names, cadence, setup and rotation are in `terraform/README.md` ("Forecast scheduler tick"). Without the token configured the endpoint stays admin-only. The token is a static bearer rather than a Cloud Scheduler OIDC token because the service is public (`allUsers` invoker) and authenticates in the app: an OIDC token would reach `require_scheduler_tick` as an unverified Google ID token, so accepting it would need app-side ID-token verification (issuer, audience, service-account email). The token's reach is one idempotent, leased tick. Its plaintext sits in the Scheduler job's config and in OpenTofu state.

---

## Resource Warning (DGX Spark / Local-First)

At schedule creation (and via a preview endpoint `POST /forecast-schedules/preview`), the backend computes:
- Estimated GPU minutes per run (using `forecast_pipeline.estimate_rollout` for the selected models and `lead_day`).
- Number of remaining scheduled runs in the season window (or runs/week if unbounded).
- A structured `resource_warning` when the schedule is heavy (e.g. daily ensemble rollouts or >2 GPU-hours/week on a single-GPU machine), surfaced in the UI without blocking local users.

---

## API Surface

Router: `src/ai_almanac/server/routers/forecast_schedules.py` (`/forecast-schedules`, gated by `require_forecast_scheduling`; validation failures answer `422`):

- `POST /forecast-schedules/preview` — validate config, resolve cadence/first issue date, return GPU/resource estimate & warning without creating anything.
- `POST /forecast-schedules` — create a schedule (from scratch or from `source_forecast_id`).
- `GET /forecast-schedules` — list schedules visible to the current user (optional `?workspace_id=...` filter).
- `GET /forecast-schedules/{id}` — get schedule detail including its recent forecasts (`recent_runs`, the same shape as `/forecasts` entries).
- `PATCH /forecast-schedules/{id}` — pause, resume, rename, or update end date / cadence (for standalone schedules). Sending `end_date: null` removes the end date (standalone only).
- `DELETE /forecast-schedules/{id}` — delete a schedule (does not delete past forecast jobs).
- `POST /forecast-schedules/{id}/run-now` — **"Update Now"**: rejects with `409` if a job is already in-flight; probes upstream init availability and returns `409` with a clear message if data is not yet available (unless `force=true`); otherwise submits immediately and updates `active_job_id` / `last_job_id`.

Internal endpoint:
- `POST /internal/scheduler/tick` — runs `run_scheduler_tick()` and returns a summary (`checked`, `triggered`, `waiting`, `completed`, `paused`, `errors`).

---

## UI Integration (v1)

1. **Forecast Setup (`ForecastForm.svelte` & `NewForecastPanel.svelte`)**:
   - Add a **"Run once" vs. "Schedule automatic updates"** mode toggle (shown when `capabilities.forecast_scheduling` is true).
   - For blend-backed forecasts, display the locked blend cadence (e.g. "Follows blend cadence: Mon & Thu, 45-day rollout") and allow configuring start/end dates (defaulting to the workspace season window).
   - For standalone model forecasts, allow choosing cadence (`Daily`, `Weekly`, `Custom weekdays`), rollout length (`15`, `30`, `45` days), and optional end date.
   - Show the live resource/GPU-load warning banner from `/forecast-schedules/preview` when applicable.
2. **Existing Forecasts (`/forecasts` & `RunDetail.svelte`)**:
   - Add an **"Enable automatic updates"** action on completed forecasts to create a schedule from that forecast's frozen spec.
3. **Schedule Management (both `/forecasts` and Workspace UI)**:
   - Dedicated schedules list/section showing each schedule's name, status pill (`Active`, `Waiting for data`, `Paused`, `Completed`), next scheduled issue date, last run link, and any yellow **"Waiting for init data"** warning banner with last-checked time.
   - Inline actions: **Update Now** (disabled while in-flight), **Pause / Resume**, and **Delete**.
   - Integrated into the **Workspace UI** (`WorkspacePanel.svelte` / `ProductsList.svelte` or dedicated workspace schedules section) so forecasters see and control workspace-scoped schedules right alongside their runs.
