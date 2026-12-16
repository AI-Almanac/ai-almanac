resource "aws_ecr_repository" "worker" {
  for_each             = toset(concat(keys(local.hosts), var.mirror == null ? [] : ["mirror"]))
  name                 = "${local.name}/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_s3_bucket" "requests" {
  bucket = "${local.name}-requests-${var.aws_account_id}-${var.region}"
}

resource "aws_s3_bucket_public_access_block" "requests" {
  bucket                  = aws_s3_bucket.requests.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "requests" {
  bucket = aws_s3_bucket.requests.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "requests" {
  bucket = aws_s3_bucket.requests.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "tls" {
  bucket = aws_s3_bucket.requests.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Deny", Action = "s3:*", Principal = "*"
      Resource  = [aws_s3_bucket.requests.arn, "${aws_s3_bucket.requests.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

resource "aws_s3_bucket_lifecycle_configuration" "requests" {
  bucket = aws_s3_bucket.requests.id
  rule {
    id     = "expire-retired-inputs"
    status = "Enabled"
    filter {
      and {
        prefix = "requests/"
        tags   = { retired = "true" }
      }
    }
    expiration {
      days = 7
    }
  }
}
