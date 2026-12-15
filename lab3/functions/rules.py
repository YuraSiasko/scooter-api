"""Правила обробки за типом датчика. До AWS звертається лише перевірка знімка."""
import os

from common import s3

MAX_IMAGE_BYTES = 1024 * 1024
LIGHT_JUMP_LX = 300


class InvalidMeasurement(Exception):
    """Вимірювання фізично неможливе або суперечливе: повтор не допоможе, місце в DLQ."""


def _require(message, unit, low, high):
    if message["unit"] != unit:
        raise InvalidMeasurement(f"очікується одиниця {unit}, отримано {message['unit']}")
    if not low <= message["value"] <= high:
        raise InvalidMeasurement(f"значення {message['value']} поза межами датчика [{low}; {high}]")


def temperature(message, previous):
    """Межі датчика, перерахунок у градуси Фаренгейта, аномалія поза 10..35 °C."""
    _require(message, "C", -60, 85)
    value = message["value"]
    anomaly = None if 10 <= value <= 35 else "temperature_out_of_comfort_range"
    return {"converted_value": round(value * 9 / 5 + 32, 2), "converted_unit": "F", "anomaly": anomaly}


def humidity(message, previous):
    """Відносна вологість буває лише 0..100 %; аномалія поза 20..80 %."""
    _require(message, "%", 0, 100)
    return {"anomaly": None if 20 <= message["value"] <= 80 else "humidity_out_of_comfort_range"}


def light(message, previous):
    """Відхилення від попереднього вимірювання; різкий стрибок позначається аномалією."""
    _require(message, "lx", 0, 150000)
    if previous is None:
        return {}
    delta = round(message["value"] - previous, 2)
    return {"delta": delta, "anomaly": "light_jump" if abs(delta) > LIGHT_JUMP_LX else None}


def camera(message, previous):
    """Знімок справді завантажено у сховище, він належить цьому датчику і не більший за 1 МБ."""
    key = message.get("object_key") or ""
    if not key.startswith(f"camera/{message['sensor_id']}/"):
        raise InvalidMeasurement("object_key відсутній або належить іншому датчику")
    try:
        size = s3.head_object(Bucket=os.environ["IMAGES_BUCKET"], Key=key)["ContentLength"]
    except s3.exceptions.ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey"):
            raise InvalidMeasurement(f"об'єкт {key} не завантажено") from e
        raise
    if size > MAX_IMAGE_BYTES:
        raise InvalidMeasurement(f"знімок {size} байтів більший за 1 МБ")
    return {"converted_value": round(size / 1024, 1), "converted_unit": "KB"}


RULES = {"temperature": temperature, "humidity": humidity, "light": light, "camera": camera}
