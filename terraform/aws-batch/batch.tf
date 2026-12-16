resource "aws_launch_template" "host" {
  for_each    = local.hosts
  name_prefix = "${local.name}-${each.key}-"
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      encrypted             = true
      volume_type           = "gp3"
      volume_size           = each.value.disk
      delete_on_termination = true
    }
  }
}

resource "aws_batch_compute_environment" "pool" {
  for_each    = local.hosts
  name_prefix = "${local.name}-${each.key}-"
  type        = "MANAGED"
  compute_resources {
    type                = "EC2"
    allocation_strategy = "BEST_FIT_PROGRESSIVE"
    min_vcpus           = 0
    max_vcpus           = each.value.limit
    instance_type       = each.value.types
    instance_role       = aws_iam_instance_profile.batch.arn
    security_group_ids  = [aws_security_group.worker.id]
    subnets             = [for s in aws_subnet.batch : s.id]
    tags                = merge(local.tags, { Name = "${local.name}-${each.key}" })
    ec2_configuration {
      image_type = each.value.ami
    }
    launch_template {
      launch_template_id = aws_launch_template.host[each.key].id
      version            = tostring(aws_launch_template.host[each.key].latest_version)
    }
  }
  lifecycle {
    create_before_destroy = true
    ignore_changes        = [compute_resources[0].desired_vcpus]
    precondition {
      condition     = alltrue([for model in local.models : model.gpu_memory_gb <= local.gpu.vram])
      error_message = "The selected GPU has less video memory than a registered model requires."
    }
  }
  depends_on = [aws_iam_role_policy_attachment.ecs, aws_route_table_association.batch]
}

resource "aws_batch_job_queue" "jobs" {
  for_each = local.hosts
  name     = "${local.name}-${each.key}"
  state    = "ENABLED"
  priority = 1
  compute_environment_order {
    order               = 1
    compute_environment = aws_batch_compute_environment.pool[each.key].arn
  }
  job_state_time_limit_action {
    action           = "CANCEL"
    state            = "RUNNABLE"
    reason           = "CAPACITY:INSUFFICIENT_INSTANCE_CAPACITY"
    max_time_seconds = 14400
  }
}

resource "aws_cloudwatch_log_group" "jobs" {
  name              = "/aws/batch/${local.name}"
  retention_in_days = 30
}

resource "aws_batch_job_definition" "workload" {
  for_each = var.images == null ? {} : local.workloads
  name     = "${local.name}-${each.key}"
  type     = "container"
  # A Cloud Run revision may still be submitting the previous digest.
  deregister_on_new_revision = false
  platform_capabilities      = ["EC2"]
  timeout {
    attempt_duration_seconds = each.value.hours * 3600
  }
  retry_strategy {
    attempts = 2
    evaluate_on_exit {
      on_status_reason = "Host EC2*"
      action           = "RETRY"
    }
    evaluate_on_exit {
      on_reason = "*"
      action    = "EXIT"
    }
  }
  container_properties = jsonencode({
    image           = "${aws_ecr_repository.worker[each.value.pool].repository_url}@${var.images[each.value.pool]}"
    command         = [each.key, "Ref::job_id", "Ref::digest"]
    jobRoleArn      = aws_iam_role.worker.arn
    user            = "10001"
    privileged      = false
    linuxParameters = { initProcessEnabled = true, sharedMemorySize = 4096 }
    resourceRequirements = concat([
      { type = "VCPU", value = tostring(each.value.vcpu) },
      { type = "MEMORY", value = tostring(each.value.memory) },
    ], each.key == "rollout" ? [{ type = "GPU", value = "1" }] : [])
    environment = concat([
      { name = "ALMANAC_REQUEST_BUCKET", value = aws_s3_bucket.requests.id },
      { name = "ALMANAC_GOOGLE_AUDIENCE", value = "//iam.googleapis.com/${google_iam_workload_identity_pool_provider.workers.name}" },
      { name = "GOOGLE_CLOUD_PROJECT", value = var.google_project },
      { name = "GCS_DATA_BUCKET", value = local.data },
      { name = "GCS_OUTPUTS_BUCKET", value = local.outputs },
      { name = "AWS_REGION", value = var.region },
      { name = "AWS_EC2_METADATA_DISABLED", value = "true" },
      { name = "ALMANAC_TRAINING_CORES", value = tostring(each.value.vcpu) },
      ], local.mirror_reads && each.value.pool == "cpu" ? [
      { name = "ALMANAC_MIRROR_BUCKET", value = aws_s3_bucket.mirror[0].bucket }
    ] : [])
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.jobs.name
        awslogs-region        = var.region
        awslogs-stream-prefix = each.key
      }
    }
  })
}

output "repositories" {
  value = { for pool, repo in aws_ecr_repository.worker : pool => repo.repository_url }
}

output "cloud_run_config" {
  value = var.images == null ? null : merge({
    region    = var.region
    role_arn  = aws_iam_role.submitter.arn
    bucket    = aws_s3_bucket.requests.id
    cpu_queue = aws_batch_job_queue.jobs["cpu"].arn
    gpu_queue = aws_batch_job_queue.jobs["gpu"].arn
  }, { for name, definition in aws_batch_job_definition.workload : name => definition.arn })
}
