import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database.base import Base
from app.database.models import ApprovalRequest, AuditLog, SupportTicket
from app.database.repositories.ticket_repository import TicketRepository
from app.database.session import get_session
from app.main import app
from tests.auth_helpers import (
    TEST_PASSWORD,
    ProvisionedIdentity,
    authorization_headers,
    provision_user,
)

TEST_SETTINGS = Settings(
    mock_llm=True,
    auth_secret_key="phase-seven-test-signing-secret-key",
    approval_expiration_minutes=60,
)


@pytest.fixture
def api_database(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'auth-approvals.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)

    def override_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: TEST_SETTINGS
    try:
        with TestClient(app) as client:
            yield client, engine
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_settings, None)
        engine.dispose()


def create_ticket(session: Session, owner: ProvisionedIdentity) -> SupportTicket:
    return TicketRepository(session).create(
        SupportTicket(
            ticket_id=f"TKT-{uuid4().hex[:12].upper()}",
            title="VPN access issue",
            description="The VPN client does not connect.",
            priority="high",
            status="open",
            user_id=owner.id,
        )
    )


def test_missing_invalid_and_valid_authentication(api_database) -> None:
    client, engine = api_database
    with Session(engine, expire_on_commit=False) as session:
        user = provision_user(session)

    assert client.get("/api/v1/auth/me").status_code == 401
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer invalid.token"},
        ).status_code
        == 401
    )
    invalid_login = client.post(
        "/api/v1/auth/token",
        data={"username": user.email, "password": "incorrect password"},
    )
    assert invalid_login.status_code == 401

    login = client.post(
        "/api/v1/auth/token",
        data={"username": user.email, "password": TEST_PASSWORD},
    )
    assert login.status_code == 200
    profile = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert profile.status_code == 200
    assert profile.json()["id"] == str(user.id)
    assert profile.json()["role"] == "employee"


def test_authentication_logs_do_not_include_credentials(
    api_database,
    caplog,
) -> None:
    client, engine = api_database
    with Session(engine) as session:
        user = provision_user(session)

    caplog.set_level(logging.INFO)
    login = client.post(
        "/api/v1/auth/token",
        data={"username": user.email, "password": TEST_PASSWORD},
        headers={"X-Request-ID": "auth-log-test"},
    )
    token = login.json()["access_token"]
    profile = client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "profile-log-test",
        },
    )

    assert profile.status_code == 200
    assert TEST_PASSWORD not in caplog.text
    assert token not in caplog.text
    assert any(
        getattr(record, "event", None) == "http_request_completed"
        for record in caplog.records
    )


def test_employee_cannot_upload_documents(api_database) -> None:
    client, engine = api_database
    with Session(engine, expire_on_commit=False) as session:
        employee = provision_user(session)

    response = client.post(
        "/api/v1/documents/upload",
        files={"file": ("note.txt", b"internal note", "text/plain")},
        headers=authorization_headers(employee, TEST_SETTINGS),
    )

    assert response.status_code == 403


def test_ticket_status_is_limited_to_owner_or_support_role(api_database) -> None:
    client, engine = api_database
    with Session(engine, expire_on_commit=False) as session:
        owner = provision_user(session)
        other = provision_user(session)
        support = provision_user(session, role="support")
        ticket = create_ticket(session, owner)

    path = "/api/v1/chat"
    other_result = client.post(
        path,
        json={"message": f"Check status of ticket {ticket.ticket_id}"},
        headers=authorization_headers(other, TEST_SETTINGS),
    )
    owner_result = client.post(
        path,
        json={"message": f"Check status of ticket {ticket.ticket_id}"},
        headers=authorization_headers(owner, TEST_SETTINGS),
    )
    support_result = client.post(
        path,
        json={"message": f"Check status of ticket {ticket.ticket_id}"},
        headers=authorization_headers(support, TEST_SETTINGS),
    )

    assert "couldn't find or access" in other_result.json()["answer"]
    assert "is open" in owner_result.json()["answer"]
    assert "is open" in support_result.json()["answer"]


