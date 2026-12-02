# AI Gateway: API Gateway REST API. Authentication = IAM SigV4; rate limits = API key + usage plan.

resource "aws_api_gateway_rest_api" "api" {
  name        = "${local.name}-gateway"
  description = "Storm Chasers AI Gateway"
  endpoint_configuration { types = ["REGIONAL"] }
}

resource "aws_api_gateway_resource" "health" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "health"
}

resource "aws_api_gateway_resource" "assessments" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "assessments"
}

resource "aws_api_gateway_resource" "assessment" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.assessments.id
  path_part   = "{execution_id}"
}

locals {
  routes = {
    health = { resource_id = aws_api_gateway_resource.health.id, method = "GET", auth = "AWS_IAM" }
    submit = { resource_id = aws_api_gateway_resource.assessments.id, method = "POST", auth = "AWS_IAM" }
    status = { resource_id = aws_api_gateway_resource.assessment.id, method = "GET", auth = "AWS_IAM" }
  }
}

resource "aws_api_gateway_method" "m" {
  for_each         = local.routes
  rest_api_id      = aws_api_gateway_rest_api.api.id
  resource_id      = each.value.resource_id
  http_method      = each.value.method
  authorization    = each.value.auth
  api_key_required = true
}

resource "aws_api_gateway_integration" "i" {
  for_each                = local.routes
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id             = each.value.resource_id
  http_method             = aws_api_gateway_method.m[each.key].http_method
  integration_http_method = "POST"
  type                    = "AWS_PROXY"
  uri                     = aws_lambda_function.gateway.invoke_arn
  timeout_milliseconds    = 20000
}

resource "aws_api_gateway_deployment" "d" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  triggers = {
    redeploy = sha1(jsonencode([local.routes, aws_api_gateway_integration.i]))
  }
  lifecycle { create_before_destroy = true }
  depends_on = [aws_api_gateway_integration.i]
}

resource "aws_api_gateway_stage" "v1" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  deployment_id = aws_api_gateway_deployment.d.id
  stage_name    = "v1"
}

resource "aws_api_gateway_method_settings" "all" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  stage_name  = aws_api_gateway_stage.v1.stage_name
  method_path = "*/*"
  settings {
    throttling_rate_limit  = var.api_rate_limit
    throttling_burst_limit = var.api_burst_limit
    metrics_enabled        = true
  }
}

resource "aws_api_gateway_api_key" "client" {
  name = "${local.name}-client"
}

resource "aws_api_gateway_usage_plan" "plan" {
  name = "${local.name}-plan"
  api_stages {
    api_id = aws_api_gateway_rest_api.api.id
    stage  = aws_api_gateway_stage.v1.stage_name
  }
  throttle_settings {
    rate_limit  = var.api_rate_limit
    burst_limit = var.api_burst_limit
  }
  quota_settings {
    limit  = var.daily_request_quota
    period = "DAY"
  }
}

resource "aws_api_gateway_usage_plan_key" "client" {
  key_id        = aws_api_gateway_api_key.client.id
  key_type      = "API_KEY"
  usage_plan_id = aws_api_gateway_usage_plan.plan.id
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.gateway.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.api.execution_arn}/*/*"
}

# Attach this policy to the IAM users/roles allowed to call the platform.
resource "aws_iam_policy" "invoke" {
  name        = "${local.name}-invoke"
  description = "Allows calling the Storm Chasers AI Gateway"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "execute-api:Invoke"
      Resource = "${aws_api_gateway_rest_api.api.execution_arn}/${aws_api_gateway_stage.v1.stage_name}/*"
    }]
  })
}

# ---------------------------------------------------------------- optional monthly budget alert
resource "aws_budgets_budget" "monthly" {
  count        = var.budget_alert_email == "" ? 0 : 1
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_filter {
    name   = "TagKeyValue"
    values = ["user:Project$storm-chasers-platform"]
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}
