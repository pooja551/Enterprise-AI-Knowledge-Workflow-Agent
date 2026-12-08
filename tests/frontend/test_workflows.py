from collections.abc import Iterator
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes.chat import retrieval_service_dependency
from app.config import Settings, get_settings
from app.database.base import Base
from app.database.models import DocumentChunk
from app.database.session import get_session
from app.main import app
from app.rag.vector_store import RetrievedChunk
from frontend.api_client import APIClient
from tests.auth_helpers import TEST_PASSWORD, provision_user


class TestResponse:
    def __init__(self, response) -> None:
        self.response = response
        self.status_code = response.status_code
        self.ok = response.is_success
        self.content = response.content

    def json(self):
        return self.response.json()


class FastAPITestSession:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def request(self, method: str, url: str, **kwargs):
        kwargs.pop("timeout", None)
        response = self.client.request(method, urlsplit(url).path, **kwargs)
        return TestResponse(response)


class FixedRetrieval:
    def __init__(self) -> None:
        self.chunk = DocumentChunk(
            document_id=uuid4(),
            chunk_id="frontend-policy-chunk",
            document_name="travel-policy.txt",
            source="travel-policy.txt",
            page_number=1,
            access_scope="employee",
            content="Submit itemized travel receipts within 30 calendar days.",
        )

    async def retrieve(self, _query: str) -> list[RetrievedChunk]:
        return [RetrievedChunk(self.chunk, 0.99)]

    def citations(
        self,
        results: list[RetrievedChunk],
    ) -> list[dict[str, object]]:
        return [
            {
                "document_id": str(item.chunk.document_id),
                "document_name": item.chunk.document_name,
                "source": item.chunk.source,
                "page_number": item.chunk.page_number,
                "chunk_id": item.chunk.chunk_id,
                "similarity": item.similarity,
            }
            for item in results
        ]


def test_frontend_api_client_completes_authenticated_workflows(tmp_path) -> None:
    settings = Settings(
        mock_llm=True,
        auth_secret_key="frontend-workflow-test-signing-key",
        document_storage_path=str(tmp_path / "uploads"),
    )
    engine = create_engine(
        f"sqlite:///{tmp_path / 'frontend-workflow.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        requester = provision_user(session, role="support")
        reviewer = provision_user(session, role="approver")

    def override_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[retrieval_service_dependency] = lambda: FixedRetrieval()
    try:
        with TestClient(app) as backend:
            transport = FastAPITestSession(backend)
            requester_client = APIClient("http://testserver", session=transport)
            requester_client.login(requester.email, TEST_PASSWORD)
            profile = requester_client.get_profile()
            assert profile["role"] == "support"

            upload = requester_client.upload_document(
                filename="travel-policy.txt",
                content=b"Submit itemized travel receipts within 30 calendar days.",
                content_type="text/plain",
            )
            assert upload["document"]["status"] == "ingested"

            policy_response = requester_client.chat(
                "How many days do employees have to submit travel receipts?"
            )
            assert policy_response["sources"][0]["document_name"] == (
                "travel-policy.txt"
            )

            ticket_response = requester_client.create_support_ticket(
                title="VPN access issue",
                description="VPN client fails to connect for remote workers.",
                priority="high",
            )
            ticket_id = ticket_response["tool_calls"][0]["ticket_id"]
            status_response = requester_client.get_ticket_status(ticket_id)
            assert "is open" in status_response["answer"]

            approval = requester_client.create_approval(ticket_id)
            assert approval["status"] == "pending"

            reviewer_client = APIClient("http://testserver", session=transport)
            reviewer_client.login(reviewer.email, TEST_PASSWORD)
            reviewer_profile = reviewer_client.get_profile()
            available = reviewer_client.list_approvals()
            assert any(item["id"] == approval["id"] for item in available)
            assert approval["requester_id"] != reviewer_profile["id"]
            reviewed = reviewer_client.approve(approval["id"])
            assert reviewed["status"] == "approved"
            assert reviewed["execution_result"]["status"] == "succeeded"
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(retrieval_service_dependency, None)
        engine.dispose()
