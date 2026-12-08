from app.config import Settings
from app.rag.citations import Citation, format_citations
from app.rag.embeddings import TextEmbedder
from app.rag.vector_store import (
    DEVELOPMENT_ACCESS_SCOPES,
    RetrievedChunk,
    SearchableVectorStore,
)


class RetrievalService:
    def __init__(
        self,
        embeddings: TextEmbedder,
        vector_store: SearchableVectorStore,
        settings: Settings,
    ) -> None:
        self.embeddings = embeddings
        self.vector_store = vector_store
        self.settings = settings

    async def retrieve(
        self,
        query: str,
        *,
        department: str | None = None,
        allowed_scopes: tuple[str, ...] = DEVELOPMENT_ACCESS_SCOPES,
    ) -> list[RetrievedChunk]:
        if not query.strip():
            raise ValueError("Retrieval query cannot be empty")
        query_embedding = await self.embeddings.embed_text(query)
        results = self.vector_store.search(
            query_embedding,
            top_k=self.settings.rag_top_k,
            department=department,
            allowed_scopes=allowed_scopes,
        )
        return [
            result
            for result in results
            if result.similarity >= self.settings.rag_similarity_threshold
        ]

    @staticmethod
    def citations(results: list[RetrievedChunk]) -> list[Citation]:
        return format_citations(
            [(result.chunk, result.similarity) for result in results]
        )
