# Емулятор датчиків

Три датчики (температура, вологість, освітленість) і камера. Кожне вимірювання - окремий `POST`.

## Налаштування

`sensors.json` - перелік датчиків: ідентифікатор, тип, координати та `interval_ms`. Допустимо 20-100 мс, для камери 10000-30000 мс; інше значення емулятор не прийме.

| Змінна | Призначення | За замовчуванням |
|---|---|---|
| `API_URL` | адреса приймача | `http://localhost:8080` |
| `API_KEY` | ключ для `x-api-key` | `local-key` |
| `DURATION_SECONDS` | тривалість роботи | `300` |
| `CONFIG_FILE` | шлях до переліку датчиків | `sensors.json` |

## Запуск із хмарою (PowerShell, з каталогу `lab3`)

```powershell
$env:API_URL = terraform -chdir=terraform output -raw api_url
$env:API_KEY = terraform -chdir=terraform output -raw api_key
docker build -t iot-emulator emulator
docker run --rm -e API_URL -e API_KEY -e DURATION_SECONDS=300 iot-emulator
```

Зупинити раніше: `Ctrl+C`.

## Перевірка без хмари

```powershell
pip install -r emulator/requirements.txt
python emulator/local_receiver.py   # термінал 1
python emulator/emulator.py         # термінал 2
```

## Журнал

Кожні 5 секунд і наприкінці виводиться кількість надісланих повідомлень та помилок. Запит повторюється до трьох разів при збоях мережі, `429` і `5xx`; помилкою вважається лише остаточна невдача.

Відповідь приходить довше, ніж триває інтервал датчика, тому запити надсилаються паралельно, до 100 одночасно.
