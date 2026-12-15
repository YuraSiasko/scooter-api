# Черга недоставлених повідомлень

## Налаштування

`terraform/queue.tf`:

- основна черга: `maxReceiveCount = 3`, час видимості 60 с;
- `iot-lab3-measurements-dlq`: зберігає повідомлення 14 днів (максимум SQS);
- тригер функції: `ReportBatchItemFailures`. Без нього одне погане повідомлення повертало б у чергу весь пакет, і справні теж потрапили б у DLQ.

## Демонстрація

Температура 5000 °C проходить перевірку шлюзу, бо це коректне число, але обробник її відхиляє:

```bash
curl -X POST "$API_URL/measurements" -H "x-api-key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"sensor_id":"test-02","sensor_type":"temperature","value":5000,"unit":"C",
       "location":{"lat":49.8,"lon":24.0},"measured_at":"2026-12-15T12:36:21Z"}'
# 202 {"message_id": "c898bba4-cfb3-4428-8c3d-5bb73683deeb"}
```

Журнал функції, три спроби приблизно через хвилину:

```
12:36:38 {"event": "message_failed", "message_id": "c898bba4-...", "attempt": 1, "reason": "значення 5000.0 поза межами датчика [-60; 85]"}
12:37:25 {"event": "message_failed", "message_id": "c898bba4-...", "attempt": 2, ...}
12:38:25 {"event": "message_failed", "message_id": "c898bba4-...", "attempt": 3, ...}
```

Решта того самого пакета в цей час оброблялася (10 з 11 записано):

```
12:37:25 {"event": "batch_done", "received": 11, "inserted": 10, "duplicates": 0, "failed": 1, ...}
```

Через три хвилини повідомлення лежить у DLQ:

```bash
aws sqs receive-message --queue-url "$(terraform -chdir=terraform output -raw dlq_url)" --wait-time-seconds 5
```

## Хто і як розбирає чергу

Відповідає команда, яка підтримує обробник. У робочій системі на кількість повідомлень у DLQ ставлять сповіщення CloudWatch (поріг - більше нуля), бо сама черга нікого не повідомить.

1. За `message_id` знайти в журналі причину.
2. **Помилка в даних** (як вище): з'ясувати, що з датчиком, повідомлення видалити. Первинне значення лишається в DynamoDB.
3. **Помилка в коді або недоступна база:** виправити й повернути повідомлення в основну чергу:

```bash
aws sqs start-message-move-task --source-arn <ARN черги DLQ>
```

Повторна обробка безпечна, бо запис ідемпотентний.
