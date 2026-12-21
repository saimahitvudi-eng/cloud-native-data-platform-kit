# AWS example (Terraform sketch)

> **Example only.** This sketch shows one way to wire the data-quality
> check into an AWS data platform. It references no real account or
> data, and it is not a production-ready module.

## Pattern

```text
Batch producer ──▶ S3 landing bucket (incoming/*.json)
                        │  S3 ObjectCreated event
                        ▼
                   Lambda: quality check
                   (cloud-native-data-platform-kit)
                        │
            ┌───────────┴───────────┐
            ▼                       ▼
   CloudWatch metric        Structured JSON report
   QualityCheckFailures     in CloudWatch Logs
            │
            ▼
   CloudWatch alarm ──▶ SNS (optional email)
```

## What `main.tf` creates

- An S3 landing bucket with versioning, default encryption, and public
  access blocked.
- A Python 3.12 Lambda (least-privilege IAM: read the landing bucket,
  write logs, publish one custom metric) triggered by new objects under
  `incoming/`.
- CloudWatch alarms for quality-check failures and for Lambda errors,
  optionally notifying an SNS email subscription.

## Handler sketch

The Lambda deployment package is expected to contain this package plus a
small handler along these lines:

```python
import json
import os

import boto3

from cloud_native_data_platform_kit import validate_records

s3 = boto3.client("s3")
cloudwatch = boto3.client("cloudwatch")


def lambda_handler(event, context):
    record = event["Records"][0]["s3"]
    bucket = record["bucket"]["name"]
    key = record["object"]["key"]

    schema = json.loads(
        s3.get_object(Bucket=bucket, Key=os.environ["SCHEMA_KEY"])["Body"].read()
    )
    records = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())

    report = validate_records(records, schema)
    print(json.dumps({"key": key, **report}))

    cloudwatch.put_metric_data(
        Namespace=os.environ.get("METRIC_NAMESPACE", "DataPlatform/Quality"),
        MetricData=[{
            "MetricName": "QualityCheckFailures",
            "Value": report["failed_rules"],
            "Unit": "Count",
        }],
    )
    return {"status": report["status"], "score": report["score"]}
```

## Trying it

```bash
cd examples/aws
terraform init
terraform plan -var="landing_bucket_name=<a-globally-unique-name>"
# Build quality_check_lambda.zip (handler + src package) before applying.
```

Review IAM scope, bucket policies, KMS choices, and alarm routing for
your own environment before applying anything.
