"""POST /sensors/{sensor_id}/upload-url: одноразова адреса для завантаження знімка прямо в S3."""
import os
import re
import uuid
from datetime import datetime, timezone

from common import URL_TTL_SECONDS, response, s3


def handler(event, context):
    sensor_id = event["pathParameters"]["sensor_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sensor_id):
        return response(400, {"error": "некоректний sensor_id"})

    # Ключ щоразу новий, а If-None-Match забороняє перезапис: другий PUT за тим самим URL дасть 412
    key = f"camera/{sensor_id}/{datetime.now(timezone.utc):%Y/%m/%d}/{uuid.uuid4()}.jpg"
    url = s3.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": os.environ["IMAGES_BUCKET"],
            "Key": key,
            "ContentType": "image/jpeg",
            "IfNoneMatch": "*",
        },
        ExpiresIn=URL_TTL_SECONDS,
    )
    return response(200, {
        "upload_url": url,
        "object_key": key,
        "headers": {"Content-Type": "image/jpeg", "If-None-Match": "*"},
        "expires_in": URL_TTL_SECONDS,
    })
