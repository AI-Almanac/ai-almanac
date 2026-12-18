# Moving weather jobs to AWS Batch

The deployment can send new benchmarks, blends and forecasts to AWS independently in staging and production. Modal remains the default for shared deployments. Personal installs still run locally. The API, database, scheduler, data-source registry and browser stay where they are. Code execution for the assistant remains a separate sandbox.

## Where work and data move

| Stage | Existing shared deployment | AWS path |
| --- | --- | --- |
| Submit | The UI, assistant and scheduler converge on `job_submission.py`. It resolves accessible sources and the parent blend, checks quotas, freezes config, opens the provenance step and records the runner. | The same checks run first. The API also refuses machine-local paths and checks the trained blend output prefix. Cloud Run writes a versioned request under `s3://<requests>/requests/<id>.json`. Only a server-generated ID and SHA-256 go into Batch parameters. |
| Benchmark | `modal/app.py` stages the observation, forecast and optional reference data. The scoring engine runs on CPU. | An 8-vCPU, 32-GiB worker uses the managed scoring environment. It copies the matching annual files, masks and thresholds to isolated disk. Public ERA5 uses the same daily preparation as Modal. |
| Blend | `modal/blending_app.py` prepares training data, caches intermediates and fits the weekly model. Optional day-level training runs in a separate call. | A 16-vCPU, 64-GiB job limits training parallelism to fit the table in memory. It trains the day-level model in sequence when requested, using the same table on disk. A failed day-level fit preserves the weekly result. |
| Forecast | `modal/forecasts_app.py` scans shared trajectories, runs missing dates by model environment on GPUs, assembles seasons on CPU, publishes maps and optionally scores against a blend. | The API lists the actual versioned GCS prefixes rather than trusting coverage bookkeeping alone. Missing dates use a GPU task or an array of tasks. Each checks again before model loading, writes each completed date to GCS, and uses the model's isolated environment. A dependent CPU job assembles the NetCDFs, scores and publishes. A warm run requests only CPU. |
| Results | Workers write to GCS. The API indexes completed artifacts and records workspace outputs. | The same output bucket and keys hold `output/`, `figure/`, `derived/maps/` and `run.log` under the original job. The worker uploads map chunks before their root. CloudWatch retains the full stream for 30 days. Private S3 requests become eligible for expiration once both retired and seven days old. Only GCS holds long-lived results. |
| Monitor | A Modal call ID is polled from the backend. The optional day-level call has its own handoff. | The durable handle holds the publishing job ID and optional rollout parent ID. `job_manager.py` polls the stored runner even after switching defaults. Only successful publication advances trajectory coverage. The API retries failed cancellation requests and waits for terminal confirmation. |
| Read | The frontend calls the authenticated API for logs, results, map sources and tiles. | Unchanged. The browser gets no AWS credentials. The backend still proxies downloads and map data and may build missing derived stores. The large input archives and GPU tensors do not pass through Cloud Run. |

The relevant entrypoints are [submission](../src/ai_almanac/server/services/job_submission.py), [monitoring](../src/ai_almanac/server/services/job_manager.py), [AWS dispatch](../src/ai_almanac/server/services/aws_runner.py), [worker](../src/ai_almanac/server/services/aws_worker.py), [artifact indexing](../src/ai_almanac/server/services/artifact_store.py), [job API](../src/ai_almanac/server/routers/jobs.py) and [browser requests](../web/src/lib/api/jobs.ts).

### Cost and reliability implications

