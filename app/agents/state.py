from typing import Literal, TypedDict

AgentIntent = Literal[
    "policy_question",
    "create_ticket",
    "ticket_status",
    "general_conversation",
    "sensitive_action",
]


class AgentState(TypedDict, total=False):
    conversation_id: str
    user_id: str | None
    user_message: str
    conversation_history: list[dict[str, str]]
    intent: AgentIntent | str
    retrieved_context: list[dict[str, object]]
    sources: list[dict[str, object]]
    tool_calls: list[dict[str, object]]
    tool_results: list[dict[str, object]]
    final_answer: str
    requires_approval: bool
    approval_status: Literal["pending"] | None
    approval_id: str | None
    user_role: str | None
    ticket_details: dict[str, str]
    ticket_id: str
    error: str | None
