import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from app.observability.context import (
    agent_intent_context,
    conversation_id_context,
    request_id_context,
    user_id_context,
)

_SAFE_RECORD_FIELDS = (
    "event",
    "request_method",
    "route",
    "status_code",
    "duration_ms",
    "operation",
    "agent_route",
    "approval_status",
    "retrieval_count",
    "input_tokens",
    "output_tokens",
    "token_usage_available",
    "tool_name",
    "approval_id",
    "approval_action",
    "outcome",
    "exception_type",
)


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        context_fields = {
            "request_id": request_id_context.get(),
            "user_id": user_id_context.get(),
            "conversation_id": conversation_id_context.get(),
            "agent_intent": agent_intent_context.get(),
        }
        payload.update(
            {key: value for key, value in context_fields.items() if value is not None}
        )
        for field in _SAFE_RECORD_FIELDS:
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        if record.exc_info:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


class JsonStreamHandler(logging.StreamHandler):
    pass


def configure_logging(level: str) -> None:
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in root_logger.handlers:
        if isinstance(handler, JsonStreamHandler):
            return

    handler = JsonStreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    root_logger.addHandler(handler)
