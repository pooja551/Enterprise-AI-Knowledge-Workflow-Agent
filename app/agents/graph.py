import logging

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.agents.nodes import MAX_GRAPH_STEPS, create_agent_nodes
from app.agents.routing import route_intent
from app.agents.state import AgentState
from app.agents.tools.policy_tools import PolicyTools
from app.agents.tools.ticket_tools import TicketTools
from app.config import Settings, get_settings
from app.rag.retrieval import RetrievalService
from app.services.approval_service import ApprovalService
from app.services.chat_service import ChatLLM

logger = logging.getLogger(__name__)


def build_agent_graph(
    *,
    session: Session,
    llm_service: ChatLLM,
    retrieval_service: RetrievalService | None,
    user_id: str | None = None,
    user_role: str | None = None,
    settings: Settings | None = None,
):
    nodes = create_agent_nodes(
        llm_service=llm_service,
        policy_tools=PolicyTools(retrieval_service),
        ticket_tools=TicketTools(session, user_id=user_id, user_role=user_role),
        approval_service=ApprovalService(session, settings or get_settings()),
    )
    graph = StateGraph(AgentState)
    graph.add_node("validate_input", nodes["validate_input"])
    graph.add_node("classify_intent", nodes["classify_intent"])
    graph.add_node("search_policy", nodes["search_policy"])
    graph.add_node("answer_policy", nodes["answer_policy"])
    graph.add_node("extract_ticket_details", nodes["extract_ticket_details"])
    graph.add_node("validate_ticket_details", nodes["validate_ticket_details"])
    graph.add_node("create_ticket", nodes["create_ticket"])
    graph.add_node("validate_ticket_id", nodes["validate_ticket_id"])
    graph.add_node("lookup_ticket_status", nodes["lookup_ticket_status"])
    graph.add_node("general_conversation", nodes["general_conversation"])
    graph.add_node("request_human_approval", nodes["request_human_approval"])
    graph.add_node("wait_for_approval", nodes["wait_for_approval"])
    graph.add_node("unknown_intent", nodes["unknown_intent"])

    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges(
        "validate_input",
        nodes["finish_validation"],
        {"end": END, "continue": "classify_intent"},
    )
    graph.add_conditional_edges(
        "classify_intent",
        lambda state: _route_safely(state.get("intent", "")),
        {
            "policy": "search_policy",
            "create_ticket": "extract_ticket_details",
            "ticket_status": "validate_ticket_id",
            "general": "general_conversation",
            "approval": "request_human_approval",
            "unknown": "unknown_intent",
        },
    )
    graph.add_edge("search_policy", "answer_policy")
    graph.add_edge("answer_policy", END)
    graph.add_edge("extract_ticket_details", "validate_ticket_details")
    graph.add_conditional_edges(
        "validate_ticket_details",
        nodes["finish_ticket_validation"],
        {"end": END, "create": "create_ticket"},
    )
    graph.add_edge("create_ticket", END)
    graph.add_conditional_edges(
        "validate_ticket_id",
        nodes["finish_ticket_id_validation"],
        {"end": END, "lookup": "lookup_ticket_status"},
    )
    graph.add_edge("lookup_ticket_status", END)
    graph.add_edge("general_conversation", END)
    graph.add_edge("request_human_approval", "wait_for_approval")
    graph.add_edge("wait_for_approval", END)
    graph.add_edge("unknown_intent", END)
    return graph.compile()


def _route_safely(intent: str) -> str:
    try:
        return route_intent(intent)
    except ValueError:
        logger.warning("Agent could not route intent %r", intent)
        return "unknown"


async def run_agent(graph, state: AgentState) -> AgentState:
    try:
        return await graph.ainvoke(state, config={"recursion_limit": MAX_GRAPH_STEPS})
    except Exception:
        logger.exception("Agent graph execution failed")
        return {
            **state,
            "error": "agent_execution_failed",
            "final_answer": (
                "I couldn't complete that request safely. Please try again later."
            ),
        }
