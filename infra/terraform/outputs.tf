output "api_url" {
  value = aws_api_gateway_stage.v1.invoke_url
}

output "api_key" {
  value     = aws_api_gateway_api_key.client.value
  sensitive = true
}

output "artifact_bucket" {
  value = aws_s3_bucket.artifacts.bucket
}

output "worker_function" {
  value = aws_lambda_function.worker.function_name
}

output "invoke_policy_arn" {
  description = "Attach to IAM principals allowed to call the API."
  value       = aws_iam_policy.invoke.arn
}

output "github_app_secret_arn" {
  value = var.enable_github_app ? aws_secretsmanager_secret.github_app[0].arn : null
}

output "region" {
  value = var.region
}
