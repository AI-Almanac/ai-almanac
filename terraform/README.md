# Infrastructure

OpenTofu configuration for the GCP deployment (project `ai-almanac`). Use the
`tofu` CLI, not `terraform`.

## Layout

- `envs.tf` — prod and staging, two instances of `modules/almanac-env`.
  Add env vars, buckets, or secret wiring in the module once and both
  environments pick it up. Per-env values (names, scaling, retention) live in
  `local.env_config`. Datasets are not wired here: they are registered at
  runtime through the app's Data Sources page as `gs://` pointers.
- `modules/almanac-env/` — one environment: Cloud Run service + migrate job,
  database/user on the shared SQL instance, uploads/outputs buckets, backend
  service account, IAM, and secret access.
- Shared resources stay in the root: `database.tf` (SQL instance),
  `storage.tf` (data bucket), `secrets.tf` (Secret Manager secrets),
  `load_balancer.tf` (one LB fronting both envs by hostname),
  `artifact_registry.tf` (image repo + CI service account),
  `batch.tf` (ROMP batch worker), `wif.tf` (GitHub Actions keyless auth),
  `monitoring.tf` (uptime checks and email alerts for both envs and Cloud SQL).
  `alert_email` is required: add it to an existing `terraform.tfvars` before the
  next plan.
- `moved.tf` — state moves from the pre-module layout; delete once every
  workspace has applied past the refactor.

## Getting started

```bash
cp backend.hcl.example backend.hcl          # state bucket: ai-almanac-tf-state
cp terraform.tfvars.example terraform.tfvars # fill in the two DB passwords and alert_email
tofu init -backend-config=backend.hcl
tofu plan
```

You need `roles/editor` (or equivalent granular roles) on the `ai-almanac`
project and read/write access to the `ai-almanac-tf-state` GCS bucket.

## Deploys

CI owns image rollouts: pushes to `develop` deploy staging, pushes to `main`
deploy prod (`.github/workflows/deploy-*.yml`), authenticating via Workload
Identity Federation as `almanac-ci@`. The `romp` image comes from AI-Almanac/ROMP's
publish workflow, which authenticates the same way as `romp-publisher@`, a
push-only account trusted only from that repo's `main` and `v*` tags.
Terraform deliberately ignores image, label, scaling, and traffic drift that CI
deploys and `scripts/rollback.sh` create — `tofu apply` never rolls a revision
unless the config itself changed, and never moves traffic.

## Manual, out-of-band steps

- **Secret values.** Terraform creates the Secret Manager secrets empty;
  values are populated manually (`gcloud secrets versions add …`, see the
  header of `secrets.tf`). The two DB passwords must match between
  `terraform.tfvars` (which sets them on the SQL users) and their Secret
  Manager secrets (which Cloud Run reads at runtime).
- **DNS.** A records for `ai-almanac.org` and `staging.ai-almanac.org` point
  at the LB IP (`lb_ip` output) and are managed outside Terraform.
- **PyPI Trusted Publisher** for `release.yml` is configured on pypi.org
  against this repo's owner/name.

## Forecast scheduler tick

Recurring forecast schedules fire when something calls the backend's
`POST /internal/scheduler/tick`. Shared deploys have no in-process loop, so
`modules/almanac-env` gives each env a Cloud Scheduler job that POSTs the tick
every 5 minutes (UTC) to the env's `run.app` URL with a bearer token from
Secret Manager:

| | prod | staging |
| --- | --- | --- |
| Secret | `almanac-backend-scheduler-tick-token` | `almanac-backend-staging-scheduler-tick-token` |
| Switch (`terraform.tfvars`) | `scheduler_tick_enabled` | `staging_scheduler_tick_enabled` |
| Scheduler job | `almanac-backend-scheduler-tick` | `almanac-backend-staging-scheduler-tick` |

The secrets are always created (empty). The Scheduler job and the Cloud Run
`SCHEDULER_TICK_TOKEN` env var exist only while the env's switch is on; with it
off the endpoint stays admin-only. Turn an env on only once its secret has a
version (the apply reads it) and its image serves `/internal/scheduler/tick`.

Turning a switch on and rotating the token both work by rolling a revision,
which only takes traffic while the service follows the latest revision. After
`scripts/rollback.sh` pins traffic to an older revision, a new revision lands
at 0%, the pinned revision never sees the token, and every tick answers `401`.
Check before you apply; if traffic is pinned, wait for the roll-forward deploy
(which routes back to latest):

```bash
gcloud run services describe almanac-backend-staging --region us-central1 \
  --format='value(spec.traffic)'   # pinned if it shows revisionName instead of latestRevision
```

First-time setup, per env (staging shown):

```bash
gcloud services enable cloudscheduler.googleapis.com --project ai-almanac
tofu apply                                    # switch off: creates the empty secret + accessor IAM
printf '%s' "$(openssl rand -hex 32)" | \
  gcloud secrets versions add almanac-backend-staging-scheduler-tick-token --data-file=-
# set staging_scheduler_tick_enabled = true in terraform.tfvars
tofu apply                                    # rolls a revision with the env var, creates the job
gcloud scheduler jobs run almanac-backend-staging-scheduler-tick --location us-central1
```

Confirm the forced run in the service's request logs: `POST
/internal/scheduler/tick` should answer `200`. A `401` means the token and
the env var disagree.

**Rotate** by adding a new secret version the same way and running `tofu
apply`. The apply rewrites the Scheduler header and bumps
`SCHEDULER_TICK_TOKEN_VERSION`, which rolls a revision so instances pick up the
new token (Cloud Run reads `latest` only when an instance starts). Older
revisions also read `latest`, so a later rollback keeps working. Confirm with the
same forced `gcloud scheduler jobs run` as setup, and disable the old version
only once that run answers `200`. The token's plaintext is visible in
the Scheduler job's config and in OpenTofu state; it can only trigger a tick,
which is idempotent.

Failed tick attempts (any non-2xx, such as a `401` after rolling back past the
revision that first got the token) raise the env's "forecast scheduler tick
failing" alert in `monitoring.tf`.