* See the [job cost comparison, GPU sizing and spending limits](aws-job-costs.md) before rollout. The default region is US East (N. Virginia). Both pools scale to zero, targeting one 16-vCPU CPU host and one 8-vCPU [G6e](https://aws.amazon.com/ec2/instance-types/g6e/) host with a single 48 GB L40S. Confirm regional capacity, G-family and standard EC2 quotas, CUDA 13 driver support and credit eligibility. The stack checks the selected device against the packaged model catalog. [Batch may exceed its maximum by one instance per pool](https://docs.aws.amazon.com/batch/latest/userguide/allocation-strategies.html).
* Pay attention to GCS egress, AWS outbound traffic, EBS, ECR, public IPv4, logs and repeated model downloads. AWS credits will not pay the Google invoice. GCS remains authoritative so Modal and Batch can reuse each other's history. The [optional mirror](#optional-selective-s3-mirror) can serve repeated downloads within AWS. Worker disks do not share model weights. Compare cold and warm run duration, bytes and cost before increasing concurrency.
* Batch can retry a lost EC2 host once. It does not retry model errors automatically. Each CPU job has a 6–12 hour timeout and each GPU chunk has six hours. A capacity-blocked queue head can be canceled after four hours. Subscribe an operations destination to the stack's `alert_topic` for failures, blocked queues and optional cost alerts. In a dedicated pilot account set `monthly_budget_usd = 150` to monitor total cost before credits. Confirm the subscription and monitor Google transfer separately. A topic without subscribers delivers no alerts.
* The API uses a submission claim after preparing the request. It never automatically replays an uncertain [SubmitJob](https://docs.aws.amazon.com/batch/latest/APIReference/API_SubmitJob.html). After five minutes, the reconciler searches by deterministic job name, reattaches a lost response or stops an orphaned GPU parent. Inspect the queue manually before retrying if provider access was down. Cloud Run must have CPU time to reconcile. If scaled to zero, the next active instance resumes polling. Batch dependencies keep running independently.
* [Batch may discard terminal records after seven days](https://docs.aws.amazon.com/batch/latest/userguide/job_states.html). If successful polls keep returning no publisher for five minutes and no rollout is active, the API checks the GCS completion marker written after publication. Only a matching marker establishes success. Provider errors leave the job pending. After a terminal decision, the API tags the S3 request `retired=true`. If tagging fails, the request stays private and retained. Review the warning and verify that all tasks have stopped before retrying that tag.
* Use a dedicated Batch account for each environment. The [Batch permissions for submitting a tagged job](https://docs.aws.amazon.com/service-authorization/latest/reference/list_batch.html) include permission to tag jobs. The submitter must supply its own deployment tag, cannot change an existing deployment tag and can only terminate jobs bearing its tag. An unrelated job without that tag key in the same account and region could still be tagged and stopped by a compromised submitter. Keep unrelated workloads out of this account.
* The object registry remains pointer-only. Shared workers still read user-supplied `s3://` inputs anonymously. Only trusted platform `gs://` objects can use the signed S3 mirror. Private cross-account datasets need a separate access design. The existing Modal restriction on S3 blend inputs remains in place. Switching back to Modal can therefore prevent reuse of an S3-backed blend for a new forecast.

## Optional selective S3 mirror

The [sync task and reader](../src/ai_almanac/server/services/aws_mirror.py) use a private S3 Standard bucket in the jobs' region. Each enabled stack pays for its own copy. The [OpenTofu configuration](../terraform/aws-batch/mirror.tf) creates no mirror by default.

| Shared GCS prefix | Consumers |
| --- | --- |
| `models/` | Benchmark and reference archives, blend training and historical inputs to forecast scoring |
| `obs/` | Benchmark, blend and forecast-scoring observations |
| `season-forecasts/` | CPU assembly of versioned trajectories from Modal or Batch |

The sync task lists only these prefixes. It copies new or changed generations in bounded ranges, checks the GCS CRC32C before publication and uses S3's full-object CRC32C to detect damaged copies at the next sync. Failed transfers abort pending multipart uploads. A lifecycle rule cleans up abandoned parts after a day. A missing GCS key is checked again before conditionally deleting the corresponding S3 object. GCS is read-only for this task. Job requests, outputs, uploads, boundaries, latest forecasts, blend intermediates and third-party buckets stay outside the mirror.

Workers discover files and coverage in GCS. A worker checks the current generation, size, source bucket and CRC32C against the mirror, verifies the downloaded bytes and rechecks the generation before publishing a local copy. A miss, stale copy, bad checksum or S3 read error triggers a generation-pinned GCS download. If GCS cannot establish that the source exists and is current, the job fails safely. New GPU trajectories go straight to GCS, so dependent CPU jobs can see them before the next sync. Worker roles have no mirror write permission. The API, database, user-supplied paths, frontend and Modal require no changes.

### Enabling the mirror after deployment approval

1. In the Batch stack set `mirror = {}` to bootstrap only the private bucket and ECR repository. Build the `mirror` target of the same Dockerfile for Linux amd64 and publish it to the `mirror` repository. Publish a CPU image containing the reader too. Pin their digests independently.
2. Set `mirror = { image_digest = "sha256:…" }` with the complete digest. The stack's `mirror` output gives the queue and revision-pinned definition for a manual Batch seed. The sync uses a separate Fargate queue, 0.5 vCPU, 1 GiB memory, a six-hour timeout and one attempt. The application submitter has no access to this queue or definition.
3. Check `mirror_sync` in the Batch log group. The first pass should report copied objects and bytes. A second pass should report unchanged objects without copying the archive again. If interrupted, resubmit the same definition. Completed objects survive.
4. Add `schedule_enabled = true` to the same object to run daily at 03:00 UTC. Confirm the operations subscription on `alert_topic`. EventBridge delivery failures and failed Batch jobs use that topic. Inspect both the rule and the queue if the expected daily completion log is missing.
5. Add `read_enabled = true` and copy the new `cloud_run_config` to the web deployment as described below. Only the CPU definitions receive `ALMANAC_MIRROR_BUCKET`. Check `mirror_reads` in job logs for hit counts, fallback reasons, `s3_bytes` and `gcs_bytes`. Absent counters are zero. S3 may report a missing key as access denied to a read-only worker without list permissions. Compare actual billed transfer with the [pilot estimate](aws-job-costs.md).

For rollback, disable reads and switch the web deployment to the resulting CPU definition revisions. Older workers ignore the optional setting. Jobs already in flight fall back to GCS if their S3 read grant is removed. Disable the schedule separately to stop new sync jobs. Leave the bucket and image digest in place until all workers drain. Removing the entire `mirror` setting requests destruction of the resources and is unnecessary for a rollback.

## Verify without deploying

From the repository root, run the following commands. The two OpenTofu roots have separate state. The test commands do not connect either backend.

```bash
tofu -chdir=terraform init -backend=false
tofu -chdir=terraform validate
tofu -chdir=terraform/aws-batch init -backend=false
tofu -chdir=terraform/aws-batch validate
tofu -chdir=terraform/aws-batch test
pixi run -e dev pytest -q tests/test_aws_jobs.py tests/test_aws_mirror.py
scripts/test-aws-emulator.sh
pixi run check
pixi run test
```

The [AWS Emulator](https://docs.aws.amazon.com/emulator/latest/userguide/getting-started-docker.html) script requires Docker and a free loopback port 19297. It creates a fresh test identity, checks the emulator account, exercises STS, S3 and Batch, and removes the container and temporary files on exit. Queue registration, job dependencies, inspection, recovery and termination use actual SDK requests. Mirror tests use emulated S3 with local GCS fixtures, including multipart upload, repeated sync, same-size replacement, deletion, corruption repair, benchmark and blend staging, and season assembly with both fresh and mirrored inputs. They run the worker locally with the benchmark and training processes stubbed. The emulator does not verify EC2 or Fargate capacity, IAM policy evaluation, Google federation, scheduled delivery or GPU results. The provider-mocked plans check the resource configuration separately.

Build the CPU target and exercise the scientific code independently with no outbound connectivity. The fixture adapter replaces S3 and GCS with local objects. Three years of Ethiopia data are sufficient to exercise the blend table builder. Full training needs longer historical coverage. The forecast case starts from stored fixture rainfall and tests season assembly and map publication.

```bash
docker build --platform linux/amd64 --target cpu -t almanac-worker:cpu -f deploy/aws-batch/Dockerfile .
for task in benchmark combine forecast; do
  args=(--as-is -e prod)
  if [[ "$task" == combine ]]; then
    args=(--as-is --manifest-path /opt/workloads/blending-env/pixi.toml)
  fi
  docker run --platform linux/amd64 --rm --network none --entrypoint pixi \
    -e ALMANAC_BLENDING_ROOT=/opt/workloads/blending-env/onset-blending \
    -v "$PWD/testdata:/fixtures:ro" -v "$PWD/tests/range_read_fs.py:/tmp/range_read_fs.py:ro" \
    -v "$PWD/scripts/smoke-aws-worker.py:/tmp/smoke.py:ro" \
    almanac-worker:cpu run "${args[@]}" -- python /tmp/smoke.py "$task"
done
```

### Updating worker dependencies

The image uses the repository's production Pixi environment and three independent workload locks under `deploy/aws-batch/<workload>/pixi.lock`. After changing the workload manifests with Pixi, run [`scripts/lock-aws-workloads.sh --update`](../scripts/lock-aws-workloads.sh) to regenerate all three with the worker toolchain. Run it without arguments to check for drift without changing any lock. Review both platform solves and build the affected targets before publishing any image. To update the emulator, verify both versioned Linux RPM hashes against the [AWS packages](https://docs.aws.amazon.com/emulator/latest/userguide/) and rerun the API tests.

The GPU pool also checks parallel ensembles. A model with `nensemble_batch: 2` and the default eight members requires at least 80 GB, even when one member fits on a smaller device.

## Staging rollout

**Deploy the reader before enabling submissions.** The backend preceding AWS support interprets every non-Modal active row as a local process. It could launch duplicate work for a queued job or mark a running one failed. Ship the AWS-aware backend with Batch disabled for one release. Do not enable until both the running image and the previous rollback image understand these handles. Keep the old Modal apps available.

1. Choose a dedicated AWS account for the environment, a region with quota, and a distinct GCS state prefix such as `aws-batch/staging`. Use short-lived operator credentials for both providers. The root in [terraform/aws-batch](../terraform/aws-batch/) reads the deployed Google backend service account and creates a dedicated VPC and queues, private S3 and ECR storage, IAM roles and a Google workload identity pool. Hosts have egress over HTTPS, no inbound rules, IMDSv2 and encrypted scratch disks. The service-linked Batch role must exist or the operator must be able to create it.
2. In that directory configure the ignored `backend.hcl` with the existing state bucket and the environment-specific prefix. In the ignored `terraform.tfvars` supply `aws_account_id`, `region`, `google_project` and `environment = "staging"`. Leave `images` null on the first plan. Review the bootstrap changes before applying them. Do not use the web stack's state prefix.
3. Build and push both targets to the ECR repositories reported by the stack. Authenticate Docker to that registry using the operator's AWS session. Use a new immutable release tag for each build and record the pushed digests.

```bash
tofu -chdir=terraform/aws-batch init -reconfigure -backend-config=backend.hcl
tofu -chdir=terraform/aws-batch plan -out=bootstrap.tfplan
# After review and approval
tofu -chdir=terraform/aws-batch apply bootstrap.tfplan
release=$(git rev-parse HEAD)
for target in cpu gpu; do
  repo=$(tofu -chdir=terraform/aws-batch output -json repositories | jq -r --arg key "$target" '.[$key]')
  docker buildx build --platform linux/amd64 --target "$target" \
    -f deploy/aws-batch/Dockerfile --tag "$repo:$release" --push .
done
```

4. Set `images = { cpu = "sha256:…", gpu = "sha256:…" }` using the two complete digests. Review a fresh plan and apply it to register four revision-pinned definitions. Preserve previous images and definitions until rollback and drain windows have passed. Never set `images` back to null during normal rollouts.
5. Read `tofu -chdir=terraform/aws-batch output -json cloud_run_config`. In the web stack set `aws_batch.staging.config` to that object, initially leaving `enabled` false. Use the existing web state and normal reviewed deployment process. Cloud Run gets only routing identifiers. Its Google identity token targets the AWS submitter role ARN. [Google token claims](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html) bind the trust to the backend account and audience. The AWS task role federates back to Google directly. Workers have no SQL credentials or service-account keys.
6. Once both backend versions are compatible, enable staging only. Verify readiness and submit a small benchmark, a blend with sufficient training years, and one short raw and blended forecast. Compare the same inputs on Modal. Check dimensions, units, lead bins, NaNs, trained coefficients, maps, downloads and another user's access denial. Check the first issue date is written to the shared store. Run the same forecast again and confirm no GPU task. Cancel a queued run and an active rollout and confirm the child tasks stop. Test a backend restart and confirm a single terminal status and one set of published artifacts.
7. Review actual costs and alarms before repeating with separate production state, credentials, images and configuration. Keep the platform's existing scheduler. Scheduled runs use the same dispatch path.

## Rollback

Set the affected environment's `enabled` to false and retain its `config`. This sends new work to the default runner while AWS jobs finish or are canceled. Keep the AWS-aware image, role bindings, manifests, queues and pinned definitions until both the platform and Batch have no active jobs. Never roll directly to a backend predating Batch support with active Batch rows. After draining, remove the routing override if needed. Do not delete GCS results or trajectories during rollback. Use the prior image digests for a worker rollback, then copy the resulting definition revisions back into the web stack.
