"""Перевірка логіки обробки без AWS: python -m unittest discover -s tests"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.update(RAW_TABLE="t", IMAGES_BUCKET="b")
sys.path.insert(0, str(Path(__file__).parents[1] / "functions"))
import processor  # noqa: E402
import rules  # noqa: E402


def record(message_id="m1", **changes):
    body = {"sensor_id": "s1", "sensor_type": "temperature", "value": 20, "unit": "C",
            "location": {"lat": 49.8, "lon": 24.0}, "measured_at": "2026-01-01T00:00:00Z", **changes}
    return {"messageId": message_id, "receiptHandle": "r", "body": json.dumps(body),
            "attributes": {"ApproximateReceiveCount": "1"}}


class ProcessorTest(unittest.TestCase):
    def run_batch(self, *records):
        saved = []
        with mock.patch.object(processor, "save_raw"), \
                mock.patch.object(processor, "last_value", return_value=100.0), \
                mock.patch.object(processor, "save_processed", side_effect=lambda r: saved.extend(r) or len(r)):
            result = processor.handler({"Records": list(records)}, None)
        return saved, [f["itemIdentifier"] for f in result["batchItemFailures"]]

    def test_temperature_is_converted_and_flagged(self):
        saved, failed = self.run_batch(record(value=40))
        self.assertEqual((saved[0]["converted_value"], saved[0]["converted_unit"]), (104.0, "F"))
        self.assertEqual(saved[0]["anomaly"], "temperature_out_of_comfort_range")
        self.assertEqual(failed, [])

    def test_bad_message_does_not_stop_the_batch(self):
        saved, failed = self.run_batch(record("bad", value=5000), record("junk", measured_at="?"), record("good"))
        self.assertEqual([r["message_id"] for r in saved], ["good"])
        self.assertCountEqual(failed, ["bad", "junk"])

    def test_light_delta_uses_time_order_not_arrival_order(self):
        light = {"sensor_type": "light", "unit": "lx"}
        saved, _ = self.run_batch(record("b", value=900, measured_at="2026-01-01T00:00:02Z", **light),
                                  record("a", value=110, measured_at="2026-01-01T00:00:01Z", **light))
        self.assertEqual([r["delta"] for r in saved], [10.0, 790.0])
        self.assertEqual([r["anomaly"] for r in saved], [None, "light_jump"])

    def test_camera_rejects_foreign_object(self):
        with self.assertRaises(rules.InvalidMeasurement):
            rules.camera({"sensor_id": "cam-1", "object_key": "camera/cam-2/x.jpg"}, None)


if __name__ == "__main__":
    unittest.main()