def test_approval_roles_self_approval_and_single_execution(api_database) -> None:
    client, engine = api_database
    with Session(engine, expire_on_commit=False) as session:
        requester = provision_user(session)
        reviewer = provision_user(session, role="approver")
        outsider = provision_user(session)
        ticket = create_ticket(session, requester)

    request = client.post(
        "/api/v1/approvals",
        json={
            "requested_action": "close_support_ticket",
            "ticket_id": ticket.ticket_id,
        },
        headers=authorization_headers(requester, TEST_SETTINGS),
    )
    assert request.status_code == 201
    approval_id = request.json()["id"]

    assert (
        client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=authorization_headers(outsider, TEST_SETTINGS),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/approvals/{approval_id}",
            headers=authorization_headers(outsider, TEST_SETTINGS),
        ).status_code
        == 404
    )

    approved = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=authorization_headers(reviewer, TEST_SETTINGS),
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["execution_result"]["status"] == "succeeded"

    duplicate = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=authorization_headers(reviewer, TEST_SETTINGS),
    )
    assert duplicate.status_code == 409
    with Session(engine, expire_on_commit=False) as session:
        persisted_ticket = session.scalar(
            select(SupportTicket).where(SupportTicket.ticket_id == ticket.ticket_id)
        )
        events = session.scalars(
            select(AuditLog).where(
                AuditLog.resource_id == ticket.ticket_id,
                AuditLog.action == "support_ticket.close",
            )
        ).all()
        assert persisted_ticket is not None and persisted_ticket.status == "closed"
        assert len(events) == 1
    duplicate = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=authorization_headers(reviewer, TEST_SETTINGS),
    )
    assert duplicate.status_code == 409


def test_approval_list_scopes_requests_to_owner_and_reviewer(api_database) -> None:
    client, engine = api_database
    with Session(engine, expire_on_commit=False) as session:
        requester = provision_user(session)
        other_requester = provision_user(session)
        reviewer = provision_user(session, role="approver")
        first_ticket = create_ticket(session, requester)
        second_ticket = create_ticket(session, other_requester)

    first_request = client.post(
        "/api/v1/approvals",
        json={
            "requested_action": "close_support_ticket",
            "ticket_id": first_ticket.ticket_id,
        },
        headers=authorization_headers(requester, TEST_SETTINGS),
    )
    second_request = client.post(
        "/api/v1/approvals",
        json={
            "requested_action": "close_support_ticket",
            "ticket_id": second_ticket.ticket_id,
        },
        headers=authorization_headers(other_requester, TEST_SETTINGS),
    )
    assert first_request.status_code == second_request.status_code == 201

    own_response = client.get(
        "/api/v1/approvals",
        headers=authorization_headers(requester, TEST_SETTINGS),
    )
    reviewer_response = client.get(
        "/api/v1/approvals",
        headers=authorization_headers(reviewer, TEST_SETTINGS),
    )

    own_approvals = own_response.json()["approvals"]
    reviewer_approvals = reviewer_response.json()["approvals"]
    assert own_response.status_code == reviewer_response.status_code == 200
    assert [item["id"] for item in own_approvals] == [first_request.json()["id"]]
    assert {item["id"] for item in reviewer_approvals} == {
        first_request.json()["id"],
        second_request.json()["id"],
    }


