import json
import logging

from app.observability.context import (
    agent_intent_context,
    conversation_id_context,
    request_id_context,
    user_id_context,
)
from app.observability.logging_config import JsonLogFormatter


def test_json_formatter_emits_correlation_context_without_secrets() -> None:
    tokens = [
        request_id_context.set("request-123"),
        user_id_context.set("user-456"),
        conversation_id_context.set("conversation-789"),
        agent_intent_context.set("policy_question"),
    ]
    try:
        record = logging.LogRecord(
            "app.test",
            logging.INFO,
            __file__,
            1,
            "retrieval_completed",
            (),
            None,
        )
        record.event = "retrieval_completed"
        record.duration_ms = 8
        formatted = JsonLogFormatter().format(record)
    finally:
        for context_var, token in reversed(
            list(
                zip(
                    (
                        request_id_context,
                        user_id_context,
                        conversation_id_context,
                        agent_intent_context,
                    ),
                    tokens,
                    strict=True,
                )
            )
        ):
            context_var.reset(token)

    payload = json.loads(formatted)
    assert payload["request_id"] == "request-123"
    assert payload["user_id"] == "user-456"
    assert payload["conversation_id"] == "conversation-789"
    assert payload["agent_intent"] == "policy_question"
    assert payload["duration_ms"] == 8
    assert "password" not in payload
    assert "api_key" not in payload
