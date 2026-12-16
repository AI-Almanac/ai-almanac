# What a weather job costs on AWS and Modal

Planning estimate in USD, 16 December 2026. **Use US East (N. Virginia), one L40S, and the existing GCS archive for a pilot.** Start with a long backfill. Short updates spend a higher fraction of their EC2 time starting the worker. Keep Modal available for those jobs and for comparison. The current deployment switch applies to a whole environment. Isolate the pilot in staging.

## Marginal cost per successful run

These prices assume paid transfer in both directions and equal useful runtime on the two providers. The last column is the bill left with Google if credits pay every AWS charge. The Modal columns include their own Google bill. The current column assumes 80 GB A100s throughout. The revised column uses the model-specific GPU settings below.

| Workload | Modal current | Modal revised | AWS before credits | GCS within AWS total |
| --- | ---: | ---: | ---: | ---: |
| India AIFS2 benchmark | $0.43 | $0.43 | $0.86 | $0.22 |
| India AIFS2 ensemble benchmark | $6.39 | $6.39 | $9.00 | $4.88 |
| Weekly blend | $0.99 | $0.99 | $1.83 | $0.41 |
| Same blend with day-level training | $5.84 | $5.84 | $8.19 | $0.41 |
| Weekly and day-level training, adding the ensemble archive | $12.68 | $12.68 | $15.89 | $5.24 |
| Three-model update, one new 15-day issue each | $0.87 | $0.74 | $1.41 | $0.02 |
| AIFS ENS v1, one new 45-day issue | $5.07 | $5.07 | $4.07 | $0.01 |
| Two-model 45-day backfill, 44 dates each | $60.27 | $51.46 | $45.14 | $1.30 |
| Same season from stored trajectories | $1.35 | $1.35 | $1.60 | $1.30 |

The [calculator](../scripts/estimate_job_costs.py) runs offline. JSON includes the input sizes, phase times, compute, Google transfer, return traffic and totals. It deliberately has no cloud client or account credentials.

```bash
pixi run -e dev python scripts/estimate_job_costs.py
pixi run -e dev python scripts/estimate_job_costs.py --json
pixi run -e dev python scripts/estimate_job_costs.py --aws-rate 0 --modal-rate 0
pixi run -e dev python scripts/estimate_job_costs.py --gpu-speed 0.75 --cpu-time 1.5
pixi run -e dev python scripts/estimate_job_costs.py --gpu p5.4xlarge --gpu-speed 2
```

## What was measured

The shared data bucket and both result buckets are in Iowa (`us-central1`). These are rounded object sizes from GCS metadata. No job identifiers or source data are needed to reproduce the arithmetic.

* India at 0.25° has 0.4111 GiB of IMD observations. The 2000–2025 archives contain 1.4508 GiB of AIFS2, 1.5472 GiB of GraphCast and 40.2686 GiB of AIFS2 ensemble predictions. The benchmark rows use one complete archive each. The two-model blend reads 3.4091 GiB and the three-model blend reads 43.6777 GiB.
* The two-model combined table is about 10.33 GiB. The run with day-level output publishes 14.81 GiB. With the ensemble, those sizes rise to 14.95 and 20.02 GiB. Modal's separate day-level worker reads the combined table back from GCS. The Batch worker trains both stages in sequence from the same disk. This saves $1.24 or $1.79 in Google transfer per fit at the marginal rate.
* AIFS2 and GraphCast Operational have 44 stored 45-day IFS trajectories each, totaling 5.0404 and 5.3603 GiB. Assembly reads the full trajectories even for a regional product. Weekly scoring adds 0.4111 GiB of observations. Forecast publication is modeled at 0.34 GiB. A new run also writes the missing trajectories. Reusing all 88 saves GPU work and those writes. Day-level scoring would additionally read the trained forest, about 4.5 GiB or another $0.54 in this example. A legacy blend without fitted coefficients can reread historical archives.
* The short update uses AIFS2, GraphCast Operational and FuXi. The three 15-day files total about 0.13 GiB per issue and the product is about 0.145 GiB. Staging's A100 usage on recent single-update days was equivalent to roughly 15–19 GPU minutes in total. App billing can include unrelated calls, retries and cold starts. The estimate uses 15 minutes, six minutes of concurrent rollout time and five total CPU minutes for assembly.
* December blend progress messages span about 22 and 67 minutes for the two weekly examples and about 326 and 412 minutes for day-level fitting. These are rounded elapsed windows. A 30-minute deterministic benchmark and a 220-minute ensemble benchmark are planning cases consistent with the range of recent benchmark activity. The project [rollout estimates](../src/ai_almanac/server/services/forecast_pipeline.py) allow 12 minutes per deterministic date and 90 for eight serial ensemble members. The backfill therefore models 17.6 GPU-hours in 22 four-date chunks. That is aggregate work. A single Batch GPU can take most of a day, whereas Modal can fan out across many containers.