def test_requester_cannot_approve_own_request_and_can_be_rejected(api_database) -> None:
    client, engine = api_database
    with Session(engine, expire_on_commit=False) as session:
        requester = provision_user(session, role="approver")
        reviewer = provision_user(session, role="admin")
        ticket = create_ticket(session, requester)
        second_ticket = create_ticket(session, requester)

    headers = authorization_headers(requester, TEST_SETTINGS)
    self_request = client.post(
        "/api/v1/approvals",
        json={
            "requested_action": "close_support_ticket",
            "ticket_id": ticket.ticket_id,
        },
        headers=headers,
    )
    assert self_request.status_code == 201
    self_approval = client.post(
        f"/api/v1/approvals/{self_request.json()['id']}/approve",
        headers=headers,
    )
    assert self_approval.status_code == 403

    reject_request = client.post(
        "/api/v1/approvals",
        json={
            "requested_action": "close_support_ticket",
            "ticket_id": second_ticket.ticket_id,
        },
        headers=headers,
    )
    rejected = client.post(
        f"/api/v1/approvals/{reject_request.json()['id']}/reject",
        headers=authorization_headers(reviewer, TEST_SETTINGS),
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    with Session(engine) as session:
        unchanged = session.scalar(
            select(SupportTicket).where(
                SupportTicket.ticket_id == second_ticket.ticket_id
            )
        )
        rejection_audit = session.scalar(
            select(AuditLog).where(AuditLog.action == "approval.reject")
        )
        assert unchanged is not None and unchanged.status == "open"
        assert rejection_audit is not None


def test_expired_approval_is_marked_and_not_executed(api_database) -> None:
    client, engine = api_database
    with Session(engine) as session:
        requester = provision_user(session)
        reviewer = provision_user(session, role="approver")
        ticket = create_ticket(session, requester)

    created = client.post(
        "/api/v1/approvals",
        json={
            "requested_action": "close_support_ticket",
            "ticket_id": ticket.ticket_id,
        },
        headers=authorization_headers(requester, TEST_SETTINGS),
    )
    approval_id = created.json()["id"]
    with Session(engine) as session:
        approval = session.get(ApprovalRequest, UUID(approval_id))
        assert approval is not None
        approval.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.commit()

    late_approval = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=authorization_headers(reviewer, TEST_SETTINGS),
    )
    assert late_approval.status_code == 409
    expired = client.get(
        f"/api/v1/approvals/{approval_id}",
        headers=authorization_headers(requester, TEST_SETTINGS),
    )
    assert expired.status_code == 200
    assert expired.json()["status"] == "expired"
    with Session(engine) as session:
        persisted_ticket = session.scalar(
            select(SupportTicket).where(SupportTicket.ticket_id == ticket.ticket_id)
        )
        expiration_audit = session.scalar(
            select(AuditLog).where(AuditLog.action == "approval.expire")
        )
        assert persisted_ticket is not None and persisted_ticket.status == "open"
        assert expiration_audit is not None


def test_failed_approved_action_records_error_and_audit(api_database) -> None:
    client, engine = api_database
    with Session(engine, expire_on_commit=False) as session:
        requester = provision_user(session)
        reviewer = provision_user(session, role="approver")
        ticket = create_ticket(session, requester)

    created = client.post(
        "/api/v1/approvals",
        json={
            "requested_action": "close_support_ticket",
            "ticket_id": ticket.ticket_id,
        },
        headers=authorization_headers(requester, TEST_SETTINGS),
    )
    with Session(engine) as session:
        ticket_row = session.scalar(
            select(SupportTicket).where(SupportTicket.ticket_id == ticket.ticket_id)
        )
        assert ticket_row is not None
        ticket_row.status = "closed"
        session.commit()

    response = client.post(
        f"/api/v1/approvals/{created.json()['id']}/approve",
        headers=authorization_headers(reviewer, TEST_SETTINGS),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["execution_result"]["status"] == "failed"
    with Session(engine) as session:
        approval = session.get(ApprovalRequest, UUID(created.json()["id"]))
        event = session.scalar(
            select(AuditLog).where(
                AuditLog.action == "support_ticket.close",
                AuditLog.resource_id == ticket.ticket_id,
            )
        )
        assert approval is not None
        assert approval.execution_error_code == "ticket_not_available"
        assert event is not None and event.outcome == "failed"
