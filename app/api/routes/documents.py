from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, require_roles
from app.config import Settings, get_settings
from app.database.models import User
from app.database.session import get_session
from app.rag.document_loader import DocumentValidationError
from app.schemas.document import (
    DocumentDeleteResponse,
    DocumentIngestRequest,
    DocumentListResponse,
    DocumentResponse,
    DocumentUploadResponse,
)
from app.services.document_service import DocumentIngestionService

router = APIRouter(prefix="/documents", tags=["documents"])
DatabaseSession = Annotated[Session, Depends(get_session)]
RuntimeSettings = Annotated[Settings, Depends(get_settings)]
CurrentUser = Annotated[User, Depends(get_current_user)]
DocumentManager = Annotated[
    User,
    Depends(require_roles("support", "admin")),
]


@router.post("/upload", response_model=DocumentUploadResponse, status_code=201)
async def upload_document(
    file: Annotated[UploadFile, File()],
    session: DatabaseSession,
    settings: RuntimeSettings,
    current_user: DocumentManager,
    department: Annotated[str | None, Form()] = None,
    access_scope: Annotated[str, Form()] = "employee",
    document_id: Annotated[UUID | None, Form()] = None,
) -> DocumentUploadResponse:
    content = await file.read(settings.max_document_size_bytes + 1)
    if len(content) > settings.max_document_size_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Uploaded document exceeds the size limit",
        )
    try:
        result = await DocumentIngestionService(session, settings).ingest(
            filename=file.filename or "",
            content=content,
            content_type=file.content_type,
            department=department,
            access_scope=access_scope,
            document_id=document_id,
        )
    except DocumentValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return DocumentUploadResponse(
        document=DocumentResponse.model_validate(result.document),
        duplicate=result.duplicate,
    )


@router.post("/ingest", response_model=DocumentResponse)
async def ingest_document(
    request: DocumentIngestRequest,
    session: DatabaseSession,
    settings: RuntimeSettings,
    current_user: DocumentManager,
) -> DocumentResponse:
    try:
        result = await DocumentIngestionService(session, settings).reingest(
            request.document_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DocumentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DocumentResponse.model_validate(result.document)


@router.get("", response_model=DocumentListResponse)
def list_documents(
    session: DatabaseSession,
    settings: RuntimeSettings,
    current_user: CurrentUser,
) -> DocumentListResponse:
    documents = DocumentIngestionService(session, settings).list_documents()
    return DocumentListResponse(
        documents=[DocumentResponse.model_validate(item) for item in documents]
    )


@router.delete("/{document_id}", response_model=DocumentDeleteResponse)
def delete_document(
    document_id: UUID,
    session: DatabaseSession,
    settings: RuntimeSettings,
    current_user: DocumentManager,
) -> DocumentDeleteResponse:
    deleted = DocumentIngestionService(session, settings).delete_document(document_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentDeleteResponse(deleted=True)
