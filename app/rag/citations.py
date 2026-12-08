from typing import TypedDict

from app.database.models import DocumentChunk


class Citation(TypedDict, total=False):
    document_id: str
    document_name: str
    source: str
    page_number: int
    chunk_id: str
    similarity: float


def format_citation(
    chunk: DocumentChunk,
    similarity: float | None = None,
) -> Citation:
    citation: Citation = {
        "document_id": str(chunk.document_id),
        "document_name": chunk.document_name,
        "source": chunk.source,
        "chunk_id": chunk.chunk_id,
    }
    if chunk.page_number is not None:
        citation["page_number"] = chunk.page_number
    if similarity is not None:
        citation["similarity"] = similarity
    return citation


def format_citations(
    results: list[tuple[DocumentChunk, float]],
) -> list[Citation]:
    return [format_citation(chunk, score) for chunk, score in results]
