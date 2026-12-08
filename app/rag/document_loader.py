from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePath
from zipfile import BadZipFile, ZipFile

from docx import Document as WordDocument
from pypdf import PdfReader


class DocumentValidationError(ValueError):
    """Raised when an uploaded document is invalid or cannot be parsed."""


@dataclass(frozen=True)
class LoadedPage:
    text: str
    page_number: int | None = None


SUPPORTED_MIME_TYPES: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    },
    ".txt": {"text/plain"},
    ".md": {"text/markdown", "text/x-markdown", "text/plain"},
    ".markdown": {"text/markdown", "text/x-markdown", "text/plain"},
}
GENERIC_MIME_TYPES = {"application/octet-stream", "binary/octet-stream"}


class DocumentLoader:
    def __init__(self, max_file_size_bytes: int = 10 * 1024 * 1024) -> None:
        self.max_file_size_bytes = max_file_size_bytes

    def validate(
        self,
        content: bytes,
        filename: str,
        content_type: str | None = None,
    ) -> str:
        suffix = PurePath(filename).suffix.lower()
        if suffix not in SUPPORTED_MIME_TYPES:
            raise DocumentValidationError("Unsupported document file extension")
        if not content:
            raise DocumentValidationError("Uploaded document is empty")
        if len(content) > self.max_file_size_bytes:
            raise DocumentValidationError("Uploaded document exceeds the size limit")

        declared_type = (content_type or "").split(";", maxsplit=1)[0].strip().lower()
        if (
            declared_type
            and declared_type not in SUPPORTED_MIME_TYPES[suffix]
            and declared_type not in GENERIC_MIME_TYPES
        ):
            raise DocumentValidationError(
                f"MIME type {declared_type!r} does not match {suffix} documents"
            )
        self._validate_signature(content, suffix, self.max_file_size_bytes)
        return suffix

    @staticmethod
    def _validate_signature(
        content: bytes,
        suffix: str,
        max_file_size_bytes: int,
    ) -> None:
        if suffix == ".pdf" and not content.lstrip().startswith(b"%PDF-"):
            raise DocumentValidationError("File content is not a valid PDF")
        if suffix in {".docx"}:
            try:
                with ZipFile(BytesIO(content)) as archive:
                    members = archive.infolist()
                    if "word/document.xml" not in archive.namelist():
                        raise DocumentValidationError(
                            "File content is not a DOCX document"
                        )
                    if (
                        len(members) > 10_000
                        or sum(member.file_size for member in members)
                        > max_file_size_bytes * 20
                    ):
                        raise DocumentValidationError(
                            "DOCX contents exceed the expanded size limit"
                        )
            except BadZipFile as exc:
                raise DocumentValidationError(
                    "File content is not a valid DOCX"
                ) from exc
        if suffix in {".txt", ".md", ".markdown"}:
            try:
                decoded = content.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise DocumentValidationError(
                    "Text documents must use UTF-8 encoding"
                ) from exc
            if "\x00" in decoded:
                raise DocumentValidationError("Text document contains binary data")

    def load(
        self,
        content: bytes,
        filename: str,
        content_type: str | None = None,
    ) -> list[LoadedPage]:
        suffix = self.validate(content, filename, content_type)
        try:
            if suffix == ".pdf":
                pages = [
                    LoadedPage(text=page.extract_text() or "", page_number=index)
                    for index, page in enumerate(PdfReader(BytesIO(content)).pages, 1)
                ]
            elif suffix == ".docx":
                word_document = WordDocument(BytesIO(content))
                paragraphs = [paragraph.text for paragraph in word_document.paragraphs]
                table_rows = [
                    " | ".join(cell.text for cell in row.cells)
                    for table in word_document.tables
                    for row in table.rows
                ]
                text = "\n".join(
                    part for part in paragraphs + table_rows if part.strip()
                )
                pages = [LoadedPage(text=text)]
            else:
                pages = [LoadedPage(text=content.decode("utf-8-sig"))]
        except DocumentValidationError:
            raise
        except Exception as exc:
            raise DocumentValidationError(
                f"Could not parse uploaded {suffix} document"
            ) from exc

        if not any(page.text.strip() for page in pages):
            raise DocumentValidationError("Document contains no extractable text")
        return pages
