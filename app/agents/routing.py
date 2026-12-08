import re
from enum import StrEnum


class Intent(StrEnum):
    POLICY_QUESTION = "policy_question"
    CREATE_TICKET = "create_ticket"
    TICKET_STATUS = "ticket_status"
    GENERAL_CONVERSATION = "general_conversation"
    SENSITIVE_ACTION = "sensitive_action"


_SENSITIVE_ACTION = re.compile(
    r"\b(?:approve|authorize|delete|remove|close|cancel|refund|reset|grant|revoke)"
    r"\b.{0,80}\b(?:expense|payment|account|user|ticket|access|purchase|request|"
    r"data|password|record)\b",
    re.IGNORECASE,
)
_CREATE_TICKET = re.compile(
    r"\b(?:create|open|raise|submit|log)\b.{0,40}\b(?:support\s+)?ticket\b",
    re.IGNORECASE,
)
_TICKET_STATUS = re.compile(
    r"\b(?:status|state)\s+(?:of\s+)?(?:my\s+|the\s+)?(?:support\s+)?ticket\b"
    r"|\b(?:check|track|look\s+up|where\s+is)\b.{0,40}\b(?:support\s+)?ticket\b",
    re.IGNORECASE,
)
_GENERAL_CONVERSATION = re.compile(
    r"^(?:hi|hello|hey|good morning|good afternoon|good evening|"
    r"thanks|thank you|who are you|how are you|tell me a joke)[!.? ]*$",
    re.IGNORECASE,
)
_POLICY_TERMS = re.compile(
    r"\b(?:policy|policies|handbook|guideline|procedure|company document|"
    r"travel|expense|leave|reimbursement|benefit)\b",
    re.IGNORECASE,
)


def classify_intent(message: str) -> Intent:
    normalized = message.strip()
    if _CREATE_TICKET.search(normalized):
        return Intent.CREATE_TICKET
    if _SENSITIVE_ACTION.search(normalized):
        return Intent.SENSITIVE_ACTION
    if _TICKET_STATUS.search(normalized):
        return Intent.TICKET_STATUS
    if _GENERAL_CONVERSATION.fullmatch(normalized):
        return Intent.GENERAL_CONVERSATION
    if _POLICY_TERMS.search(normalized):
        return Intent.POLICY_QUESTION
    return Intent.POLICY_QUESTION


def route_intent(intent: str) -> str:
    routes = {
        Intent.POLICY_QUESTION: "policy",
        Intent.CREATE_TICKET: "create_ticket",
        Intent.TICKET_STATUS: "ticket_status",
        Intent.GENERAL_CONVERSATION: "general",
        Intent.SENSITIVE_ACTION: "approval",
    }
    try:
        return routes[Intent(intent)]
    except (ValueError, KeyError) as exc:
        raise ValueError("Unknown agent intent") from exc
