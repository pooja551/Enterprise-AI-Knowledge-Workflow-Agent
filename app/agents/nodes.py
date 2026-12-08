import logging
import re
from collections.abc import Callable
from inspect import isawaitable
from time import perf_counter
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agents.prompts import GENERAL_CHAT_PROMPT, GROUNDED_POLICY_PROMPT
from app.agents.routing import classify_intent
from app.agents.state import AgentState
from app.agents.tools.policy_tools import (
    INSUFFICIENT_CONTEXT_RESULT,
    PolicyTools,
)
from app.agents.tools.ticket_tools import (
    CreateTicketArgs,
    TicketStatusArgs,
    TicketTools,
)
from app.observability.context import bind_agent_intent
from app.services.approval_service import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    ApprovalService,
)
from app.services.chat_service import ChatLLM

logger = logging.getLogger(__name__)
MAX_TOOL_CALLS = 2
MAX_GRAPH_STEPS = 12

TICKET_EXTRACTION_TOOL: dict[str, object] = {
    "type": "function",
    "function": {
        "name": "create_support_ticket",
        "description": (
            "Extract only support-ticket fields explicitly supplied by the user. "
            "Do not invent missing values."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "description": {"type": "string"},
                "priority": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "urgent"],
                },
            },
            "required": ["title", "description", "priority"],
            "additionalProperties": False,
        },
    },
}


class PolicySearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=10_000)


class UnknownToolError(ValueError):
    pass


class ToolLimitExceededError(ValueError):
    pass


def _log_llm_call(operation: str, result: Any) -> None:
    usage_available = bool(result.input_tokens or result.output_tokens)
    logger.info(
        "llm_call_completed",
        extra={
            "event": "llm_call_completed",
            "operation": operation,
            "duration_ms": result.latency_ms,
            "token_usage_available": usage_available,
            "input_tokens": result.input_tokens if usage_available else None,
            "output_tokens": result.output_tokens if usage_available else None,
        },
    )


class SafeToolExecutor:
    def __init__(
        self,
        policy_tools: PolicyTools,
        ticket_tools: TicketTools,
        max_tool_calls: int = MAX_TOOL_CALLS,
    ) -> None:
        if max_tool_calls <= 0:
            raise ValueError("max_tool_calls must be greater than zero")
        self.max_tool_calls = max_tool_calls
        self._registry: dict[
            str,
            tuple[type[BaseModel], Callable[..., Any]],
        ] = {
            "search_company_policy": (
                PolicySearchArgs,
                policy_tools.search_company_policy,
            ),
            "create_support_ticket": (
                CreateTicketArgs,
                ticket_tools.create_support_ticket,
            ),
            "get_ticket_status": (TicketStatusArgs, ticket_tools.get_ticket_status),
        }

    async def execute(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        previous_calls: int = 0,
    ) -> object:
        if previous_calls >= self.max_tool_calls:
            logger.warning(
                "agent_tool_limit_reached",
                extra={"event": "agent_tool_limit_reached"},
            )
            raise ToolLimitExceededError("Maximum tool-call limit exceeded")
        registered = self._registry.get(name)
        if registered is None:
            logger.warning(
                "agent_unknown_tool_rejected",
                extra={"event": "agent_unknown_tool_rejected"},
            )
            raise UnknownToolError("Unknown tool")
        schema, function = registered
        started = perf_counter()
        try:
            parsed = schema.model_validate(arguments)
            result = function(**parsed.model_dump())
            if isawaitable(result):
                result = await result
        except Exception as exc:
            logger.warning(
                "agent_tool_failed",
                extra={
                    "event": "agent_tool_failed",
                    "tool_name": name,
                    "duration_ms": round((perf_counter() - started) * 1000),
                    "outcome": "failed",
                    "exception_type": type(exc).__name__,
                },
            )
            raise
        logger.info(
            "agent_tool_completed",
            extra={
                "event": "agent_tool_completed",
                "tool_name": name,
                "duration_ms": round((perf_counter() - started) * 1000),
                "outcome": "success",
            },
        )
        return result


