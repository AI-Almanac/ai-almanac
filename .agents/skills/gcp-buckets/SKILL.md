---
name: gcp-buckets
description: >-
  Names and layouts of the prod, staging, shared-data, and OpenTofu-state GCS buckets in GCP project ai-almanac,
  plus gcloud storage commands. Use when inspecting or copying datasets, uploads, job outputs, or tfstate in GCS.
---

# Cloud Buckets (`gcloud storage`)

All buckets live in GCP project `ai-almanac` (`gcloud config set project ai-almanac`):

- `almanac-data-ai-almanac` — shared datasets registered in the app as `gs://` data-source pointers. Its `boundaries/` folder holds the copies of geoBoundaries outlines that deployments read first; refresh them with `pixi run python scripts/copy_boundaries.py almanac-data-ai-almanac [ISO...]`
- `almanac-uploads-ai-almanac` / `almanac-job-outputs-ai-almanac` — `prod` uploads and job/workspace artifacts
- `almanac-uploads-staging-ai-almanac` / `almanac-job-outputs-staging-ai-almanac` — `staging` uploads and job/workspace artifacts
- `ai-almanac-tf-state` — OpenTofu remote state

Common `gcloud storage` commands:

```bash
gcloud storage ls gs://almanac-data-ai-almanac/
gcloud storage ls -l gs://almanac-job-outputs-ai-almanac/<job-id>/
gcloud storage cat gs://almanac-data-ai-almanac/<path>
gcloud storage cp <local> gs://almanac-uploads-staging-ai-almanac/<path>
```
