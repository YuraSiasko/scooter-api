resource "aws_sqs_queue" "dead_letter" {
  name                      = "${var.project}-measurements-dlq"
  message_retention_seconds = 14 * 24 * 3600 # максимум: час на ручний розбір
}

resource "aws_sqs_queue" "measurements" {
  name = "${var.project}-measurements"
  # 6 x timeout функції - рекомендація AWS, щоб повідомлення не стало видимим посеред обробки
  visibility_timeout_seconds = 6 * local.processor_timeout

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dead_letter.arn
    maxReceiveCount     = 3
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "dead_letter" {
  queue_url = aws_sqs_queue.dead_letter.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.measurements.arn]
  })
}

resource "aws_lambda_event_source_mapping" "processor" {
  event_source_arn                   = aws_sqs_queue.measurements.arn
  function_name                      = aws_lambda_function.function["processor"].arn
  batch_size                         = 100
  maximum_batching_window_in_seconds = 1
  function_response_types            = ["ReportBatchItemFailures"]

  # Акаунт має лише 10 одночасних виконань: лишаємо запас для history та upload_url
  scaling_config {
    maximum_concurrency = 4
  }

  depends_on = [aws_iam_role_policy.function, aws_lambda_invocation.migrate]
}
