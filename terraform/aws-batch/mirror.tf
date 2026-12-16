# The cache is disposable. It must never share lifecycle rules with job requests.
locals {
  mirror_sync      = try(var.mirror.image_digest, null) != null
  mirror_reads     = try(var.mirror.read_enabled, false)
  mirror_name      = "${local.name}-mirror"
  mirror_bucket    = "${local.mirror_name}-${var.aws_account_id}-${var.region}"
  mirror_prefixes  = ["models/", "obs/", "season-forecasts/"]
  mirror_objects   = [for prefix in local.mirror_prefixes : "arn:aws:s3:::${local.mirror_bucket}/${prefix}*"]
  monitored_queues = concat([for q in aws_batch_job_queue.jobs : q.arn], aws_batch_job_queue.mirror[*].arn)
}

resource "aws_s3_bucket" "mirror" {
  count  = var.mirror == null ? 0 : 1
  bucket = local.mirror_bucket
}

resource "aws_s3_bucket_public_access_block" "mirror" {
  count                   = length(aws_s3_bucket.mirror)
  bucket                  = aws_s3_bucket.mirror[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "mirror" {
  count  = length(aws_s3_bucket.mirror)
  bucket = aws_s3_bucket.mirror[0].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "mirror" {
  count  = length(aws_s3_bucket.mirror)
  bucket = aws_s3_bucket.mirror[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "mirror" {
  count  = length(aws_s3_bucket.mirror)
  bucket = aws_s3_bucket.mirror[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Deny", Action = "s3:*", Principal = "*"
      Resource  = [aws_s3_bucket.mirror[0].arn, "${aws_s3_bucket.mirror[0].arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

resource "aws_s3_bucket_lifecycle_configuration" "mirror" {
  count  = length(aws_s3_bucket.mirror)
  bucket = aws_s3_bucket.mirror[0].id
  rule {
    id     = "abort-interrupted-sync"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

resource "aws_iam_role_policy" "mirror_read" {
  count = local.mirror_reads ? 1 : 0
  role  = aws_iam_role.worker.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "s3:GetObject", Resource = local.mirror_objects }]
  })
}

# Only the sync role may update the cache. Its Google identity is read-only.
resource "aws_iam_role" "mirror" {
  count              = local.mirror_sync ? 1 : 0
  name               = local.mirror_name
  assume_role_policy = local.task_trust
}

resource "google_storage_bucket_iam_member" "mirror" {
  count  = local.mirror_sync ? 1 : 0
  bucket = local.data
  role   = "roles/storage.objectViewer"
  member = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.workers.name}/attribute.aws_role/${aws_iam_role.mirror[0].name}"
  condition {
    title = "mirror-inputs-${var.environment}"
    # List is evaluated against the bucket. Downloads are checked against the object.
    expression = join(" || ", concat(["resource.name == 'projects/_/buckets/${local.data}'"], [
      for prefix in local.mirror_prefixes :
      "resource.name.startsWith('projects/_/buckets/${local.data}/objects/${prefix}')"
    ]))
  }
}

resource "aws_iam_role_policy" "mirror" {
  count = local.mirror_sync ? 1 : 0
  role  = aws_iam_role.mirror[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.mirror[0].arn
        Condition = { StringEquals = { "s3:prefix" = local.mirror_prefixes } }
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:DeleteObject"]
        Resource = local.mirror_objects
      }
    ]
  })
}

resource "aws_iam_role" "mirror_execution" {
  count              = local.mirror_sync ? 1 : 0
  name               = "${local.mirror_name}-execution"
  assume_role_policy = local.task_trust
}

resource "aws_iam_role_policy" "mirror_execution" {
  count = local.mirror_sync ? 1 : 0
  role  = aws_iam_role.mirror_execution[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" },
      {
        Effect   = "Allow"
        Action   = ["ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage", "ecr:BatchCheckLayerAvailability"]
        Resource = aws_ecr_repository.worker["mirror"].arn
      },
      {
        Effect   = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.jobs.arn}:*"
      }
    ]
  })
}

resource "aws_batch_compute_environment" "mirror" {
  count       = local.mirror_sync ? 1 : 0
  name_prefix = "${local.mirror_name}-"
  type        = "MANAGED"
  compute_resources {
    type               = "FARGATE"
    max_vcpus          = 1
    security_group_ids = [aws_security_group.worker.id]
    subnets            = [for s in aws_subnet.batch : s.id]
  }
  lifecycle {
    create_before_destroy = true
  }
  depends_on = [aws_route_table_association.batch]
}

