# Лабораторна 3: конвеєр даних з IoT-сенсорів

Емулятор надсилає вимірювання через REST у чергу, функції обробляють їх і зберігають у базах, окремий запит повертає історію. Усі обчислення в хмарі - AWS Lambda, інфраструктура - Terraform.

```
Емулятор -> API Gateway -> SQS -> Lambda processor -> PostgreSQL + DynamoDB
                             \-> DLQ
Клієнт   -> API Gateway -> Lambda history -> PostgreSQL або DynamoDB
Камера   -> підписаний URL -> S3
```

**Адреса приймача:** `https://3x44jkfhza.execute-api.eu-north-1.amazonaws.com/v1` (потрібен ключ `x-api-key`; після `terraform destroy` не працює)

## Завдання

| Завдання | Код | Опис |
|---|---|---|
| 1. Емулятор | `emulator/` | [emulator/README.md](emulator/README.md) |
| 2. Приймання в чергу | `terraform/api.tf`, `terraform/queue.tf` | [docs/INGEST.md](docs/INGEST.md) |
| 3. Обробка функціями | `functions/processor.py`, `functions/rules.py` | [docs/PROCESSING.md](docs/PROCESSING.md) |
| 4. Збереження та історія | `functions/history.py`, `functions/schema.sql` | [docs/DATA.md](docs/DATA.md) |
| 5. Черга недоставлених | `terraform/queue.tf` | [docs/DLQ.md](docs/DLQ.md) |
| 6. Нереляційна база | `terraform/storage.tf` | [docs/NOSQL.md](docs/NOSQL.md) |
| 7. Знімки в S3 | `functions/upload_url.py` | [docs/BLOB.md](docs/BLOB.md) |

Загальна схема: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Розгортання

Потрібні Terraform, Python з pip, Docker і ключі AWS у змінних середовища.

```bash
pip install -r functions/requirements.txt -t terraform/build/layer/python
echo 'alert_email = "you@example.com"' > terraform/terraform.tfvars
terraform -chdir=terraform init
terraform -chdir=terraform apply      # ~10 хвилин
```

Далі - запуск емулятора за [інструкцією](emulator/README.md). Журнал обробки в реальному часі:

```bash
aws logs tail /aws/lambda/iot-lab3-processor --follow --format short
```

Тести логіки без хмари: `python -m unittest discover -s tests` (потрібні `boto3` і `functions/requirements.txt`).

Після захисту: `terraform -chdir=terraform destroy`. Видалення може тривати до 20-30 хвилин, бо AWS повільно прибирає мережеві інтерфейси функцій.

## Вартість

Орієнтовно за 1 млн повідомлень, за цінами без безкоштовного рівня і з виміряними 13 повідомленнями та 23 мс на виклик:

| Сервіс | Розрахунок | USD |
|---|---|---|
| API Gateway | 1 млн запитів × 3.50 | 3.50 |
| DynamoDB | 1 млн записів | ~0.70 |
| SQS | 1 млн відправлень + читання і видалення пакетами | ~0.50 |
| Lambda | 77 тис. викликів × 23 мс × 0.5 ГБ | ~0.03 |
| **Разом** | | **~4.7** |

Окремо від кількості повідомлень працює RDS: близько 0.5 USD на добу. Найдорожчий змінний компонент - шлюз, а не функції.
