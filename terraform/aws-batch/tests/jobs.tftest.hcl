mock_provider "aws" {
  mock_resource "aws_iam_instance_profile" {
    defaults = { arn = "arn:aws:iam::000000000000:instance-profile/test" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::000000000000:role/test" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:000000000000:test" }
  }
  mock_resource "aws_batch_compute_environment" {
    defaults = { arn = "arn:aws:batch:us-east-1:000000000000:compute-environment/test" }
  }
  mock_resource "aws_batch_job_queue" {
    defaults = { arn = "arn:aws:batch:us-east-1:000000000000:job-queue/test" }
  }
  mock_resource "aws_batch_job_definition" {
    defaults = { arn = "arn:aws:batch:us-east-1:000000000000:job-definition/test:1" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::almanac-test" }
  }
  mock_resource "aws_cloudwatch_event_rule" {
    defaults = { arn = "arn:aws:events:us-east-1:000000000000:rule/test" }
  }
  mock_resource "aws_launch_template" {
    defaults = { id = "lt-0123456789abcdef0", latest_version = 1 }
  }
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
}
mock_provider "google" {
  mock_data "google_service_account" {
    defaults = { unique_id = "123456789123456789123" }
  }
}

variables {
  aws_account_id = "000000000000"
  google_project = "almanac-local"
  region         = "us-east-1"
  environment    = "staging"
}

run "bootstrap" {
  command = plan
  assert {
    condition     = length(aws_ecr_repository.worker) == 2 && length(aws_batch_job_definition.workload) == 0
    error_message = "Repository bootstrap must not launch unpinned workloads."
  }
}

run "worker_plan" {
  command = plan
  assert {
    condition = alltrue([for model in local.models :
      local.model_vram[model.id] >= model.gpu_memory_gb &&
      (!try(model.ensemble, false) || coalesce(try(model.nensemble_batch, null), 1) <= 1 ||
      coalesce(try(model.nensemble, null), 8) <= 1 || local.model_vram[model.id] >= 80)
    ])
    error_message = "Parallel ensemble members require an 80 GB or larger host."
  }
  variables {
    images = { cpu = "sha256:${sha256("cpu")}", gpu = "sha256:${sha256("gpu")}" }
  }
  assert {
    condition = (
      length(aws_s3_bucket.mirror) == 0 && length(aws_iam_role.mirror) == 0 &&
      length(aws_batch_compute_environment.mirror) == 0 && length(aws_cloudwatch_event_rule.mirror) == 0
    )
    error_message = "The default worker deployment must not create a data mirror."
  }
  assert {
    condition     = alltrue([for pool in aws_batch_compute_environment.pool : pool.compute_resources[0].min_vcpus == 0])
    error_message = "Both pools must scale down to zero."
  }
  assert {
    condition     = length(aws_batch_job_definition.workload) == 4 && alltrue([for job in aws_batch_job_definition.workload : job.timeout[0].attempt_duration_seconds <= 43200])
    error_message = "Each workload needs a timeout."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.requests.block_public_policy && aws_s3_bucket_public_access_block.requests.restrict_public_buckets
    error_message = "Job requests must be private."
  }
  assert {
    condition     = one(one(aws_s3_bucket_lifecycle_configuration.requests.rule[0].filter).and).tags["retired"] == "true"
    error_message = "A queued publication task can outlive seven days of GPU work. Only retire finished manifests."
  }
  assert {
    condition = length([
      for statement in jsondecode(aws_iam_role_policy.submitter.policy).Statement : statement
      if try(contains(statement.Action, "batch:SubmitJob") &&
        contains(statement.Action, "batch:TagResource") &&
        statement.Condition.StringEquals["aws:RequestTag/almanac"] == aws_s3_bucket.requests.id &&
      statement.Condition.Null["aws:ResourceTag/almanac"] == "true", false)
    ]) == 1
    error_message = "Submission must require the deployment tag and prevent taking over another deployment's tagged job."
  }
  assert {
    condition = (
      length(aws_budgets_budget.account) == 0 &&
      aws_batch_compute_environment.pool["gpu"].compute_resources[0].max_vcpus == 8 &&
      one(aws_batch_compute_environment.pool["gpu"].compute_resources[0].instance_type) == "g6e.2xlarge" &&
      local.workloads.rollout.memory < 65536 && local.gpu.vram == 48 &&
      local.workloads.blend.vcpu == aws_batch_compute_environment.pool["cpu"].compute_resources[0].max_vcpus
    )
    error_message = "Default to one L40S and leave room for the host agent. Account alerts require opt-in."
  }
}

run "dedicated_account" {
  command = plan
  variables {
    gpu_instance_type  = "g7e.4xlarge"
    monthly_budget_usd = 150
  }
  assert {
    condition = (
      aws_batch_compute_environment.pool["gpu"].compute_resources[0].max_vcpus == 16 &&
      !one(aws_budgets_budget.account[0].cost_types).include_credit &&
      length(aws_budgets_budget.account[0].notification) == 4
    )
    error_message = "Resize the pool with the host and alert on costs before credits."
  }
}

run "reject_eight_gpu_hosts" {
  command = plan
  variables {
    gpu_instance_type = "p4d.24xlarge"
  }
  expect_failures = [var.gpu_instance_type]
}

run "mirror_bootstrap" {
  command = plan
  variables {
    mirror = {}
  }
  assert {
    condition = (
      contains(keys(aws_ecr_repository.worker), "mirror") &&
      aws_s3_bucket_public_access_block.mirror[0].block_public_acls &&
      aws_s3_bucket_public_access_block.mirror[0].block_public_policy &&
      aws_s3_bucket_public_access_block.mirror[0].ignore_public_acls &&
      aws_s3_bucket_public_access_block.mirror[0].restrict_public_buckets &&
      length(aws_batch_job_definition.mirror) == 0 &&
      length(aws_iam_role_policy.mirror_read) == 0
    )
    error_message = "Bootstrap only encrypted, private storage and an image repository."
  }
}

run "mirror_manual_seed" {
  command = plan
  variables {
    mirror = { image_digest = "sha256:${sha256("seed")}" }
  }
  assert {
    condition = (
      aws_cloudwatch_event_rule.mirror[0].state == "DISABLED" &&
      length(aws_cloudwatch_metric_alarm.mirror_delivery) == 0 &&
      length(aws_iam_role_policy.mirror_read) == 0 &&
      aws_batch_compute_environment.mirror[0].compute_resources[0].type == "FARGATE" &&
      aws_batch_compute_environment.mirror[0].compute_resources[0].max_vcpus == 1 &&
      aws_batch_job_definition.mirror[0].timeout[0].attempt_duration_seconds == 21600 &&
      google_storage_bucket_iam_member.mirror[0].role == "roles/storage.objectViewer"
    )
    error_message = "Manual seed may read GCS, with a timeout and no scheduled spend or worker reads."
  }
}

run "mirror_active" {
  command = plan
  variables {
    images = { cpu = "sha256:${sha256("cpu")}", gpu = "sha256:${sha256("gpu")}" }
    mirror = { image_digest = "sha256:${sha256("sync")}", schedule_enabled = true, read_enabled = true }
  }
  assert {
    condition = (
      aws_cloudwatch_event_rule.mirror[0].state == "ENABLED" &&
      aws_cloudwatch_event_rule.mirror[0].schedule_expression == "cron(0 3 * * ? *)" &&
      length(aws_cloudwatch_metric_alarm.mirror_delivery) == 1 &&
      length(local.monitored_queues) == 3 &&
      length(aws_batch_job_definition.workload) == 4 &&
      length(aws_cloudwatch_event_target.mirror[0].batch_target) == 1
    )
    error_message = "Schedule the sync separately and monitor delivery and task failures."
  }
  assert {
    condition = (
      one(jsondecode(aws_iam_role_policy.mirror_read[0].policy).Statement).Action == "s3:GetObject" &&
      toset(one(jsondecode(aws_iam_role_policy.mirror_read[0].policy).Statement).Resource) ==
      toset([for prefix in ["models", "obs", "season-forecasts"] : "arn:aws:s3:::${aws_s3_bucket.mirror[0].bucket}/${prefix}/*"])
    )
    error_message = "The compute role may only read the three selected mirror prefixes."
  }
}

run "reject_unpinned_mirror" {
  command = plan
  variables {
    mirror = { schedule_enabled = true }
  }
  expect_failures = [var.mirror]
}
