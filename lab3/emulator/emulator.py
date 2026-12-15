"""Емулятор датчиків: кожен працює зі своєю частотою і шле вимірювання окремими POST-запитами.

Змінні середовища: API_URL, API_KEY, DURATION_SECONDS (300), CONFIG_FILE (sensors.json).
"""
import asyncio
import io
import json
import logging
import math
import os
import random
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from PIL import Image, ImageDraw

API_URL = os.environ.get("API_URL", "http://localhost:8080").rstrip("/")
API_KEY = os.environ.get("API_KEY", "local-key")
DURATION = float(os.environ.get("DURATION_SECONDS", "300"))
CONFIG = Path(os.environ.get("CONFIG_FILE", Path(__file__).with_name("sensors.json")))

# Допустимі інтервали, мс: умова лабораторної
INTERVAL_LIMITS = {"camera": (10_000, 30_000)}
DEFAULT_LIMITS = (20, 100)
ATTEMPTS = 3
MAX_IN_FLIGHT = 100

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("emulator")
sent, errors = Counter(), Counter()


def temperature(t):
    value = 22 + 4 * math.sin(t / 60) + random.gauss(0, 0.2)
    return value + (20 if random.random() < 0.005 else 0), "C"  # зрідка - стрибок, щоб була аномалія


def humidity(t):
    value = 50 + 15 * math.sin(t / 90) + random.gauss(0, 0.5)
    return min(100, value + (40 if random.random() < 0.005 else 0)), "%"


def light(t):
    value = 500 + 200 * math.sin(t / 45) + random.gauss(0, 5)
    return value + (600 if random.random() < 0.003 else 0), "lx"


GENERATORS = {"temperature": temperature, "humidity": humidity, "light": light}


def load_sensors():
    sensors = json.loads(CONFIG.read_text("utf-8"))
    for s in sensors:
        if s["sensor_type"] not in (*GENERATORS, "camera"):
            raise SystemExit(f"{s['sensor_id']}: невідомий тип {s['sensor_type']}")
        low, high = INTERVAL_LIMITS.get(s["sensor_type"], DEFAULT_LIMITS)
        if not low <= s["interval_ms"] <= high:
            raise SystemExit(f"{s['sensor_id']}: interval_ms має бути від {low} до {high}")
    return sensors


def build_message(sensor, value, unit, **extra):
    return {
        "sensor_id": sensor["sensor_id"],
        "sensor_type": sensor["sensor_type"],
        "value": round(value, 2),
        "unit": unit,
        "location": sensor["location"],
        "measured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        **extra,
    }


async def request(session, method, url, expected, **kwargs):
    """Повторює запит при збоях мережі, 429 і 5xx. Тіло те саме, тож дубль відкине обробник."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            async with session.request(method, url, **kwargs) as r:
                if r.status == expected:
                    return await r.read()
                problem = f"HTTP {r.status}: {(await r.text())[:200]}"
                retry = r.status == 429 or r.status >= 500
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            problem, retry = repr(e), True
        if not retry or attempt == ATTEMPTS:
            raise RuntimeError(problem)
        await asyncio.sleep(0.2 * 2 ** attempt * random.random())


async def send(session, message):
    await request(session, "POST", f"{API_URL}/measurements", 202,
                  json=message, headers={"x-api-key": API_KEY})


def take_snapshot(sensor_id):
    """Імітація кадру: градієнт із часом зйомки."""
    tint = tuple(random.randint(60, 200) for _ in range(3))
    image = Image.linear_gradient("L").resize((1280, 720)).convert("RGB")
    image = Image.blend(image, Image.new("RGB", image.size, tint), 0.5)
    ImageDraw.Draw(image).text((40, 40), f"{sensor_id}  {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC",
                               fill="white", font_size=48)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


async def send_snapshot(session, sensor):
    image = take_snapshot(sensor["sensor_id"])
    ticket = json.loads(await request(
        session, "POST", f"{API_URL}/sensors/{sensor['sensor_id']}/upload-url", 200, headers={"x-api-key": API_KEY}))
    # Ключ доступу до API у сховище не передається: дозвіл уже всередині підписаного URL
    await request(session, "PUT", ticket["upload_url"], 200, data=image, headers=ticket["headers"])
    await send(session, build_message(sensor, len(image), "bytes", object_key=ticket["object_key"]))


async def run_sensor(session, sensor, started, in_flight):
    sensor_id, interval = sensor["sensor_id"], sensor["interval_ms"] / 1000
    tasks = set()

    async def deliver(job):
        try:
            await job
            sent[sensor_id] += 1
        except Exception as e:
            errors[sensor_id] += 1
            log.warning("%s: не надіслано: %s", sensor_id, e)
        finally:
            in_flight.release()

    next_tick = time.monotonic()
    while time.monotonic() - started < DURATION:
        # Відповідь триває довше за інтервал, тому запити летять паралельно, але не більше MAX_IN_FLIGHT
        await in_flight.acquire()
        if sensor["sensor_type"] == "camera":
            job = send_snapshot(session, sensor)
        else:
            value, unit = GENERATORS[sensor["sensor_type"]](time.monotonic() - started)
            job = send(session, build_message(sensor, value, unit))
        task = asyncio.create_task(deliver(job))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

        # Відставання надолужується, але ніколи не частіше ніж раз на 20 мс
        next_tick = max(next_tick + interval, time.monotonic() + 0.02)
        await asyncio.sleep(next_tick - time.monotonic())
    await asyncio.gather(*tasks)


async def report():
    while True:
        await asyncio.sleep(5)
        log_totals("проміжно")


def log_totals(label):
    log.info("%s: надіслано %d, помилок %d | %s", label, sent.total(), errors.total(),
             ", ".join(f"{k}={v}" for k, v in sorted(sent.items())))


async def main():
    sensors = load_sensors()
    log.info("старт: %s, %.0f с, датчики: %s", API_URL, DURATION,
             ", ".join(f"{s['sensor_id']}/{s['interval_ms']}мс" for s in sensors))
    in_flight = asyncio.Semaphore(MAX_IN_FLIGHT)
    started = time.monotonic()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=35)) as session:
        reporter = asyncio.create_task(report())
        await asyncio.gather(*(run_sensor(session, s, started, in_flight) for s in sensors))
        reporter.cancel()
    log_totals("підсумок")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log_totals("зупинено")