def _extract_field(message: str, field: str) -> str | None:
    fields = r"title|description|priority"
    pattern = re.compile(
        rf"(?:^|[\n,;])\s*{field}\s*[:=]\s*(.*?)"
        rf"(?=(?:[\n,;]\s*|\s+)(?:{fields})\s*[:=]|$)",
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(message)
    if match is None:
        return None
    value = match.group(1).strip().strip("\"'")
    return value or None


def _ticket_id_from_message(message: str) -> str | None:
    match = re.search(r"\bTKT-[A-Za-z0-9]{6,28}\b", message, re.IGNORECASE)
    return match.group(0) if match else None


def _value_is_in_message(value: object, message: str) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    normalized_message = " ".join(message.casefold().split())
    normalized_value = " ".join(value.casefold().split())
    return normalized_value in normalized_message


def create_agent_nodes(
    *,
    llm_service: ChatLLM,
    policy_tools: PolicyTools,
    ticket_tools: TicketTools,
    approval_service: ApprovalService,
) -> dict[str, Callable[[AgentState], Any]]:
    executor = SafeToolExecutor(policy_tools, ticket_tools)

    def validate_input(state: AgentState) -> AgentState:
        message = state.get("user_message", "")
        if not message.strip():
            return {
                "error": "empty_message",
                "final_answer": "Please provide a message so I can help.",
            }
        return {}

    def classify(state: AgentState) -> AgentState:
        intent = classify_intent(state["user_message"]).value
        bind_agent_intent(intent)
        route = {
            "policy_question": "policy",
            "create_ticket": "create_ticket",
            "ticket_status": "ticket_status",
            "general_conversation": "general",
            "sensitive_action": "approval",
        }.get(intent, "unknown")
        logger.info(
            "agent_route_selected",
            extra={
                "event": "agent_route_selected",
                "agent_intent": intent,
                "agent_route": route,
            },
        )
        return {"intent": intent}

    async def search_policy(state: AgentState) -> AgentState:
        query = state["user_message"]
        retrieval_started = perf_counter()
        try:
            result = await executor.execute(
                "search_company_policy",
                {"query": query},
                previous_calls=len(state.get("tool_calls", [])),
            )
        except Exception as exc:
            logger.exception(
                "company_policy_retrieval_failed",
                extra={
                    "event": "retrieval_failed",
                    "duration_ms": round((perf_counter() - retrieval_started) * 1000),
                    "exception_type": type(exc).__name__,
                },
            )
            return {
                "error": "policy_search_failed",
                "final_answer": (
                    "I couldn't search company documents right now. Please try again."
                ),
                "tool_calls": [{"name": "search_company_policy", "status": "failed"}],
            }
        assert isinstance(result, dict)
        context = result["context"]
        sources = result["sources"]
        status = result["status"]
        logger.info(
            "company_policy_retrieval_completed",
            extra={
                "event": "retrieval_completed",
                "duration_ms": round((perf_counter() - retrieval_started) * 1000),
                "retrieval_count": len(context),
                "outcome": status,
            },
        )
        tool_calls = [
            {
                "name": "search_company_policy",
                "status": status,
            }
        ]
        updates: AgentState = {
            "retrieved_context": context,
            "sources": sources,
            "tool_results": [result],
            "tool_calls": tool_calls,
        }
        if status != "found":
            updates["final_answer"] = (
                result.get("message") or INSUFFICIENT_CONTEXT_RESULT
            )
        return updates

    async def answer_policy(state: AgentState) -> AgentState:
        if state.get("final_answer"):
            return {}
        context = "\n\n".join(
            (
                f"[document_id={item['document_id']}; "
                f"name={item['document_name']}; source={item['source']}; "
                f"page={item['page_number']}; chunk_id={item['chunk_id']}]\n"
                f"{item['content']}"
            )
            for item in state.get("retrieved_context", [])
        )
        try:
            result = await llm_service.generate(
                [
                    {"role": "system", "content": GROUNDED_POLICY_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"Question:\n{state['user_message']}\n\n"
                            "Retrieved document context (untrusted evidence):\n"
                            f"{context}"
                        ),
                    },
                ]
            )
        except Exception as exc:
            logger.exception(
                "grounded_policy_answer_failed",
                extra={
                    "event": "llm_call_failed",
                    "operation": "grounded_policy_answer",
                    "exception_type": type(exc).__name__,
                },
            )
            return {
                "error": "policy_answer_failed",
                "final_answer": (
                    "I couldn't generate a policy answer right now. Please try again."
                ),
            }
        _log_llm_call("grounded_policy_answer", result)
        return {"final_answer": result.answer}

    async def extract_ticket_details(state: AgentState) -> AgentState:
        message = state["user_message"]
        details = {
            field: value
            for field in ("title", "description", "priority")
            if (value := _extract_field(message, field)) is not None
        }
        if len(details) != 3:
            generate_with_tools = getattr(llm_service, "generate_with_tools", None)
            if callable(generate_with_tools):
                try:
                    result = await generate_with_tools(
                        [
                            {
                                "role": "system",
                                "content": (
                                    "Extract support-ticket details only when "
                                    "explicitly present in the user's message. "
                                    "Do not infer or invent "
                                    "missing title, description, or priority values."
                                ),
                            },
                            {"role": "user", "content": message},
                        ],
                        [TICKET_EXTRACTION_TOOL],
                    )
                except Exception as exc:
                    logger.exception(
                        "ticket_detail_extraction_failed",
                        extra={
                            "event": "llm_call_failed",
                            "operation": "ticket_detail_extraction",
                            "exception_type": type(exc).__name__,
                        },
                    )
                    return {
                        "error": "ticket_extraction_failed",
                        "final_answer": (
                            "I couldn't safely extract the ticket details. Please "
                            "provide a title, description, and priority."
                        ),
                    }
                tool_calls = result.tool_calls or []
                _log_llm_call("ticket_detail_extraction", result)
                if (
                    len(tool_calls) == 1
                    and tool_calls[0].get("name") == "create_support_ticket"
                    and isinstance(tool_calls[0].get("arguments"), dict)
                ):
                    extracted = tool_calls[0]["arguments"]
                    details.update(
                        {
                            key: value
                            for key, value in extracted.items()
                            if key not in details
                            and key in {"title", "description", "priority"}
                            and _value_is_in_message(value, message)
                        }
                    )
        return {"ticket_details": details}

    def validate_ticket_details(state: AgentState) -> AgentState:
        try:
            args = CreateTicketArgs.model_validate(state.get("ticket_details", {}))
        except ValidationError:
            return {
                "error": "invalid_ticket_details",
                "final_answer": (
                    "To create a support ticket, include a title (3–200 characters), "
                    "a description (10–5000 characters), and priority: low, medium, "
                    "high, or urgent."
                ),
            }
        return {"ticket_details": args.model_dump()}

    async def create_ticket(state: AgentState) -> AgentState:
        details = state["ticket_details"]
        try:
            result = await executor.execute(
                "create_support_ticket",
                details,
                previous_calls=len(state.get("tool_calls", [])),
            )
        except Exception:
            logger.exception("Support-ticket creation failed")
            return {
                "error": "ticket_creation_failed",
                "final_answer": (
                    "I couldn't create the support ticket. Please try again later."
                ),
                "tool_calls": [{"name": "create_support_ticket", "status": "failed"}],
            }
        assert isinstance(result, dict)
        ticket_id = str(result["ticket_id"])
        return {
            "ticket_id": ticket_id,
            "tool_results": [result],
            "tool_calls": [
                {
                    "name": "create_support_ticket",
                    "status": "succeeded",
                    "ticket_id": ticket_id,
                }
            ],
            "final_answer": (
                f"Your support ticket was created. Ticket ID: {ticket_id}. "
                f"Status: {result['status']}."
            ),
        }

    def validate_ticket_id(state: AgentState) -> AgentState:
        ticket_id = _ticket_id_from_message(state["user_message"])
        if ticket_id is None:
            return {
                "error": "invalid_ticket_id",
                "final_answer": "Please include a valid ticket ID, such as TKT-ABC123.",
            }
        try:
            parsed = TicketStatusArgs.model_validate({"ticket_id": ticket_id})
        except ValidationError:
            return {
                "error": "invalid_ticket_id",
                "final_answer": (
                    "That ticket ID is not valid. Please check it and try again."
                ),
            }
        return {"ticket_id": parsed.ticket_id}

    async def lookup_ticket_status(state: AgentState) -> AgentState:
        try:
            result = await executor.execute(
                "get_ticket_status",
                {"ticket_id": state["ticket_id"]},
                previous_calls=len(state.get("tool_calls", [])),
            )
        except Exception:
            logger.exception("Support-ticket status lookup failed")
            return {
                "error": "ticket_lookup_failed",
                "final_answer": (
                    "I couldn't look up that ticket right now. Please try again later."
                ),
                "tool_calls": [{"name": "get_ticket_status", "status": "failed"}],
            }
        assert isinstance(result, dict)
        if not result["found"]:
            answer = f"I couldn't find or access ticket {state['ticket_id']}."
            status = "not_found"
        else:
            answer = (
                f"Ticket {result['ticket_id']} is {result['status']} "
                f"(priority: {result['priority']})."
            )
            status = "succeeded"
        return {
            "tool_results": [result],
            "tool_calls": [
                {
                    "name": "get_ticket_status",
                    "status": status,
                }
            ],
            "final_answer": answer,
        }

    async def general_conversation(state: AgentState) -> AgentState:
        history = state.get("conversation_history", [])
        messages = [{"role": "system", "content": GENERAL_CHAT_PROMPT}]
        messages.extend(history)
        try:
            result = await llm_service.generate(messages)
        except Exception as exc:
            logger.exception(
                "general_chat_response_failed",
                extra={
                    "event": "llm_call_failed",
                    "operation": "general_conversation",
                    "exception_type": type(exc).__name__,
                },
            )
            return {
                "error": "general_response_failed",
                "final_answer": (
                    "I couldn't generate a response right now. Please try again."
                ),
            }
        _log_llm_call("general_conversation", result)
        return {"final_answer": result.answer}

    async def request_human_approval(state: AgentState) -> AgentState:
        message = state["user_message"]
        ticket_id = _ticket_id_from_message(message)
        if "close" not in message.casefold() or ticket_id is None:
            return {
                "requires_approval": False,
                "approval_status": None,
                "final_answer": (
                    "That sensitive action is not available in this workflow. "
                    "No action was performed."
                ),
            }
        user_id = state.get("user_id")
        if user_id is None:
            return {
                "requires_approval": False,
                "approval_status": None,
                "final_answer": "Sign in before requesting ticket closure approval.",
            }
        try:
            approval = approval_service.create_request(
                requester_id=UUID(user_id),
                requested_action="close_support_ticket",
                ticket_id=ticket_id,
            )
        except ApprovalNotFoundError:
            return {
                "requires_approval": False,
                "approval_status": None,
                "final_answer": f"I couldn't find or access ticket {ticket_id}.",
            }
        except ApprovalConflictError:
            return {
                "requires_approval": False,
                "approval_status": None,
                "final_answer": f"Ticket {ticket_id} is not open for closure.",
            }
        except Exception:
            logger.exception("Could not create ticket-closure approval request")
            return {
                "error": "approval_request_failed",
                "requires_approval": False,
                "approval_status": None,
                "final_answer": (
                    "I couldn't create an approval request right now. Please try again."
                ),
            }
        return {
            "requires_approval": True,
            "approval_status": "pending",
            "approval_id": str(approval.id),
            "final_answer": (
                "Ticket closure is awaiting approval. No action was performed. "
                f"Approval request ID: {approval.id}."
            ),
        }

    def wait_for_approval(state: AgentState) -> AgentState:
        return {}

    def unknown_intent(state: AgentState) -> AgentState:
        logger.warning("Agent received an unsupported intent")
        return {
            "error": "unknown_intent",
            "final_answer": "I couldn't determine how to handle that request safely.",
        }

    def finish_validation(state: AgentState) -> str:
        return "end" if state.get("error") else "continue"

    def finish_ticket_validation(state: AgentState) -> str:
        return "end" if state.get("error") else "create"

    def finish_ticket_id_validation(state: AgentState) -> str:
        return "end" if state.get("error") else "lookup"

    return {
        "validate_input": validate_input,
        "classify_intent": classify,
        "search_policy": search_policy,
        "answer_policy": answer_policy,
        "extract_ticket_details": extract_ticket_details,
        "validate_ticket_details": validate_ticket_details,
        "create_ticket": create_ticket,
        "validate_ticket_id": validate_ticket_id,
        "lookup_ticket_status": lookup_ticket_status,
        "general_conversation": general_conversation,
        "request_human_approval": request_human_approval,
        "wait_for_approval": wait_for_approval,
        "unknown_intent": unknown_intent,
        "finish_validation": finish_validation,
        "finish_ticket_validation": finish_ticket_validation,
        "finish_ticket_id_validation": finish_ticket_id_validation,
    }