resource "aws_batch_job_queue" "mirror" {
  count    = local.mirror_sync ? 1 : 0
  name     = local.mirror_name
  state    = "ENABLED"
  priority = 1
  compute_environment_order {
    order               = 1
    compute_environment = aws_batch_compute_environment.mirror[0].arn
  }
}

resource "aws_batch_job_definition" "mirror" {
  count                 = local.mirror_sync ? 1 : 0
  name                  = local.mirror_name
  type                  = "container"
  platform_capabilities = ["FARGATE"]
  timeout {
    attempt_duration_seconds = 21600
  }
  retry_strategy {
    attempts = 1
  }
  container_properties = jsonencode({
    image                = "${aws_ecr_repository.worker["mirror"].repository_url}@${var.mirror.image_digest}"
    executionRoleArn     = aws_iam_role.mirror_execution[0].arn
    jobRoleArn           = aws_iam_role.mirror[0].arn
    user                 = "10001"
    networkConfiguration = { assignPublicIp = "ENABLED" }
    resourceRequirements = [
      { type = "VCPU", value = "0.5" }, { type = "MEMORY", value = "1024" }
    ]
    environment = [
      { name = "ALMANAC_GOOGLE_AUDIENCE", value = "//iam.googleapis.com/${google_iam_workload_identity_pool_provider.workers.name}" },
      { name = "GOOGLE_CLOUD_PROJECT", value = var.google_project },
      { name = "GCS_DATA_BUCKET", value = local.data },
      { name = "ALMANAC_MIRROR_BUCKET", value = aws_s3_bucket.mirror[0].bucket },
      { name = "AWS_REGION", value = var.region },
      { name = "AWS_EC2_METADATA_DISABLED", value = "true" }
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.jobs.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "mirror"
      }
    }
  })
}

resource "aws_cloudwatch_event_rule" "mirror" {
  count               = local.mirror_sync ? 1 : 0
  name                = "${local.mirror_name}-daily"
  schedule_expression = "cron(0 3 * * ? *)"
  state               = var.mirror.schedule_enabled ? "ENABLED" : "DISABLED"
}

resource "aws_iam_role" "schedule" {
  count = local.mirror_sync ? 1 : 0
  name  = "${local.mirror_name}-schedule"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow", Principal = { Service = "events.amazonaws.com" }, Action = "sts:AssumeRole"
      Condition = { ArnEquals = { "aws:SourceArn" = aws_cloudwatch_event_rule.mirror[0].arn } }
    }]
  })
}

resource "aws_iam_role_policy" "schedule" {
  count = local.mirror_sync ? 1 : 0
  role  = aws_iam_role.schedule[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow", Action = "batch:SubmitJob",
      Resource = [aws_batch_job_queue.mirror[0].arn, aws_batch_job_definition.mirror[0].arn, "${local.batch_arn}:job/*"]
    }]
  })
}

resource "aws_cloudwatch_event_target" "mirror" {
  count    = local.mirror_sync ? 1 : 0
  rule     = aws_cloudwatch_event_rule.mirror[0].name
  arn      = aws_batch_job_queue.mirror[0].arn
  role_arn = aws_iam_role.schedule[0].arn
  batch_target {
    job_definition = aws_batch_job_definition.mirror[0].arn
    job_name       = local.mirror_name
  }
  retry_policy {
    maximum_event_age_in_seconds = 3600
    maximum_retry_attempts       = 1
  }
  depends_on = [
    aws_iam_role_policy.schedule, aws_iam_role_policy.mirror, aws_iam_role_policy.mirror_execution,
    google_storage_bucket_iam_member.mirror, aws_s3_bucket_policy.mirror, aws_s3_bucket_public_access_block.mirror
  ]
}

resource "aws_cloudwatch_metric_alarm" "mirror_delivery" {
  count               = try(var.mirror.schedule_enabled, false) ? 1 : 0
  alarm_name          = "${local.mirror_name}-delivery"
  alarm_description   = "EventBridge failed to submit the daily data mirror job."
  namespace           = "AWS/Events"
  metric_name         = "FailedInvocations"
  dimensions          = { RuleName = aws_cloudwatch_event_rule.mirror[0].name }
  period              = 300
  evaluation_periods  = 1
  statistic           = "Sum"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

output "mirror" {
  value = local.mirror_sync ? {
    bucket     = aws_s3_bucket.mirror[0].bucket
    queue      = aws_batch_job_queue.mirror[0].arn
    definition = aws_batch_job_definition.mirror[0].arn
  } : null
}
