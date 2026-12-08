from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import Document
from app.database.repositories.document_repository import DocumentRepository
from app.rag.chunking import chunk_pages
from app.rag.document_loader import DocumentLoader
from app.rag.embeddings import EmbeddingService, TextEmbedder
from app.rag.vector_store import VectorStore


@dataclass(frozen=True)
class IngestionResult:
    document: Document
    duplicate: bool = False


class DocumentIngestionService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        embeddings: TextEmbedder | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.repository = DocumentRepository(session)
        self.loader = DocumentLoader(settings.max_document_size_bytes)
        self.embeddings = embeddings or EmbeddingService(settings)
        self.storage_root = Path(settings.document_storage_path).resolve()

    async def ingest(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str | None,
        department: str | None = None,
        access_scope: str = "employee",
        document_id: UUID | None = None,
        force: bool = False,
    ) -> IngestionResult:
        suffix = self.loader.validate(content, filename, content_type)
        if access_scope not in {"public", "employee", "department", "restricted"}:
            raise ValueError("Unsupported document access scope")
        checksum = sha256(content).hexdigest()
        duplicate = self.repository.get_by_checksum(checksum)
        if duplicate is not None and duplicate.id != document_id:
            return IngestionResult(document=duplicate, duplicate=True)

        if document_id is not None:
            document = self.repository.get(document_id)
            if document is None:
                raise LookupError("Document not found")
            if duplicate is not None and duplicate.id == document.id:
                if (
                    not force
                    and document.status == "ingested"
                    and document.name == Path(filename).name
                    and document.department == department
                    and document.access_scope == access_scope
                ):
                    return IngestionResult(document=duplicate, duplicate=True)
            document.name = Path(filename).name
            document.source = Path(filename).name
            document.content_type = content_type or self._content_type(suffix)
            document.file_size = len(content)
            document.department = department
            document.access_scope = access_scope
            document.checksum = checksum
            document.status = "pending"
            document.error = None
            self.session.commit()
        else:
            document = Document(
                id=uuid4(),
                name=Path(filename).name,
                source=Path(filename).name,
                content_type=content_type or self._content_type(suffix),
                file_size=len(content),
                department=department,
                access_scope=access_scope,
                status="pending",
                checksum=checksum,
            )
            try:
                self.repository.add(document)
            except IntegrityError:
                self.session.rollback()
                existing = self.repository.get_by_checksum(checksum)
                if existing is not None:
                    return IngestionResult(document=existing, duplicate=True)
                raise

        stored_path = self._stored_path(document.id)
        try:
            self._write_file(stored_path, content)
            document.storage_path = str(stored_path)
            self.session.commit()

            pages = self.loader.load(content, filename, content_type)
            chunks = chunk_pages(
                pages,
                document_id=str(document.id),
                document_name=document.name,
                source=document.source,
                department=department,
                access_scope=access_scope,
                chunk_size=self.settings.chunk_size,
                chunk_overlap=self.settings.chunk_overlap,
            )
            vectors = await self.embeddings.embed_texts(
                [chunk.content for chunk in chunks]
            )
            with self.session.begin():
                vector_store = VectorStore(self.session)
                vector_store.delete_document_chunks(document.id)
                vector_store.add_chunks(chunks, vectors)
                document.status = "ingested"
                document.error = None
        except Exception as exc:
            self.session.rollback()
            failed_document = self.repository.get(document.id)
            if failed_document is not None:
                self.repository.set_status(failed_document, "failed", str(exc)[:2000])
            raise

        self.session.refresh(document)
        return IngestionResult(document=document)

    async def reingest(self, document_id: UUID) -> IngestionResult:
        document = self.repository.get(document_id)
        if document is None:
            raise LookupError("Document not found")
        stored_path = self._stored_path(document.id, document.storage_path)
        if not stored_path.is_file():
            raise FileNotFoundError("Stored source file is missing")
        content = stored_path.read_bytes()
        return await self.ingest(
            filename=document.name,
            content=content,
            content_type=document.content_type,
            department=document.department,
            access_scope=document.access_scope or "employee",
            document_id=document.id,
            force=True,
        )

    def get_document(self, document_id: UUID) -> Document | None:
        return self.repository.get(document_id)

    def list_documents(self) -> list[Document]:
        return [
            document
            for document in self.repository.list()
            if document.access_scope in {"public", "employee"}
        ]

    def delete_document(self, document_id: UUID) -> bool:
        document = self.repository.get(document_id)
        if document is None or document.access_scope not in {"public", "employee"}:
            return False
        stored_path = self._stored_path(document.id, document.storage_path)
        self.repository.delete(document)
        stored_path.unlink(missing_ok=True)
        return True

    def _stored_path(
        self,
        document_id: UUID,
        stored_path: str | None = None,
    ) -> Path:
        if stored_path is None:
            return self.storage_root / f"{document_id}.blob"
        resolved_path = Path(stored_path).resolve()
        if not resolved_path.is_relative_to(self.storage_root):
            raise ValueError("Stored document path is outside the configured directory")
        return resolved_path

    def _write_file(self, path: Path, content: bytes) -> None:
        self.storage_root.mkdir(parents=True, exist_ok=True)
        temporary_path = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        try:
            temporary_path.write_bytes(content)
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)

    @staticmethod
    def _content_type(suffix: str) -> str:
        return {
            ".pdf": "application/pdf",
            ".docx": (
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
            ".txt": "text/plain",
            ".md": "text/markdown",
            ".markdown": "text/markdown",
        }[suffix]
