from collections.abc import Iterator

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database.base import Base
from app.database.session import get_session
from app.main import app
from tests.auth_helpers import authorization_headers, provision_user


def test_document_upload_list_duplicate_and_delete(tmp_path) -> None:
    database_path = tmp_path / "documents.db"
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        user = provision_user(session, role="support")
    headers = authorization_headers(user)

    def override_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: Settings(
        mock_llm=True,
        document_storage_path=str(tmp_path),
    )
    try:
        with TestClient(app) as client:
            uploaded = client.post(
                "/api/v1/documents/upload",
                files={
                    "file": ("travel.txt", b"Travel requires receipts.", "text/plain")
                },
                data={"access_scope": "employee"},
                headers=headers,
            )
            assert uploaded.status_code == 201
            document_id = uploaded.json()["document"]["id"]
            assert uploaded.json()["document"]["status"] == "ingested"

            duplicate = client.post(
                "/api/v1/documents/upload",
                files={
                    "file": ("copy.txt", b"Travel requires receipts.", "text/plain")
                },
                headers=headers,
            )
            assert duplicate.status_code == 201
            assert duplicate.json()["duplicate"] is True
            assert duplicate.json()["document"]["id"] == document_id

            updated = client.post(
                "/api/v1/documents/upload",
                files={
                    "file": (
                        "travel-updated.txt",
                        b"Updated hotel reimbursement rule.",
                        "text/plain",
                    )
                },
                data={"document_id": document_id, "access_scope": "employee"},
                headers=headers,
            )
            assert updated.status_code == 201
            assert updated.json()["document"]["id"] == document_id
            assert updated.json()["document"]["name"] == "travel-updated.txt"

            retried = client.post(
                "/api/v1/documents/ingest",
                json={"document_id": document_id},
                headers=headers,
            )
            assert retried.status_code == 200
            assert retried.json()["status"] == "ingested"

            listed = client.get("/api/v1/documents", headers=headers)
            assert [document["id"] for document in listed.json()["documents"]] == [
                document_id
            ]

            deleted = client.delete(
                f"/api/v1/documents/{document_id}",
                headers=headers,
            )
            assert deleted.status_code == 200
            assert deleted.json() == {"deleted": True}
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_settings, None)
        engine.dispose()
