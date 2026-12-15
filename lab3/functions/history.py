"""GET /sensors/{sensor_id}/history?from=&to=&limit=&source=sql|nosql"""
import json
import os
from datetime import datetime, timedelta, timezone

import boto3
from boto3.dynamodb.conditions import Key

from common import REGION, execute, format_time, parse_time, response, signed_get_url

raw_table = boto3.resource("dynamodb", region_name=REGION).Table(os.environ["RAW_TABLE"])

DEFAULT_LIMIT, MAX_LIMIT = 100, 1000

COLUMNS = ("sensor_id", "sensor_type", "measured_at", "value", "unit", "lat", "lon",
           "converted_value", "converted_unit", "delta", "anomaly", "object_key")

HISTORY_SQL = """
SELECT sensor_id, sensor_type,
       to_char(measured_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS measured_at,
       value, unit, lat, lon, converted_value, converted_unit, delta, anomaly, object_key
FROM measurements
WHERE sensor_id = :sensor_id
  AND measured_at BETWEEN CAST(:since AS timestamptz) AND CAST(:until AS timestamptz)
ORDER BY measurements.measured_at DESC
LIMIT :limit
"""


def handler(event, context):
    sensor_id = event["pathParameters"]["sensor_id"]
    query = event.get("queryStringParameters") or {}
    try:
        until = parse_time(query["to"]) if "to" in query else datetime.now(timezone.utc)
        since = parse_time(query["from"]) if "from" in query else until - timedelta(days=1)
        limit = int(query.get("limit", DEFAULT_LIMIT))
    except ValueError as e:
        return response(400, {"error": f"некоректний параметр: {e}"})
    if since > until:
        return response(400, {"error": "from має бути не пізніше за to"})
    if not 1 <= limit <= MAX_LIMIT:
        return response(400, {"error": f"limit має бути від 1 до {MAX_LIMIT}"})

    readers = {"sql": from_postgres, "nosql": from_dynamodb}
    source = query.get("source", "sql")
    if source not in readers:
        return response(400, {"error": "source має бути sql або nosql"})

    rows = readers[source](sensor_id, format_time(since), format_time(until), limit)
    for row in rows:
        if row.get("object_key"):
            row["image_url"] = signed_get_url(row["object_key"])
    return response(200, rows)


def from_postgres(sensor_id, since, until, limit):
    records, _ = execute(HISTORY_SQL, sensor_id=sensor_id, since=since, until=until, limit=limit)
    rows = [dict(zip(COLUMNS, record)) for record in records]
    for row in rows:
        row["location"] = {"lat": row.pop("lat"), "lon": row.pop("lon")}
    return rows


def from_dynamodb(sensor_id, since, until, limit):
    items, start = [], {}
    while len(items) < limit:
        page = raw_table.query(
            KeyConditionExpression=Key("sensor_id").eq(sensor_id) & Key("measured_at").between(since, until),
            ScanIndexForward=False,
            Limit=limit - len(items),
            **start,
        )
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        start = {"ExclusiveStartKey": page["LastEvaluatedKey"]}
    for item in items:
        item.pop("expires_at", None)
    # DynamoDB повертає числа як Decimal, json їх не вміє
    return json.loads(json.dumps(items, default=float))
