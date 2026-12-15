# REST API, а не HTTP API: лише він має вбудовані ключі x-api-key і валідацію тіла за JSON-схемою,
# тому приймач обходиться без функції: шлюз -> SQS напряму.
resource "aws_api_gateway_rest_api" "api" {
  name = var.project
}

# --- POST /measurements -> SQS ---

resource "aws_api_gateway_resource" "measurements" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "measurements"
}

resource "aws_api_gateway_model" "measurement" {
  rest_api_id  = aws_api_gateway_rest_api.api.id
  name         = "Measurement"
  content_type = "application/json"
  schema       = file("${path.module}/measurement.schema.json")
}

resource "aws_api_gateway_request_validator" "body" {
  rest_api_id           = aws_api_gateway_rest_api.api.id
  name                  = "body"
  validate_request_body = true
}

resource "aws_api_gateway_method" "ingest" {
  rest_api_id          = aws_api_gateway_rest_api.api.id
  resource_id          = aws_api_gateway_resource.measurements.id
  http_method          = "POST"
  authorization        = "NONE"
  api_key_required     = true
  request_validator_id = aws_api_gateway_request_validator.body.id
  request_models       = { "application/json" = aws_api_gateway_model.measurement.name }
}

resource "aws_iam_role" "gateway" {
  name = "${var.project}-gateway"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "apigateway.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "gateway" {
  role = aws_iam_role.gateway.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sqs:SendMessage", Resource = aws_sqs_queue.measurements.arn }]
  })
}

resource "aws_api_gateway_integration" "ingest" {
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id             = aws_api_gateway_resource.measurements.id
  http_method             = aws_api_gateway_method.ingest.http_method
  type                    = "AWS"
  integration_http_method = "POST"
  uri                     = "arn:aws:apigateway:${var.region}:sqs:path/${data.aws_caller_identity.current.account_id}/${aws_sqs_queue.measurements.name}"
  credentials             = aws_iam_role.gateway.arn
  passthrough_behavior    = "NEVER" # інший Content-Type обійшов би валідацію
  request_parameters = {
    "integration.request.header.Content-Type" = "'application/x-www-form-urlencoded'"
  }
  request_templates = {
    "application/json" = "Action=SendMessage&MessageBody=$util.urlEncode($input.body)"
  }
}

locals {
  ingest_responses = {
    "202" = {
      pattern  = null # відповідь за замовчуванням
      template = "{\"message_id\": \"$input.path('$.SendMessageResponse.SendMessageResult.MessageId')\"}"
    }
    "502" = {
      pattern  = "[45]\\d{2}"
      template = "{\"error\": \"queue is unavailable\"}"
    }
  }
}

resource "aws_api_gateway_method_response" "ingest" {
  for_each    = local.ingest_responses
  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = aws_api_gateway_resource.measurements.id
  http_method = aws_api_gateway_method.ingest.http_method
  status_code = each.key
}

resource "aws_api_gateway_integration_response" "ingest" {
  for_each           = local.ingest_responses
  rest_api_id        = aws_api_gateway_rest_api.api.id
  resource_id        = aws_api_gateway_resource.measurements.id
  http_method        = aws_api_gateway_method.ingest.http_method
  status_code        = aws_api_gateway_method_response.ingest[each.key].status_code
  selection_pattern  = each.value.pattern
  response_templates = { "application/json" = each.value.template }
  depends_on         = [aws_api_gateway_integration.ingest]
}

# 400 пояснює, яке саме поле не пройшло перевірку
resource "aws_api_gateway_gateway_response" "bad_body" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  response_type = "BAD_REQUEST_BODY"
  status_code   = "400"
  response_templates = {
    "application/json" = "{\"error\": $context.error.messageString, \"details\": \"$util.escapeJavaScript($context.error.validationErrorString)\"}"
  }
}

# --- /sensors/{sensor_id}/history та /upload-url -> Lambda ---

resource "aws_api_gateway_resource" "sensors" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "sensors"
}

resource "aws_api_gateway_resource" "sensor" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.sensors.id
  path_part   = "{sensor_id}"
}

locals {
  lambda_routes = {
    history    = { path = "history", method = "GET" }
    upload_url = { path = "upload-url", method = "POST" }
  }
}

resource "aws_api_gateway_resource" "lambda" {
  for_each    = local.lambda_routes
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.sensor.id
  path_part   = each.value.path
}

resource "aws_api_gateway_method" "lambda" {
  for_each         = local.lambda_routes
  rest_api_id      = aws_api_gateway_rest_api.api.id
  resource_id      = aws_api_gateway_resource.lambda[each.key].id
  http_method      = each.value.method
  authorization    = "NONE"
  api_key_required = true
}

resource "aws_api_gateway_integration" "lambda" {
  for_each                = local.lambda_routes
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id             = aws_api_gateway_resource.lambda[each.key].id
  http_method             = aws_api_gateway_method.lambda[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = aws_lambda_function.function[each.key].invoke_arn
}

resource "aws_lambda_permission" "api" {
  for_each      = local.lambda_routes
  function_name = aws_lambda_function.function[each.key].function_name
  action        = "lambda:InvokeFunction"
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.api.execution_arn}/*/${each.value.method}/*"
}

# --- Розгортання, ключ і обмеження швидкості ---

resource "aws_api_gateway_deployment" "api" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  triggers = {
    config = sha1(join("", [filesha1("${path.module}/api.tf"), filesha1("${path.module}/measurement.schema.json")]))
  }
  lifecycle {
    create_before_destroy = true
  }
  depends_on = [
    aws_api_gateway_integration.ingest,
    aws_api_gateway_integration_response.ingest,
    aws_api_gateway_integration.lambda,
    aws_api_gateway_gateway_response.bad_body,
  ]
}

resource "aws_api_gateway_stage" "v1" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  deployment_id = aws_api_gateway_deployment.api.id
  stage_name    = "v1"
}

resource "aws_api_gateway_api_key" "emulator" {
  name = "${var.project}-emulator"
}

resource "aws_api_gateway_usage_plan" "emulator" {
  name = "${var.project}-emulator"
  api_stages {
    api_id = aws_api_gateway_rest_api.api.id
    stage  = aws_api_gateway_stage.v1.stage_name
  }
  throttle_settings {
    rate_limit  = 200
    burst_limit = 400
  }
  # Запобіжник бюджету, якщо емулятор забудуть зупинити
  quota_settings {
    limit  = 200000
    period = "DAY"
  }
}

resource "aws_api_gateway_usage_plan_key" "emulator" {
  key_id        = aws_api_gateway_api_key.emulator.id
  key_type      = "API_KEY"
  usage_plan_id = aws_api_gateway_usage_plan.emulator.id
}
