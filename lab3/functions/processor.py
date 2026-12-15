"""Диспетчер: тригер від черги SQS, розгалуження за sensor_type, запис у DynamoDB та PostgreSQL."""
import json
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3

from common import REGION, execute, format_time, parse_time
from rules import RULES, InvalidMeasurement

raw_table = boto3.resource("dynamodb", region_name=REGION).Table(os.environ["RAW_TABLE"])

RAW_TTL_DAYS = 7

# Увесь пакет - один INSERT. Первинний ключ (sensor_id, measured_at) відкидає повторні доставки.
INSERT_SQL = """
INSERT INTO measurements (sensor_id, measured_at, sensor_type, value, unit, lat, lon,
                          converted_value, converted_unit, delta, anomaly, object_key, message_id)
SELECT sensor_id, measured_at, sensor_type, value, unit, lat, lon,
       converted_value, converted_unit, delta, anomaly, object_key, message_id
FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
    sensor_id text, measured_at timestamptz, sensor_type text, value double precision, unit text,
    lat double precision, lon double precision, converted_value double precision,
    converted_unit text, delta double precision, anomaly text, object_key text, message_id text)
ON CONFLICT (sensor_id, measured_at) DO NOTHING
"""

PREVIOUS_SQL = """
SELECT value FROM measurements
WHERE sensor_id = :sensor_id AND measured_at < CAST(:before AS timestamptz)
ORDER BY measured_at DESC LIMIT 1
"""


def handler(event, context):
    failed, messages = [], []
    for record in event["Records"]:
        try:
            messages.append(parse(record))
        except (ValueError, KeyError, TypeError) as e:
            failed.append(reject(record, f"нечитабельне повідомлення: {e!r}"))

    # Датчик надсилає паралельно, а черга не гарантує порядку - відновлюємо його в межах пакета
    messages.sort(key=lambda m: (m["sensor_id"], m["measured_at"]))
    save_raw(messages)

    rows, previous = [], {}
    for message in messages:
        try:
            rows.append(process(message, previous))
        except InvalidMeasurement as e:
            failed.append(reject(message["record"], str(e)))

    inserted = save_processed(rows)
    print(json.dumps({
        "event": "batch_done",
        "received": len(event["Records"]),
        "inserted": inserted,
        "duplicates": len(rows) - inserted,
        "failed": len(failed),
        "anomalies": sum(1 for r in rows if r["anomaly"]),
        "by_type": Counter(r["sensor_type"] for r in rows),
    }))
    # Лише ці повідомлення повернуться в чергу; решта пакета вважається обробленою
    return {"batchItemFailures": [{"itemIdentifier": message_id} for message_id in failed]}


def parse(record):
    message = json.loads(record["body"])
    moment = parse_time(message["measured_at"])
    if moment > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise ValueError("measured_at у майбутньому")
    return {
        **message,
        "value": float(message["value"]),
        "measured_at": format_time(moment),
        "location": {"lat": float(message["location"]["lat"]), "lon": float(message["location"]["lon"])},
        "record": record,
    }


def process(message, previous):
    rule = RULES.get(message["sensor_type"])
    if rule is None:
        raise InvalidMeasurement(f"невідомий тип датчика {message['sensor_type']}")

    sensor_id = message["sensor_id"]
    if message["sensor_type"] == "light" and sensor_id not in previous:
        previous[sensor_id] = last_value(sensor_id, message["measured_at"])
    result = rule(message, previous.get(sensor_id))
    previous[sensor_id] = message["value"]

    return {
        "sensor_id": sensor_id,
        "measured_at": message["measured_at"],
        "sensor_type": message["sensor_type"],
        "value": message["value"],
        "unit": message["unit"],
        "lat": message["location"]["lat"],
        "lon": message["location"]["lon"],
        "converted_value": result.get("converted_value"),
        "converted_unit": result.get("converted_unit"),
        "delta": result.get("delta"),
        "anomaly": result.get("anomaly"),
        "object_key": message.get("object_key"),
        "message_id": message["record"]["messageId"],
    }


def last_value(sensor_id, before):
    rows, _ = execute(PREVIOUS_SQL, sensor_id=sensor_id, before=before)
    return rows[0][0] if rows else None


def save_raw(messages):
    """Первинне вимірювання. Повторний запис із тим самим ключем перезаписує той самий елемент."""
    expires = int((datetime.now(timezone.utc) + timedelta(days=RAW_TTL_DAYS)).timestamp())
    with raw_table.batch_writer(overwrite_by_pkeys=["sensor_id", "measured_at"]) as batch:
        for message in messages:
            item = json.loads(message["record"]["body"], parse_float=Decimal)
            batch.put_item(Item={**item, "measured_at": message["measured_at"], "expires_at": expires})


def save_processed(rows):
    if not rows:
        return 0
    _, inserted = execute(INSERT_SQL, rows=json.dumps(rows))
    return inserted


def reject(record, reason):
    """Повідомлення повернеться в чергу, а після третьої невдалої спроби потрапить у DLQ."""
    print(json.dumps({
        "event": "message_failed",
        "message_id": record["messageId"],
        "attempt": int(record["attributes"]["ApproximateReceiveCount"]),
        "reason": reason,
    }, ensure_ascii=False))
    return record["messageId"]