AWS runtimes, cold starts and GPU fit have **not** been measured on EC2. The comparison assumes one EC2 launch per pool used by a job, five paid extra CPU minutes, ten GPU minutes for boot, image pull and idle time, and two extra GPU minutes per chunk for uncached weights. The backfill assumes the GPU host stays up between chunks. Measure extra launches, retries and image downloads. A second 10-minute L40S launch adds about $0.38. At 75% of A100 throughput the backfill rises to $58.74. Even instantaneous GPU inference cannot make the short update beat the revised Modal price with the assumed fixed overhead.

## Unit prices and network boundaries

* [EC2 pricing](https://aws.amazon.com/ec2/pricing/on-demand/) was checked against the 14 December public [AWS price lists](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/using-ppslong.html) for us-east-1, us-east-2 and us-west-2. Linux, shared tenancy, On-Demand, no software bundle. All three had the same rates for the selected instances. Virginia also hosts [NOAA GFS on S3](https://registry.opendata.aws/noaa-gfs-bdp-pds/). Iowa-to-AWS internet pricing is the same in these regions. Fall back to Ohio or Oregon if Virginia lacks actual quota or capacity. A price listing alone does not establish availability.
* CPU is a whole r7i.4xlarge at $1.0584/hour, the high end of the pool. r6i and r6a are $1.008 and $0.9072. Batch can share an instance, but a lone eight-vCPU request still pays for the host. A 16-vCPU Intel or AMD instance has about eight physical cores. The 8-vCPU benchmark can be slower than Modal's six-core request. The blend uses all 16 vCPUs with memory-limited fold parallelism. [AWS Batch](https://aws.amazon.com/batch/pricing/) adds no scheduler fee.
* Add [gp3](https://aws.amazon.com/ebs/pricing/) at $0.08/GiB-month, prorated over 720 hours, and [public IPv4](https://aws.amazon.com/vpc/pricing/) at $0.005/hour. With 300 GiB CPU and 500 GiB GPU disks the CPU and L40S rates are $1.097 and $2.303 per host-hour. No NAT gateway is assumed.
* [Modal rates](https://modal.com/pricing) are $0.0000131/physical core-second and $0.00000222/GiB-second. [Billing](https://modal.com/docs/guide/resources) uses the higher of requested and actual use. This model uses requests, so CPU or memory bursts cost extra. Benchmark requests are 6 cores / 16 GiB, weekly fitting and scoring 4 / 32, forest 8 / 32, assembly 1 / 4, each coordinator 0.25 / 1 and GPU tasks 8 / 32. Two coordinators wait during rollouts and one during assembly and scoring.
* [GCS internet transfer](https://cloud.google.com/storage/pricing) costs $0.12/GiB in the first paid tier for US destinations, on **either** platform. This assumes an external Modal worker. Same-region Google traffic, applicable free usage and negotiated terms could lower the actual charge. [AWS return traffic](https://aws.amazon.com/ec2/pricing/on-demand/) is $0.09/GB after the shared 100 GB/month allowance. [Modal return traffic](https://modal.com/pricing) is $0.04/GiB after the plan allowance, at least 1 TiB/month. One output GiB is modeled as one AWS billing GB. Ingress is free. Each allowance belongs to the account, so do not subtract it separately for each job. With free return traffic, the large blend is about $11.88 on Modal and $14.09 on AWS.
* The table excludes standing service subscriptions, existing GCS storage, object operations, logs, private discounts, tax, cache reads and writes that vary by cache state, browser downloads, failed work and public data-provider costs. Preserve a margin for those. Bucket network counters include internal readers and are unsuitable as an internet-egress invoice. For [ECR](https://aws.amazon.com/ecr/pricing/) allow about $4/month for 40 GB of retained images at $0.10/GB-month. Check actual stored bytes as releases accumulate.

## GPU selection

The [pinned NVIDIA model catalog](https://nvidia.github.io/earth2studio/1.0.0/modules/models_px/) recommends 40 GB for AIFS, AIFS2, AIFS2 ENS, GraphCast Small, GraphCast Operational, GenCast Mini and FuXi. AIFS ENS v1 calls for 48 GB. The [registry](../src/ai_almanac/server/config/forecast_models.yaml) stores the recommendation for each model. Ensembles still use eight members with batch size one. This is a sizing hypothesis for our exact workflow.

| Worker | GPU | Cost per hour | Cost per minute |
| --- | --- | ---: | ---: |
| Modal, previous default and v1 ensemble | A100 80 GB | $3.322 | $0.0554 |
| Modal, seven models | A100 40 GB | $2.822 | $0.0470 |
| EC2 g6e.2xlarge | L40S 48 GB | $2.303 | $0.0384 |
| EC2 g7e.2xlarge | RTX PRO 6000 96 GB | $3.424 | $0.0571 |
| EC2 p5.4xlarge | H100 80 GB | $6.941 | $0.1157 |

Rates include host resources as above. Modal GPU-only rates are $0.000747 and $0.000608 per second. The 40 GB choice saves about 15% of total Modal worker cost at equal speed. A single explicit CUDA memory exhaustion on 40 GB can retry on 80 GB, checking persisted dates first. Other failures and failures on 80 GB do not upgrade. The parallelism limit applies separately per environment and GPU size.

[EC2 P4d and P4de](https://docs.aws.amazon.com/batch/latest/userguide/gpu-jobs.html) rent eight A100s together at about $21.96 and $27.45 per host-hour in Virginia. Even fully occupied that is $2.74 and $3.43 per GPU-hour before disk and IPv4. [G6e](https://aws.amazon.com/ec2/instance-types/g6e/) covers the published catalog on a single device. Leave 8 GiB of host RAM for ECS and the OS. If host memory is tight, test g6e.4xlarge. If device memory is tight, try [G7e](https://aws.amazon.com/ec2/instance-types/g7e/) after checking model and driver support. The pool accepts one explicit type. It never bids up automatically.

**H100 decision rule.** At equal overhead an H100 must exceed 3.01 times L40S throughput, 2.46 times the smaller Modal A100 or 2.09 times the larger one to break even on compute. With the backfill's fixed AWS overhead the H100 needs about 3.36 times L40S inference throughput. Also require at least a 10% reduction in measured total dollars per successful equivalent issue date before switching. At the baseline backfill speed, L40S needs about 87% of the smaller A100's throughput to stay cheaper end to end.

Before promotion compare three equivalent cold and warm runs per candidate with isolated test prefixes and identical weights, initial conditions, leads and batch size. Include launch-to-termination EC2 time and failed attempts. Check memory, latency, forecast fields and completed products. The worker samples device memory every two seconds across frameworks and logs peak usage and elapsed time at the end of each chunk, including loading and writes. Brief peaks may be missed. Verify driver support, especially the 48 GB boundary for AIFS ENS v1. Never clear the shared archive for a timing test.

## Pilot spending limits

A hypothetical 40-run month uses the rows above in counts of 4, 1, 2, 1, 1, 20, 2, 1 and 8. Current Modal totals about $127.20, revised Modal $115.89 and AWS $134.55 including Google charges. The AWS portion is $103.56 of hosts and $6.73 of return traffic. About 202 GiB from Google costs another $24.26. With return allowances still available, totals are $124.21, $112.90 and $127.82 respectively. If AWS credits cover all AWS usage, the GCS component remains. Confirm eligible services and expiration before relying on credits.

The [optional S3 mirror](aws-batch.md#optional-selective-s3-mirror) changes the input side of this estimate. The December 16, 2026 inventory contained 122.56 GiB across models, observations and seasonal forecasts. New surviving files in those prefixes totaled 17.03 GiB over the preceding 30 days. At marginal rates, allow about $14.77 once per environment for the initial copy. At today's size the monthly cost is about $2.82 for [S3 Standard](https://aws.amazon.com/s3/pricing/), $2.04 in GCS egress for changes and $0.10 for [Fargate](https://aws.amazon.com/fargate/pricing/) and requests, plus $1.59 for 13.24 GiB of fresh trajectories read before sync. Each additional 17 GiB retained adds about $0.39/month. This excludes alarms, logs and retained images. Verify changes and overwrites in the sync logs. The first month can still incur direct GCS reads during seeding. The pilot assumes 188.94 GiB/month of avoided paid reads, with break-even over a year at about 71 GiB/month. Account allowances, credits and duplicate staging and production mirrors change the result.

1. Start with **$150/month before AWS credits** in a dedicated account and **$30/month for Google internet transfer** (250 paid GiB). The slower case above with 1.5 times CPU duration reaches $142.78 of AWS usage before registry and logging costs. Reserve at least 20% of the available credit balance. If lower, use 80% of eligible remaining credits divided by months until expiry as the AWS ceiling. Scale the pilot down to match.
2. Set `monthly_budget_usd = 150` in the [dedicated stack](../terraform/aws-batch/). It excludes credits and refunds and alerts at 50%, 80%, 100% actual and 100% projected. Subscribe and confirm an operator on `alert_topic`. This budget covers the whole account, including other services. Leave it unset for a shared account and use billing tags or a cost category. Monitor Google internet-transfer SKUs separately in Cloud Billing export, applying the same thresholds. Include existing Modal reads when allocating the Google budget.
3. Target one CPU and one GPU host. [Batch can overshoot by one instance per pool](https://docs.aws.amazon.com/batch/latest/userguide/allocation-strategies.html). [Budget alerts lag](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html). Neither is a hard cap. Initially review any job over $10 or two GPU-hours and keep scheduled catch-up disabled. At 80% pause new backfills and investigate. At 100% stop submissions, disable the queues and cancel pending or running jobs as appropriate. A runner switch alone leaves existing jobs active.
4. At this volume, prioritize long GPU runs first. Reconsider repeated cold starts, especially for short scheduled updates. An additional full read of the ensemble archive costs about $4.83 on Google. Before replicating to S3, compare that spend with a private snapshot's storage, synchronization, authorization and invalidation costs. Keep one authoritative result store.
