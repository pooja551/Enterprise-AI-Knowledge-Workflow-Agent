from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.config import Settings, get_settings
from app.database.models import User
from app.database.session import get_session
from app.rag.embeddings import EmbeddingService
from app.rag.retrieval import RetrievalService
from app.rag.vector_store import VectorStore
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.chat_service import ChatService
from app.services.llm_service import LLMService

router = APIRouter(tags=["chat"])
DatabaseSession = Annotated[Session, Depends(get_session)]
RuntimeSettings = Annotated[Settings, Depends(get_settings)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def retrieval_service_dependency(
    session: DatabaseSession,
    settings: RuntimeSettings,
) -> RetrievalService:
    return RetrievalService(
        embeddings=EmbeddingService(settings),
        vector_store=VectorStore(session),
        settings=settings,
    )


RagRetrieval = Annotated[
    RetrievalService,
    Depends(retrieval_service_dependency),
]


@router.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    session: DatabaseSession,
    settings: RuntimeSettings,
    retrieval_service: RagRetrieval,
    current_user: CurrentUser,
) -> ChatResponse:
    try:
        result = await ChatService(
            session=session,
            llm_service=LLMService(settings),
            retrieval_service=retrieval_service,
            settings=settings,
        ).chat(
            message=request.message,
            conversation_id=request.conversation_id,
            user_id=str(current_user.id),
            user_role=current_user.role,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chat service is temporarily unavailable",
        ) from exc

    return ChatResponse(
        conversation_id=result.conversation_id,
        answer=result.answer,
        sources=result.sources,
        tool_calls=result.tool_calls,
        requires_approval=result.requires_approval,
        approval_status=result.approval_status,
        approval_id=result.approval_id,
    )
