# Infrastructure (OpenTofu)

`terraform/` manages GCP infrastructure for project `ai-almanac`. Always use the `tofu` CLI (OpenTofu) — the `terraform` binary is not installed (`tofu init`, `tofu validate`, `tofu plan`, `tofu apply`). See `terraform/README.md` for full details.

- **Layout**: `envs.tf` instantiates `modules/almanac-env` for `prod` and `staging` (Cloud Run service + migrate job, per-env buckets, service account, IAM) driven by `local.env_config`. Shared resources live at the root (`database.tf`, `storage.tf`, `secrets.tf`, `load_balancer.tf`, `artifact_registry.tf`, `batch.tf`, `monitoring.tf`, `wif.tf`). Add new per-env variables once in the module rather than duplicating them.
- **State**: Remote in GCS bucket `ai-almanac-tf-state` (`tofu init -backend-config=backend.hcl`). Never commit or hand-edit `.tfstate`, `backend.hcl`, or `terraform.tfvars`.
- **Auth**: GitHub Actions authenticate via Workload Identity Federation (`wif.tf`); never create service-account JSON keys.
- **Rollouts & secrets**: CI owns container image rollouts (`develop` → `staging`, `main` → `prod` via `.github/workflows/deploy-*.yml`), and Cloud Run ignores image/traffic drift; `tofu apply` only rolls a revision when service config changes. Secret values (note: strip trailing newlines with `printf '%s'` when writing Secret Manager versions) and DNS are managed outside OpenTofu.
