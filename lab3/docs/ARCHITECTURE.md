# Архітектура

```mermaid
flowchart LR
    E[Емулятор<br/>Docker] -- "POST /measurements<br/>x-api-key" --> G[API Gateway<br/>ключ, JSON-схема, ліміти]
    G -- SendMessage --> Q[[SQS measurements]]
    Q -- "пакети до 100" --> P[Lambda processor<br/>диспетчер за sensor_type]
    P -- "сирі дані" --> D[(DynamoDB raw)]
    P -- "оброблені" --> A[(RDS PostgreSQL)]
    Q -- "3 невдалі спроби" --> DLQ[[SQS measurements-dlq]]

    E -- "POST /sensors/id/upload-url" --> G
    G --> U[Lambda upload_url]
    E -- "PUT знімка за підписаним URL" --> S[(S3 images)]

    C[Клієнт] -- "GET /sensors/id/history" --> G
    G --> H[Lambda history]
    H --> A
    H -- "source=nosql" --> D
```

| Компонент | Призначення | Код |
|---|---|---|
| Емулятор | Три датчики та камера, кожен зі своєю частотою. Єдиний звичайний процес у системі | `emulator/` |
| API Gateway (REST API) | Публічна адреса, перевірка `x-api-key`, валідація JSON, обмеження швидкості, запис у SQS без функції | `terraform/api.tf` |
| SQS `measurements` | Буфер між прийманням і обробкою | `terraform/queue.tf` |
| SQS `measurements-dlq` | Повідомлення, не оброблені за 3 спроби | `terraform/queue.tf` |
| Lambda `processor` | Обробка за типом датчика, запис в обидві бази | `functions/processor.py`, `functions/rules.py` |
| Lambda `history` | Запит історії з PostgreSQL або DynamoDB | `functions/history.py` |
| Lambda `upload_url` | Видає підписаний URL для знімка | `functions/upload_url.py` |
| Lambda `migrate` | Створює таблицю під час `terraform apply` | `functions/migrate.py`, `functions/schema.sql` |
| RDS PostgreSQL (`db.t4g.micro`) | Оброблені вимірювання | `terraform/storage.tf` |
| DynamoDB | Сирі вимірювання, зберігаються 7 днів (TTL) | `terraform/storage.tf` |
| S3 | Знімки камери, закритий бакет, зберігання 7 днів | `terraform/storage.tf` |

Кожна функція має власну IAM-роль лише з потрібними правами (`terraform/functions.tf`). Пароль бази генерує Terraform і передає функціям через зашифровані змінні середовища; у коді й репозиторії його немає.

## Мережа

База не має публічної адреси і приймає з'єднання лише від групи безпеки функцій. Тому `processor`, `history` і `migrate` працюють у приватній мережі. Виходу в інтернет звідти немає; до DynamoDB і S3 ведуть безкоштовні gateway endpoints, тож платний NAT не потрібен. `upload_url` до бази не звертається і лишається поза цією мережею.

## Обмеження акаунта, що вплинули на рішення

Навчальний акаунт дозволяє лише **10 одночасних виконань Lambda** на всі функції. Звідси два рішення:

- приймач не є функцією: десятки запитів на секунду не займають виконань;
- `processor` обмежений чотирма паралельними виконаннями (`maximum_concurrency = 4`), тому для `history` і `upload_url` завжди лишається запас. Надлишок повідомлень чекає в черзі.

Безкоштовний план також не дозволяє створити Aurora Serverless через Terraform (`FreeTierRestrictionError`), а RDS Proxy коштував би більше за саму базу. Тому використано звичайний RDS, а кількість з'єднань обмежує сама архітектура (`docs/DATA.md`).
