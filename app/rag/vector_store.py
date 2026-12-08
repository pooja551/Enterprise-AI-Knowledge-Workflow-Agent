from dataclasses import dataclass
from math import sqrt
from typing import Protocol
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database.models import Document, DocumentChunk
from app.rag.chunking import TextChunk

DEVELOPMENT_ACCESS_SCOPES = ("public", "employee")


@dataclass(frozen=True)
class RetrievedChunk:
    chunk: DocumentChunk
    similarity: float


class SearchableVectorStore(Protocol):
    def search(
        self,
        embedding: list[float],
        *,
        top_k: int,
        department: str | None = None,
        allowed_scopes: tuple[str, ...] = DEVELOPMENT_ACCESS_SCOPES,
    ) -> list[RetrievedChunk]: ...


class VectorStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_chunks(
        self,
        chunks: list[TextChunk],
        embeddings: list[list[float]],
    ) -> list[DocumentChunk]:
        if len(chunks) != len(embeddings):
            raise ValueError("Each chunk must have exactly one embedding")
        records = [
            DocumentChunk(
                document_id=UUID(chunk.document_id),
                chunk_id=chunk.chunk_id,
                document_name=chunk.document_name,
                source=chunk.source,
                page_number=chunk.page_number,
                department=chunk.department,
                access_scope=chunk.access_scope,
                content=chunk.content,
                embedding=embedding,
            )
            for chunk, embedding in zip(chunks, embeddings, strict=True)
        ]
        self.session.add_all(records)
        return records

    def search(
        self,
        embedding: list[float],
        *,
        top_k: int,
        department: str | None = None,
        allowed_scopes: tuple[str, ...] = DEVELOPMENT_ACCESS_SCOPES,
    ) -> list[RetrievedChunk]:
        if self.session.get_bind().dialect.name != "postgresql":
            raise NotImplementedError(
                "Vector similarity search requires PostgreSQL with pgvector"
            )
        if len(embedding) != 1536:
            raise ValueError("Query embedding must have 1536 dimensions")
        if top_k <= 0:
            raise ValueError("top_k must be greater than zero")

        distance = DocumentChunk.embedding.cosine_distance(embedding)
        statement = (
            select(DocumentChunk, distance.label("distance"))
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                Document.status == "ingested",
                DocumentChunk.embedding.is_not(None),
                DocumentChunk.access_scope.in_(allowed_scopes),
                Document.access_scope.in_(allowed_scopes),
            )
        )
        if department is not None:
            statement = statement.where(
                (
                    DocumentChunk.department.is_(None)
                    | (DocumentChunk.department == department)
                )
                & (Document.department.is_(None) | (Document.department == department))
            )
        rows = self.session.execute(statement.order_by(distance).limit(top_k)).all()
        return [
            RetrievedChunk(
                chunk=chunk,
                similarity=max(-1.0, min(1.0, 1.0 - float(distance))),
            )
            for chunk, distance in rows
        ]

    def delete_document_chunks(self, document_id: UUID) -> None:
        self.session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )


class InMemoryVectorStore:
    """Test-only vector search; never used as a production persistence fallback."""

    def __init__(self) -> None:
        self._records: list[tuple[DocumentChunk, list[float]]] = []

    def add(
        self,
        chunk: DocumentChunk,
        embedding: list[float],
    ) -> None:
        self._records.append((chunk, embedding))

    def search(
        self,
        embedding: list[float],
        *,
        top_k: int,
        department: str | None = None,
        allowed_scopes: tuple[str, ...] = DEVELOPMENT_ACCESS_SCOPES,
    ) -> list[RetrievedChunk]:
        if not embedding or top_k <= 0:
            raise ValueError("A query embedding and positive top_k are required")
        results: list[RetrievedChunk] = []
        query_norm = sqrt(sum(value * value for value in embedding))
        for chunk, vector in self._records:
            if chunk.access_scope not in allowed_scopes:
                continue
            if department and chunk.department not in (None, department):
                continue
            norm = sqrt(sum(value * value for value in vector))
            score = (
                sum(left * right for left, right in zip(embedding, vector, strict=True))
                / (query_norm * norm)
                if query_norm and norm
                else 0.0
            )
            results.append(RetrievedChunk(chunk=chunk, similarity=score))
        return sorted(results, key=lambda result: result.similarity, reverse=True)[
            :top_k
        ]
