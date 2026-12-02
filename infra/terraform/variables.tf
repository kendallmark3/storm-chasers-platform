variable "region" {
  type    = string
  default = "us-east-1"
}

variable "aws_profile" {
  description = "Local AWS CLI profile used to deploy (dev only). null = default credential chain."
  type        = string
  default     = null
}

variable "name_prefix" {
  type    = string
  default = "storm-chasers"
}

variable "allowed_repo_owners" {
  description = "GitHub owners this deployment may analyse. Empty list = any public repository."
  type        = list(string)
  default     = []
}

variable "enable_github_app" {
  description = "Create the Secrets Manager secret for GitHub App credentials (needed for private repos)."
  type        = bool
  default     = false
}

variable "default_model_key" {
  description = "Model key from config/models.yaml used as the primary model."
  type        = string
  default     = "claude-sonnet"
}

variable "max_total_tokens" {
  description = "Model token budget per execution."
  type        = number
  default     = 200000
}

variable "worker_reserved_concurrency" {
  description = "Cap on concurrent analyses (cost control). -1 = unreserved."
  type        = number
  default     = -1
}

variable "api_rate_limit" {
  type    = number
  default = 1
}

variable "api_burst_limit" {
  type    = number
  default = 5
}

variable "daily_request_quota" {
  type    = number
  default = 200
}

variable "artifact_retention_days" {
  type    = number
  default = 30
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "budget_alert_email" {
  description = "If set, creates a monthly AWS Budget alert at 80% of monthly_budget_usd."
  type        = string
  default     = ""
}

variable "monthly_budget_usd" {
  type    = number
  default = 20
}
