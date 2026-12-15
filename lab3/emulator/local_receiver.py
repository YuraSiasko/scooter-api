"""Локальний приймач для перевірки емулятора без хмари: python local_receiver.py"""
import json
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FIELDS = {"sensor_id", "sensor_type", "value", "unit", "location", "measured_at"}
received = Counter()


class Receiver(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def do_POST(self):
        data = self.body()
        if self.headers.get("x-api-key") != "local-key":
            return self.reply(403, {"message": "Forbidden"})
        if self.path.endswith("/upload-url"):
            key = f"camera/{self.path.split('/')[2]}/{uuid.uuid4()}.jpg"
            url = f"http://{self.headers['Host']}/{key}"
            return self.reply(200, {"upload_url": url, "object_key": key, "headers": {"Content-Type": "image/jpeg"}})
        message = json.loads(data)
        missing = FIELDS - message.keys()
        if missing:
            return self.reply(400, {"message": f"missing {sorted(missing)}"})
        received[message["sensor_id"]] += 1
        if received.total() % 100 == 0:
            print(dict(received), message, flush=True)
        self.reply(202, {"message_id": str(uuid.uuid4())})

    def do_PUT(self):
        print(f"знімок {self.path}: {len(self.body())} байтів", flush=True)
        self.reply(200, {})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print("слухаю http://localhost:8080, ключ local-key", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8080), Receiver).serve_forever()
