import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import Document, DocumentChunk
from app.rag.chunking import TextChunk
from app.rag.embeddings import EmbeddingService
from app.rag.retrieval import RetrievalService
from app.rag.vector_store import VectorStore
from app.services.document_service import DocumentIngestionService

DATABASE_URL = os.getenv("PGVECTOR_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="Set PGVECTOR_TEST_DATABASE_URL to run pgvector integration tests",
)


def test_pgvector_chunk_insert_and_similarity_search() -> None:
    assert DATABASE_URL is not None
    engine = create_engine(DATABASE_URL)
    embedding = [1.0] + [0.0] * 1535
    with Session(engine) as session:
        transaction = session.begin()
        try:
            document = Document(
                name="pgvector-test.txt",
                source="pgvector-test.txt",
                content_type="text/plain",
                file_size=20,
                access_scope="employee",
                status="ingested",
                checksum=uuid4().hex + uuid4().hex,
            )
            session.add(document)
            session.flush()
            chunk = TextChunk(
                chunk_id=uuid4().hex,
                content="pgvector integration test",
                document_id=str(document.id),
                document_name=document.name,
                source=document.source,
                page_number=None,
                department=None,
                access_scope="employee",
            )
            store = VectorStore(session)
            store.add_chunks([chunk], [embedding])
            session.flush()

            results = store.search(embedding, top_k=1)

            assert len(results) == 1
            assert results[0].chunk.chunk_id == chunk.chunk_id
            assert results[0].similarity == pytest.approx(1.0, abs=1e-5)
        finally:
            transaction.rollback()
    engine.dispose()


@pytest.mark.asyncio
async def test_postgres_document_ingestion_dimension_and_retrieval(tmp_path) -> None:
    assert DATABASE_URL is not None
    engine = create_engine(DATABASE_URL)
    settings = Settings(
        mock_llm=True,
        document_storage_path=str(tmp_path),
        rag_similarity_threshold=0.1,
    )
    document_id = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            vector_type = session.scalar(
                text(
                    "SELECT format_type(atttypid, atttypmod) "
                    "FROM pg_attribute "
                    "WHERE attrelid = 'document_chunks'::regclass "
                    "AND attname = 'embedding' AND NOT attisdropped"
                )
            )
            assert vector_type == "vector(1536)"

            result = await DocumentIngestionService(session, settings).ingest(
                filename="integration-travel-policy.txt",
                content=(
                    b"Employees submit itemized travel receipts within 30 calendar "
                    b"days after returning from business travel."
                ),
                content_type="text/plain",
            )
            document_id = result.document.id
            assert result.document.status == "ingested"
            chunks = session.scalars(
                select(DocumentChunk).where(DocumentChunk.document_id == document_id)
            ).all()
            assert len(chunks) == 1
            assert len(chunks[0].embedding) == 1536

            retrieval = RetrievalService(
                EmbeddingService(settings),
                VectorStore(session),
                settings,
            )
            retrieved = await retrieval.retrieve(
                "How many days after business travel should I submit itemized receipts?"
            )
            assert retrieved
            assert retrieved[0].chunk.document_id == document_id
            assert "30 calendar days" in retrieved[0].chunk.content
    finally:
        if document_id is not None:
            with Session(engine) as session:
                document = session.get(Document, document_id)
                if document is not None:
                    session.delete(document)
                    session.commit()
        engine.dispose()
