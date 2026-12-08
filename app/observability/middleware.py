import logging
import re
from time import perf_counter
from typing import Any
from uuid import uuid4

from app.observability.context import (
    agent_intent_context,
    conversation_id_context,
    request_id_context,
    user_id_context,
)

logger = logging.getLogger(__name__)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_REQUEST_CONTEXT_VARS = (
    request_id_context,
    user_id_context,
    conversation_id_context,
    agent_intent_context,
)


def _request_id(scope: dict[str, Any]) -> str:
    for name, value in scope.get("headers", []):
        if name.lower() == b"x-request-id":
            try:
                candidate = value.decode("ascii")
            except UnicodeDecodeError:
                break
            if _REQUEST_ID_PATTERN.fullmatch(candidate):
                return candidate
            break
    return str(uuid4())


class RequestContextMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id(scope)
        tokens = [
            context_var.set(value)
            for context_var, value in zip(
                _REQUEST_CONTEXT_VARS,
                (request_id, None, None, None),
                strict=True,
            )
        ]
        started = perf_counter()
        status_code = 500

        async def send_with_request_id(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception as exc:
            logger.error(
                "http_request_failed",
                extra={
                    "event": "http_request_failed",
                    "request_method": scope.get("method"),
                    "route": scope.get("path"),
                    "status_code": 500,
                    "exception_type": type(exc).__name__,
                },
            )
            raise
        finally:
            route = scope.get("route")
            logger.info(
                "http_request_completed",
                extra={
                    "event": "http_request_completed",
                    "request_method": scope.get("method"),
                    "route": getattr(route, "path", scope.get("path")),
                    "status_code": status_code,
                    "duration_ms": round((perf_counter() - started) * 1000),
                },
            )
            for context_var, token in reversed(
                list(zip(_REQUEST_CONTEXT_VARS, tokens, strict=True))
            ):
                context_var.reset(token)
