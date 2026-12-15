locals {
  processor_timeout = 10

  # Кожна функція має власну роль лише з тими правами, які їй потрібні
  functions = {
    processor = {
      timeout = local.processor_timeout
      vpc     = true
      statements = [
        { Effect = "Allow", Action = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"], Resource = aws_sqs_queue.measurements.arn },
        { Effect = "Allow", Action = ["dynamodb:BatchWriteItem"], Resource = aws_dynamodb_table.raw.arn },
        { Effect = "Allow", Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.images.arn}/camera/*" },
        # без ListBucket відсутній об'єкт дає 403 замість 404
        { Effect = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.images.arn },
      ]
    }
    history = {
      timeout = 28 # API Gateway чекає на відповідь не довше 29 с
      vpc     = true
      statements = [
        { Effect = "Allow", Action = ["dynamodb:Query"], Resource = aws_dynamodb_table.raw.arn },
        { Effect = "Allow", Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.images.arn}/camera/*" },
      ]
    }
    upload_url = {
      timeout = 10
      vpc     = false # підпис створюється локально, база не потрібна
      statements = [
        { Effect = "Allow", Action = ["s3:PutObject"], Resource = "${aws_s3_bucket.images.arn}/camera/*" },
      ]
    }
    migrate = {
      timeout    = 30
      vpc        = true
      statements = []
    }
  }
}

data "archive_file" "functions" {
  type        = "zip"
  source_dir  = "${path.module}/../functions"
  output_path = "${path.module}/build/functions.zip"
  excludes    = ["__pycache__/**", "requirements.txt"]
}

# Драйвер PostgreSQL (чистий Python) в окремому шарі. Перед apply:
#   pip install -r functions/requirements.txt -t terraform/build/layer/python
data "archive_file" "layer" {
  type        = "zip"
  source_dir  = "${path.module}/build/layer"
  output_path = "${path.module}/build/layer.zip"
  excludes    = ["**/__pycache__/**"]
}

resource "aws_lambda_layer_version" "dependencies" {
  layer_name          = "${var.project}-dependencies"
  filename            = data.archive_file.layer.output_path
  source_code_hash    = data.archive_file.layer.output_base64sha256
  compatible_runtimes = ["python3.13"]
}

resource "aws_iam_role" "function" {
  for_each = local.functions
  name     = "${var.project}-${each.key}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "function" {
  for_each = local.functions
  role     = aws_iam_role.function[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(each.value.statements, [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.function[each.key].arn}:*"
    }])
  })
}

# Дозвіл створювати мережеві інтерфейси у приватній мережі
resource "aws_iam_role_policy_attachment" "vpc" {
  for_each   = { for name, f in local.functions : name => f if f.vpc }
  role       = aws_iam_role.function[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

resource "aws_cloudwatch_log_group" "function" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.project}-${each.key}"
  retention_in_days = 3
}

resource "aws_lambda_function" "function" {
  for_each         = local.functions
  function_name    = "${var.project}-${each.key}"
  role             = aws_iam_role.function[each.key].arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "${each.key}.handler"
  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256
  timeout          = each.value.timeout
  memory_size      = 512
  layers           = [aws_lambda_layer_version.dependencies.arn]

  dynamic "vpc_config" {
    for_each = each.value.vpc ? [1] : []
    content {
      subnet_ids         = aws_subnet.private[*].id
      security_group_ids = [aws_security_group.functions.id]
    }
  }

  environment {
    variables = {
      DB_HOST         = aws_db_instance.db.address
      DB_NAME         = aws_db_instance.db.db_name
      DB_USER         = aws_db_instance.db.username
      DB_PASSWORD     = random_password.db.result
      RAW_TABLE       = aws_dynamodb_table.raw.name
      IMAGES_BUCKET   = aws_s3_bucket.images.bucket
      URL_TTL_SECONDS = "600"
    }
  }

  depends_on = [aws_cloudwatch_log_group.function, aws_iam_role_policy_attachment.vpc]
}

# Схема бази застосовується під час terraform apply і повторно - коли змінюється schema.sql
resource "aws_lambda_invocation" "migrate" {
  function_name = aws_lambda_function.function["migrate"].function_name
  input         = jsonencode({ schema = filemd5("${path.module}/../functions/schema.sql") })
  depends_on    = [aws_vpc_endpoint.gateway, aws_iam_role_policy.function]
}
