# The Cloud Run runtime can submit and monitor this deployment's definitions.
data "google_service_account" "backend" {
  account_id = "almanac-backend${local.suffix}"
}

locals {
  submitter_role = "${local.name}-submit"
  submitter_arn  = "arn:aws:iam::${var.aws_account_id}:role/${local.submitter_role}"
  batch_arn      = "arn:aws:batch:${var.region}:${var.aws_account_id}"
  requests_arn   = "${aws_s3_bucket.requests.arn}/requests/*"
}

resource "aws_iam_role" "submitter" {
  name = local.submitter_role
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = "accounts.google.com" }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = { StringEquals = {
        "accounts.google.com:sub"  = data.google_service_account.backend.unique_id
        "accounts.google.com:aud"  = data.google_service_account.backend.unique_id
        "accounts.google.com:oaud" = local.submitter_arn
      } }
    }]
  })
}

resource "aws_iam_role_policy" "submitter" {
  role = aws_iam_role.submitter.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "s3:PutObject", Resource = local.requests_arn },
      {
        Effect = "Allow", Action = "s3:PutObjectTagging", Resource = local.requests_arn
        Condition = {
          StringEquals                = { "s3:RequestObjectTag/retired" = "true" }
          "ForAllValues:StringEquals" = { "s3:RequestObjectTagKeys" = ["retired"] }
        }
      },
      {
        Effect = "Allow"
        Action = "batch:SubmitJob"
        Resource = concat(
          [for q in aws_batch_job_queue.jobs : q.arn],
          [for k in keys(local.workloads) : "${local.batch_arn}:job-definition/${local.name}-${k}:*"]
        )
      },
      {
        # Batch authorizes both actions at creation. Require ownership even on a
        # SubmitJob that omits tags, and never replace another deployment's tag.
        Effect = "Allow", Action = ["batch:SubmitJob", "batch:TagResource"], Resource = "${local.batch_arn}:job/*"
        Condition = {
          Null                        = { "aws:ResourceTag/almanac" = "true" }
          StringEquals                = { "aws:RequestTag/almanac" = aws_s3_bucket.requests.id }
          "ForAllValues:StringEquals" = { "aws:TagKeys" = ["almanac"] }
        }
      },
      {
        Effect    = "Allow", Action = "batch:TerminateJob", Resource = "${local.batch_arn}:job/*"
        Condition = { StringEquals = { "aws:ResourceTag/almanac" = aws_s3_bucket.requests.id } }
      },
      {
        Effect    = "Allow", Action = ["batch:DescribeJobs", "batch:ListJobs"], Resource = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.region } }
      }
    ]
  })
}

resource "aws_iam_role" "instance" {
  name = "${local.name}-host"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "ecs" {
  role       = aws_iam_role.instance.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEC2ContainerServiceforEC2Role"
}

resource "aws_iam_instance_profile" "batch" {
  name = aws_iam_role.instance.name
  role = aws_iam_role.instance.name
}

locals {
  task_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.aws_account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:ecs:${var.region}:${var.aws_account_id}:*" }
      }
    }]
  })
}

resource "aws_iam_role" "worker" {
  name               = "${local.name}-worker"
  assume_role_policy = local.task_trust
}

resource "aws_iam_role_policy" "worker" {
  role = aws_iam_role.worker.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "s3:GetObject", Resource = local.requests_arn }]
  })
}

# Direct federation avoids static keys and service account impersonation.
resource "google_iam_workload_identity_pool" "workers" {
  workload_identity_pool_id = "${local.name}-aws"
}

resource "google_iam_workload_identity_pool_provider" "workers" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.workers.workload_identity_pool_id
  workload_identity_pool_provider_id = "batch"
  aws {
    account_id = var.aws_account_id
  }
  attribute_mapping = {
    "google.subject"     = "assertion.arn"
    "attribute.aws_role" = "assertion.arn.extract('assumed-role/{role}/')"
  }
  attribute_condition = join(" || ", [
    for role in concat([aws_iam_role.worker.name], aws_iam_role.mirror[*].name) :
    "assertion.arn.startsWith('arn:aws:sts::${var.aws_account_id}:assumed-role/${role}/')"
  ])
}

locals {
  principal = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.workers.name}/attribute.aws_role/${aws_iam_role.worker.name}"
}

resource "google_storage_bucket_iam_member" "read_data" {
  bucket = local.data
  role   = "roles/storage.objectViewer"
  member = local.principal
}

resource "google_storage_bucket_iam_member" "trajectories" {
  bucket = local.data
  role   = "roles/storage.objectUser"
  member = local.principal
  condition {
    title      = "trajectory-cache-${var.environment}"
    expression = "resource.name.startsWith('projects/_/buckets/${local.data}/objects/season-forecasts/')"
  }
}

resource "google_storage_bucket_iam_member" "job_outputs" {
  bucket = local.outputs
  role   = "roles/storage.objectUser"
  member = local.principal
}
