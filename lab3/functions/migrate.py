"""Створює схему бази. Викликається з Terraform (aws_lambda_invocation); повторний запуск безпечний."""
from pathlib import Path

from common import execute


def handler(event, context):
    execute(Path(__file__).with_name("schema.sql").read_text("utf-8"))
    return {"applied": True}
