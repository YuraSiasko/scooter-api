"""Спільний код функцій: з'єднання з PostgreSQL, час, HTTP-відповіді, підписані URL."""
import json
import os
from datetime import datetime, timezone

import boto3
import pg8000.native
from botocore.config import Config

REGION = os.environ.get("AWS_REGION", "eu-north-1")
URL_TTL_SECONDS = int(os.environ.get("URL_TTL_SECONDS", "600"))

s3 = boto3.client(
    "s3",
    region_name=REGION,
    endpoint_url=f"https://s3.{REGION}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)

_connection = None


def connection():
    """Одне з'єднання на екземпляр функції: створюється під час першого запиту і живе між викликами."""
    global _connection
    if _connection is None:
        _connection = pg8000.native.Connection(
            user=os.environ["DB_USER"],
            password=os.environ["DB_PASSWORD"],
            host=os.environ["DB_HOST"],
            database=os.environ["DB_NAME"],
            ssl_context=True,  # шифрування обов'язкове для RDS
            timeout=8,
        )
    return _connection


def execute(sql, **params):
    """Повертає (рядки, кількість змінених рядків)."""
    global _connection
    for attempt in (1, 2):
        try:
            db = connection()
            rows = db.run(sql, **params)
            return rows, db.row_count
        except (pg8000.native.InterfaceError, OSError):
            # Поки екземпляр функції був заморожений, база могла закрити з'єднання. Усі запити
            # ідемпотентні, тому один повтор безпечний
            _connection = None
            if attempt == 2:
                raise


def parse_time(text):
    """ISO 8601 -> datetime в UTC. Час без зони відхиляється."""
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("час має містити часову зону, наприклад Z")
    return parsed.astimezone(timezone.utc)


def format_time(moment):
    """Завжди 6 знаків після коми: тоді рядки сортуються так само, як час (ключ DynamoDB)."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def signed_get_url(key):
    return s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": os.environ["IMAGES_BUCKET"], "Key": key},
        ExpiresIn=URL_TTL_SECONDS,
    )


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(body, ensure_ascii=False),
    }
