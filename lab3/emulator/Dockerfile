FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY emulator.py sensors.json ./
USER nobody
CMD ["python", "-u", "emulator.py"]
