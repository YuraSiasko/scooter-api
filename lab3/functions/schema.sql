-- Одна таблиця для всіх типів датчиків (обґрунтування в docs/DATA.md).
-- Первинний ключ водночас забезпечує ідемпотентність і є індексом для запиту історії.
CREATE TABLE IF NOT EXISTS measurements (
    sensor_id       text             NOT NULL,
    measured_at     timestamptz      NOT NULL,
    sensor_type     text             NOT NULL CHECK (sensor_type IN ('temperature', 'humidity', 'light', 'camera')),
    value           double precision NOT NULL,
    unit            text             NOT NULL,
    lat             double precision NOT NULL,
    lon             double precision NOT NULL,
    converted_value double precision,
    converted_unit  text,
    delta           double precision,
    anomaly         text,
    object_key      text,
    message_id      text             NOT NULL,
    processed_at    timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (sensor_id, measured_at)
)
