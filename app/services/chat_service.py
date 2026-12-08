from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from logging import getLogger
from time import perf_counter
from typing import Protocol
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.tools.policy_tools import INSUFFICIENT_CONTEXT_RESULT
from app.config import Settings, get_settings
from app.database.repositories.chat_repository import ChatRepository
from app.observability.context import bind_conversation_id, bind_user_id
from app.rag.retrieval import RetrievalService
from app.rag.vector_store import RetrievedChunk
from app.services.llm_service import LLMResult

logger = getLogger(__name__)

INSUFFICIENT_CONTEXT_ANSWER = INSUFFICIENT_CONTEXT_RESULT


class ChatLLM(Protocol):
    async def generate(self, messages: Sequence[dict[str, str]]) -> LLMResult: ...


class ChatRetriever(Protocol):
    async def retrieve(self, query: str) -> list[RetrievedChunk]: ...

    def citations(
        self,
        results: list[RetrievedChunk],
    ) -> list[dict[str, object]]: ...


@dataclass(frozen=True)
class ChatResult:
    conversation_id: str
    answer: str
    sources: list[dict[str, object]]
    requires_approval: bool
    tool_calls: list[dict[str, object]]
    approval_status: str | None = None
    approval_id: str | None = None

    def __iter__(self) -> Iterator[object]:
        yield self.conversation_id
        yield self.answer
        yield self.sources
        yield self.requires_approval


class ChatService:
    def __init__(
        self,
        session: Session,
        llm_service: ChatLLM,
        retrieval_service: ChatRetriever | RetrievalService | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.repository = ChatRepository(session)
        self.llm_service = llm_service
        self.retrieval_service = retrieval_service
        self.settings = settings or get_settings()

    async def chat(
        self,
        message: str,
        conversation_id: str | None,
        *,
        user_id: str | None = None,
        user_role: str | None = None,
    ) -> ChatResult:
        started = perf_counter()
        if user_id is not None:
            bind_user_id(user_id)
        if conversation_id:
            try:
                parsed_id = UUID(conversation_id)
            except ValueError as exc:
                raise ValueError("conversation_id must be a valid UUID") from exc
            conversation = self.repository.get_conversation(parsed_id)
            if conversation is None:
                raise LookupError("Conversation not found")
            if user_id and str(conversation.user_id) != user_id:
                raise LookupError("Conversation not found")
        else:
            try:
                parsed_user_id = UUID(user_id) if user_id is not None else None
                conversation = self.repository.create_conversation(
                    user_id=parsed_user_id
                )
            except SQLAlchemyError as exc:
                logger.exception("Could not create chat conversation")
                raise RuntimeError(
                    "Chat persistence is temporarily unavailable"
                ) from exc
        bind_conversation_id(str(conversation.id))

        try:
            self.repository.add_message(
                conversation.id,
                "user",
                message,
            )
            history = self.repository.get_messages(conversation.id)
        except SQLAlchemyError as exc:
            logger.exception("Could not persist user chat message")
            raise RuntimeError("Chat persistence is temporarily unavailable") from exc

        from app.agents.graph import build_agent_graph, run_agent

        graph = build_agent_graph(
            session=self.session,
            llm_service=self.llm_service,
            retrieval_service=self.retrieval_service,
            user_id=user_id,
            user_role=user_role,
            settings=self.settings,
        )
        state = await run_agent(
            graph,
            {
                "conversation_id": str(conversation.id),
                "user_id": user_id,
                "user_role": user_role,
                "user_message": message,
                "conversation_history": [
                    {"role": stored.role, "content": stored.content}
                    for stored in history
                ],
                "sources": [],
                "tool_calls": [],
                "tool_results": [],
                "requires_approval": False,
                "approval_status": None,
            },
        )
        answer = state.get(
            "final_answer",
            "I couldn't complete that request safely. Please try again later.",
        )
        sources = state.get("sources", [])
        tool_calls = state.get("tool_calls", [])
        try:
            self.repository.add_message(
                conversation.id,
                "assistant",
                answer,
                sources=sources,
                tool_calls=tool_calls,
            )
        except SQLAlchemyError as exc:
            logger.exception("Could not persist assistant chat message")
            raise RuntimeError("Chat persistence is temporarily unavailable") from exc
        logger.info(
            "chat_completed",
            extra={
                "event": "chat_completed",
                "duration_ms": round((perf_counter() - started) * 1000),
                "approval_status": state.get("approval_status"),
                "outcome": "error" if state.get("error") else "success",
            },
        )
        return ChatResult(
            conversation_id=str(conversation.id),
            answer=answer,
            sources=sources,
            requires_approval=state.get("requires_approval", False),
            tool_calls=tool_calls,
            approval_status=state.get("approval_status"),
            approval_id=state.get("approval_id"),
        )
