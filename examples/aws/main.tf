# EXAMPLE ONLY — a sketch of how the data-quality check can run on AWS.
#
# Pattern: batch files land in S3 -> S3 event triggers a Lambda that runs
# the cloud-native-data-platform-kit quality validation -> failures raise
# a CloudWatch metric/alarm so on-call sees bad data before downstream
# consumers do.
#
# This is illustrative infrastructure, not a production module. Review
# IAM, encryption, and alerting choices for your own environment before
# applying anything. No real account, bucket, or data is referenced.

terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

variable "aws_region" {
  description = "AWS region for the example resources."
  type        = string
  default     = "us-east-1"
}

variable "landing_bucket_name" {
  description = "Name for the example S3 landing bucket (must be globally unique)."
  type        = string
  default     = "example-data-platform-landing"
}

variable "lambda_package_path" {
  description = "Path to a zip containing the Lambda handler and this package."
  type        = string
  default     = "quality_check_lambda.zip"
}

variable "alarm_email" {
  description = "Optional email for alarm notifications (leave empty to skip SNS)."
  type        = string
  default     = ""
}

provider "aws" {
  region = var.aws_region
}

# ---------------------------------------------------------------------------
# Landing bucket for incoming batch files
# ---------------------------------------------------------------------------

resource "aws_s3_bucket" "landing" {
  bucket = var.landing_bucket_name
}

resource "aws_s3_bucket_versioning" "landing" {
  bucket = aws_s3_bucket.landing.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "landing" {
  bucket = aws_s3_bucket.landing.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "landing" {
  bucket                  = aws_s3_bucket.landing.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ---------------------------------------------------------------------------
# Lambda that runs the data-quality validation
# ---------------------------------------------------------------------------

resource "aws_iam_role" "quality_check" {
  name = "example-data-quality-check"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "quality_check" {
  name = "example-data-quality-check"
  role = aws_iam_role.quality_check.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.landing.arn}/*"
      },
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents",
          "cloudwatch:PutMetricData",
        ]
        Resource = "*"
      },
    ]
  })
}

resource "aws_cloudwatch_log_group" "quality_check" {
  name              = "/aws/lambda/example-data-quality-check"
  retention_in_days = 14
}

resource "aws_lambda_function" "quality_check" {
  function_name = "example-data-quality-check"
  description   = "Runs cloud-native-data-platform-kit quality checks on new S3 objects."
  role          = aws_iam_role.quality_check.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.12"
  filename      = var.lambda_package_path
  timeout       = 120
  memory_size   = 512

  environment {
    variables = {
      # Key of the JSON schema object inside the landing bucket.
      SCHEMA_KEY = "schemas/orders_schema.json"
      # Custom CloudWatch namespace for quality metrics.
      METRIC_NAMESPACE = "DataPlatform/Quality"
    }
  }

  depends_on = [aws_cloudwatch_log_group.quality_check]
}

resource "aws_lambda_permission" "allow_s3" {
  statement_id  = "AllowS3Invoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.quality_check.function_name
  principal     = "s3.amazonaws.com"
  source_arn    = aws_s3_bucket.landing.arn
}

resource "aws_s3_bucket_notification" "landing" {
  bucket = aws_s3_bucket.landing.id

  lambda_function {
    lambda_function_arn = aws_lambda_function.quality_check.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "incoming/"
    filter_suffix       = ".json"
  }

  depends_on = [aws_lambda_permission.allow_s3]
}

# ---------------------------------------------------------------------------
# Alarm: page a human when quality checks start failing
# ---------------------------------------------------------------------------

resource "aws_sns_topic" "quality_alerts" {
  count = var.alarm_email != "" ? 1 : 0
  name  = "example-data-quality-alerts"
}

resource "aws_sns_topic_subscription" "quality_alerts_email" {
  count     = var.alarm_email != "" ? 1 : 0
  topic_arn = aws_sns_topic.quality_alerts[0].arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

resource "aws_cloudwatch_metric_alarm" "quality_failures" {
  alarm_name          = "example-data-quality-failures"
  alarm_description   = "Data-quality validation failures detected in landing bucket."
  namespace           = "DataPlatform/Quality"
  metric_name         = "QualityCheckFailures"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"

  alarm_actions = var.alarm_email != "" ? [aws_sns_topic.quality_alerts[0].arn] : []
}

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  alarm_name          = "example-data-quality-lambda-errors"
  alarm_description   = "The data-quality Lambda itself is erroring."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = aws_lambda_function.quality_check.function_name
  }

  alarm_actions = var.alarm_email != "" ? [aws_sns_topic.quality_alerts[0].arn] : []
}

output "landing_bucket" {
  description = "Example landing bucket name."
  value       = aws_s3_bucket.landing.bucket
}

output "quality_check_lambda" {
  description = "Example quality-check Lambda function name."
  value       = aws_lambda_function.quality_check.function_name
}
