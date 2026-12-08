from dataclasses import dataclass
from hashlib import sha256

from app.rag.document_loader import LoadedPage


@dataclass(frozen=True)
class TextChunk:
    chunk_id: str
    content: str
    document_id: str
    document_name: str
    source: str
    page_number: int | None
    department: str | None
    access_scope: str


def chunk_pages(
    pages: list[LoadedPage],
    *,
    document_id: str,
    document_name: str,
    source: str,
    department: str | None = None,
    access_scope: str = "employee",
    chunk_size: int = 1000,
    chunk_overlap: int = 150,
) -> list[TextChunk]:
    if chunk_size <= 0 or not 0 <= chunk_overlap < chunk_size:
        raise ValueError("chunk_size must be positive and overlap smaller than size")

    chunks: list[TextChunk] = []
    for page in pages:
        text = page.text.strip()
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            if end < len(text):
                boundary = text.rfind("\n", end - chunk_overlap, end)
                if boundary > start:
                    end = boundary
            content = text[start:end].strip()
            if content:
                index = len(chunks)
                stable_source = (
                    f"{document_id}:{page.page_number}:{index}:{content}".encode()
                )
                chunk_id = sha256(stable_source).hexdigest()
                chunks.append(
                    TextChunk(
                        chunk_id=chunk_id,
                        content=content,
                        document_id=document_id,
                        document_name=document_name,
                        source=source,
                        page_number=page.page_number,
                        department=department,
                        access_scope=access_scope,
                    )
                )
            if end >= len(text):
                break
            start = max(start + 1, end - chunk_overlap)
    return chunks
