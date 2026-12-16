# A queue blocker or failure remains visible even if the API is scaled to zero.
resource "aws_sns_topic" "alerts" {
  name = "${local.name}-jobs"
}

resource "aws_cloudwatch_event_rule" "problem" {
  name = "${local.name}-job-problems"
  event_pattern = jsonencode({
    source = ["aws.batch"]
    "$or" = [
      { "detail-type" = ["Batch Job State Change"], detail = {
        jobQueue = local.monitored_queues, status = ["FAILED"]
      } },
      { "detail-type" = ["Batch Job Queue Blocked"], detail = {
        jobQueue = local.monitored_queues
      } }
    ]
  })
}

resource "aws_sns_topic_policy" "alerts" {
  arn = aws_sns_topic.alerts.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Effect = "Allow", Principal = { Service = "events.amazonaws.com" }
      Action = "sns:Publish", Resource = aws_sns_topic.alerts.arn
      }], try(var.mirror.schedule_enabled, false) ? [{
      Effect = "Allow", Principal = { Service = "cloudwatch.amazonaws.com" }
      Action = "sns:Publish", Resource = aws_sns_topic.alerts.arn
      Condition = {
        ArnEquals = { "aws:SourceArn" = "arn:aws:cloudwatch:${var.region}:${var.aws_account_id}:alarm:${local.mirror_name}-delivery" }
      }
      }] : [], var.monthly_budget_usd == null ? [] : [{
      Effect = "Allow", Principal = { Service = "budgets.amazonaws.com" }
      Action = "sns:Publish", Resource = aws_sns_topic.alerts.arn
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.aws_account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:budgets::${var.aws_account_id}:*" }
      }
    }])
  })
}

resource "aws_budgets_budget" "account" {
  count        = var.monthly_budget_usd == null ? 0 : 1
  name         = "${local.name}-jobs"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_types {
    include_credit = false
    include_refund = false
  }

  dynamic "notification" {
    for_each = { for level in [50, 80, 100] : level => level }
    content {
      comparison_operator       = "GREATER_THAN"
      threshold                 = notification.value
      threshold_type            = "PERCENTAGE"
      notification_type         = "ACTUAL"
      subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
    }
  }
  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 100
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }
  depends_on = [aws_sns_topic_policy.alerts]
}

resource "aws_cloudwatch_event_target" "alert" {
  rule = aws_cloudwatch_event_rule.problem.name
  arn  = aws_sns_topic.alerts.arn
  input_transformer {
    input_paths    = { event = "$.detail-type", queue = "$.detail.jobQueue" }
    input_template = "\"<event> in <queue>. Check the Batch console and worker logs.\""
  }
}

output "alert_topic" {
  value = aws_sns_topic.alerts.arn
}
