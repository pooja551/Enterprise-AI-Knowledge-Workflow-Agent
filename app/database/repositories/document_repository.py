from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Document, DocumentChunk


class DocumentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_checksum(self, checksum: str) -> Document | None:
        statement = select(Document).where(Document.checksum == checksum)
        return self.session.scalar(statement)

    def get(self, document_id: UUID) -> Document | None:
        return self.session.get(Document, document_id)

    def list(self) -> list[Document]:
        statement = select(Document).order_by(Document.created_at.desc())
        return list(self.session.scalars(statement).all())

    def add(self, document: Document) -> Document:
        self.session.add(document)
        self.session.commit()
        self.session.refresh(document)
        return document

    def set_status(
        self,
        document: Document,
        status: str,
        error: str | None = None,
    ) -> None:
        document.status = status
        document.error = error
        self.session.commit()

    def delete(self, document: Document) -> None:
        self.session.delete(document)
        self.session.commit()

    def add_chunk(self, chunk: DocumentChunk) -> DocumentChunk:
        self.session.add(chunk)
        self.session.commit()
        self.session.refresh(chunk)
        return chunk
