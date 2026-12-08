from contextvars import ContextVar

request_id_context: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_context: ContextVar[str | None] = ContextVar("user_id", default=None)
conversation_id_context: ContextVar[str | None] = ContextVar(
    "conversation_id",
    default=None,
)
agent_intent_context: ContextVar[str | None] = ContextVar("agent_intent", default=None)


def bind_user_id(user_id: str) -> None:
    user_id_context.set(user_id)


def bind_conversation_id(conversation_id: str) -> None:
    conversation_id_context.set(conversation_id)


def bind_agent_intent(intent: str) -> None:
    agent_intent_context.set(intent)
