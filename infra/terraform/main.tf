terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile # dev-time only; the deployed runtime uses its IAM roles
  default_tags {
    tags = {
      Project   = "storm-chasers-platform"
      Intent    = "INTENT-001"
      ManagedBy = "terraform"
    }
  }
}

data "aws_caller_identity" "me" {}
data "aws_partition" "p" {}

locals {
  name       = var.name_prefix
  account_id = data.aws_caller_identity.me.account_id
  bucket     = "${var.name_prefix}-artifacts-${local.account_id}-${var.region}"
  lambda_zip = "${path.module}/../../build/lambda.zip"
  common_env = {
    ARTIFACT_BUCKET        = aws_s3_bucket.artifacts.bucket
    ALLOWED_REPO_OWNERS    = join(",", var.allowed_repo_owners)
    GITHUB_APP_SECRET_ARN  = var.enable_github_app ? aws_secretsmanager_secret.github_app[0].arn : ""
    STORM_MODEL            = var.default_model_key
    STORM_MAX_TOTAL_TOKENS = tostring(var.max_total_tokens)
    LOG_LEVEL              = "INFO"
  }
}

# ---------------------------------------------------------------- storage

resource "aws_s3_bucket" "artifacts" {
  bucket        = local.bucket
  force_destroy = true # `make destroy` removes artifacts too; this is an experimental platform
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    id     = "expire-executions"
    status = "Enabled"
    filter { prefix = "executions/" }
    expiration { days = var.artifact_retention_days }
  }
}

resource "aws_s3_object" "lambda_zip" {
  bucket = aws_s3_bucket.artifacts.id
  key    = "lambda/lambda-${filemd5(local.lambda_zip)}.zip"
  source = local.lambda_zip
  etag   = filemd5(local.lambda_zip)
}

# ---------------------------------------------------------------- secrets (optional, private repos)

resource "aws_secretsmanager_secret" "github_app" {
  count                   = var.enable_github_app ? 1 : 0
  name                    = "${local.name}/github-app"
  description             = "GitHub App credentials JSON {app_id, private_key}. Value is set outside Terraform."
  recovery_window_in_days = 0
}

# ---------------------------------------------------------------- logs

resource "aws_cloudwatch_log_group" "gateway" {
  name              = "/aws/lambda/${local.name}-gateway"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/aws/lambda/${local.name}-worker"
  retention_in_days = var.log_retention_days
}
