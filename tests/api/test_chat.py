from collections.abc import Iterator
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api.routes.chat import retrieval_service_dependency
from app.database.base import Base
from app.database.models import ApprovalRequest, DocumentChunk, Message, SupportTicket
from app.database.session import get_session
from app.main import app
from app.rag.vector_store import RetrievedChunk
from tests.auth_helpers import authorization_headers, provision_user


def test_chat_creates_conversation_in_mock_mode(tmp_path) -> None:
    database_file = tmp_path / "chat.db"
    engine = create_engine(
        f"sqlite:///{database_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        user = provision_user(session)
    headers = authorization_headers(user)

    def override_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as client:
            untrusted_identity = client.post(
                "/api/v1/chat",
                json={
                    "conversation_id": None,
                    "message": "Hello",
                    "user_id": "00000000-0000-0000-0000-000000000000",
                },
                headers=headers,
            )
            assert untrusted_identity.status_code == 422
            response = client.post(
                "/api/v1/chat",
                json={"conversation_id": None, "message": "Hello"},
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        database_file.unlink(missing_ok=True)

    assert response.status_code == 200
    body = response.json()
    assert body["conversation_id"]
    assert "Mock mode response" in body["answer"]
    assert body["sources"] == []
    assert body["tool_calls"] == []
    assert body["requires_approval"] is False


def test_chat_rejects_missing_message(tmp_path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'chat-invalid.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        user = provision_user(session)

    def override_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat",
                json={"conversation_id": None, "message": ""},
                headers=authorization_headers(user),
            )
    finally:
        app.dependency_overrides.pop(get_session, None)
        engine.dispose()

    assert response.status_code == 422


def test_chat_rag_returns_citations_and_persists_them(tmp_path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'chat-rag.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        user = provision_user(session)
    headers = authorization_headers(user)

    def override_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    chunk = DocumentChunk(
        document_id=uuid4(),
        chunk_id="chat-source",
        document_name="policy.txt",
        source="policy.txt",
        page_number=1,
        access_scope="employee",
        content="Policy text",
    )

    class FakeRetrieval:
        async def retrieve(self, query: str) -> list[RetrievedChunk]:
            return [RetrievedChunk(chunk, 0.9)]

        @staticmethod
        def citations(
            results: list[RetrievedChunk],
        ) -> list[dict[str, object]]:
            result = results[0]
            return [
                {
                    "document_id": str(result.chunk.document_id),
                    "document_name": result.chunk.document_name,
                    "source": result.chunk.source,
                    "page_number": result.chunk.page_number,
                    "chunk_id": result.chunk.chunk_id,
                    "similarity": result.similarity,
                }
            ]

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[retrieval_service_dependency] = lambda: FakeRetrieval()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat",
                json={"conversation_id": None, "message": "What is the policy?"},
                headers=headers,
            )
        assert response.status_code == 200
        body = response.json()
        assert body["conversation_id"]
        assert body["sources"][0]["document_name"] == "policy.txt"
        assert body["tool_calls"][0]["name"] == "search_company_policy"
        assert body["requires_approval"] is False
        with Session(engine) as session:
            assistant_message = session.scalar(
                select(Message).where(Message.role == "assistant")
            )
            assert assistant_message is not None
            assert assistant_message.sources[0]["chunk_id"] == "chat-source"
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(retrieval_service_dependency, None)
        engine.dispose()


def test_chat_api_creates_ticket_through_agent(tmp_path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'chat-ticket.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        user = provision_user(session)
    headers = authorization_headers(user)

    def override_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat",
                json={
                    "conversation_id": None,
                    "message": (
                        "Create a support ticket\n"
                        "Title: VPN access issue\n"
                        "Description: VPN client fails to connect for remote workers.\n"
                        "Priority: high"
                    ),
                },
                headers=headers,
            )
        assert response.status_code == 200
        body = response.json()
        assert body["conversation_id"]
        assert "Ticket ID: TKT-" in body["answer"]
        assert body["tool_calls"][0]["name"] == "create_support_ticket"
        assert body["requires_approval"] is False
        ticket_id = body["answer"].split("Ticket ID: ")[1].split(".")[0]
        with Session(engine) as session:
            ticket = session.scalar(
                select(SupportTicket).where(SupportTicket.ticket_id == ticket_id)
            )
            assert ticket is not None
            assert ticket.user_id == user.id
    finally:
        app.dependency_overrides.pop(get_session, None)
        engine.dispose()


def test_chat_api_returns_pending_approval_without_running_action(tmp_path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'chat-approval.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        user = provision_user(session)
    headers = authorization_headers(user)

    def override_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat",
                json={
                    "conversation_id": None,
                    "message": (
                        "Create a support ticket\n"
                        "Title: Close request\n"
                        "Description: Please close this old support ticket.\n"
                        "Priority: low"
                    ),
                },
                headers=headers,
            )
            assert response.status_code == 200
            create_body = response.json()
            ticket_id = create_body["answer"].split("Ticket ID: ")[1].split(".")[0]
            close_response = client.post(
                "/api/v1/chat",
                json={
                    "conversation_id": create_body["conversation_id"],
                    "message": f"Please close ticket {ticket_id}",
                },
                headers=headers,
            )
        assert close_response.status_code == 200
        body = close_response.json()
        assert body["requires_approval"] is True
        assert body["approval_status"] == "pending"
        assert body["approval_id"]
        with Session(engine) as session:
            approval = session.get(ApprovalRequest, UUID(body["approval_id"]))
            ticket = session.scalar(
                select(SupportTicket).where(SupportTicket.ticket_id == ticket_id)
            )
            assert approval is not None and approval.status == "pending"
            assert ticket is not None and ticket.status == "open"
    finally:
        app.dependency_overrides.pop(get_session, None)
        engine.dispose()
