from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    source: str
    content_type: str
    file_size: int
    department: str | None
    access_scope: str | None
    status: str
    error: str | None
    created_at: datetime


class DocumentUploadResponse(BaseModel):
    document: DocumentResponse
    duplicate: bool = False


class DocumentIngestRequest(BaseModel):
    document_id: UUID


class DocumentListResponse(BaseModel):
    documents: list[DocumentResponse] = Field(default_factory=list)


class DocumentDeleteResponse(BaseModel):
    deleted: bool
