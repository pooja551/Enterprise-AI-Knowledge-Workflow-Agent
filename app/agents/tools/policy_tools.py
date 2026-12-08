from typing import TypedDict

from app.rag.retrieval import RetrievalService

INSUFFICIENT_CONTEXT_RESULT = (
    "I could not find sufficient information in the available company documents "
    "to answer this question reliably."
)


class PolicySearchResult(TypedDict):
    status: str
    context: list[dict[str, object]]
    sources: list[dict[str, object]]
    message: str | None


class PolicyTools:
    def __init__(self, retrieval_service: RetrievalService | None) -> None:
        self.retrieval_service = retrieval_service

    async def search_company_policy(self, query: str) -> PolicySearchResult:
        if self.retrieval_service is None:
            return {
                "status": "unavailable",
                "context": [],
                "sources": [],
                "message": "Company document search is not available right now.",
            }

        results = await self.retrieval_service.retrieve(query)
        sources = self.retrieval_service.citations(results)
        context = [
            {
                "content": result.chunk.content,
                "document_id": str(result.chunk.document_id),
                "document_name": result.chunk.document_name,
                "source": result.chunk.source,
                "page_number": result.chunk.page_number,
                "chunk_id": result.chunk.chunk_id,
                "similarity": result.similarity,
            }
            for result in results
        ]
        if not context:
            return {
                "status": "insufficient_context",
                "context": [],
                "sources": [],
                "message": INSUFFICIENT_CONTEXT_RESULT,
            }
        return {
            "status": "found",
            "context": context,
            "sources": sources,
            "message": None,
        }
