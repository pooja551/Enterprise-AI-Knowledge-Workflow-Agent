import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import ApprovalRequest, AuditLog, SupportTicket, User
from app.database.repositories.approval_repository import ApprovalRepository
from app.database.repositories.ticket_repository import TicketRepository
from app.services.approval_service import (
    ApprovalConflictError,
    ApprovalService,
)

DATABASE_URL = os.getenv("APPROVAL_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason=(
        "Set APPROVAL_TEST_DATABASE_URL to run approval PostgreSQL integration tests"
    ),
)


def test_approval_executes_and_cannot_execute_twice_on_postgres() -> None:
    assert DATABASE_URL is not None
    engine = create_engine(DATABASE_URL)
    ticket_id = f"TKT-{uuid4().hex[:12].upper()}"
    requester_id = None
    reviewer_id = None
    approval_id = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            requester = User(
                email=f"{uuid4().hex}@approval-test.invalid",
                display_name="Approval requester",
                role="employee",
                is_active=True,
            )
            reviewer = User(
                email=f"{uuid4().hex}@approval-test.invalid",
                display_name="Approval reviewer",
                role="approver",
                is_active=True,
            )
            session.add_all([requester, reviewer])
            session.flush()
            requester_id = requester.id
            reviewer_id = reviewer.id
            TicketRepository(session).create(
                SupportTicket(
                    ticket_id=ticket_id,
                    title="Approval integration test",
                    description="Verify approved ticket closure.",
                    priority="low",
                    status="open",
                    user_id=requester.id,
                )
            )
            approval = ApprovalService(session, Settings()).create_request(
                requester_id=requester.id,
                requested_action="close_support_ticket",
                ticket_id=ticket_id,
            )
            approval_id = approval.id
            approved = ApprovalService(session, Settings()).approve(
                approval.id,
                approver_id=reviewer.id,
                approver_role="approver",
            )
            assert approved.status == "approved"
            assert approved.execution_result["status"] == "succeeded"
            with pytest.raises(ApprovalConflictError):
                ApprovalService(session, Settings()).approve(
                    approval.id,
                    approver_id=reviewer.id,
                    approver_role="approver",
                )
            ticket = TicketRepository(session).get_by_ticket_id(ticket_id)
            assert ticket is not None and ticket.status == "closed"
    finally:
        with Session(engine) as session:
            if approval_id is not None:
                approval = ApprovalRepository(session).get(approval_id)
                if approval is not None:
                    session.delete(approval)
            session.query(AuditLog).filter(AuditLog.resource_id == ticket_id).delete(
                synchronize_session=False
            )
            session.query(SupportTicket).filter(
                SupportTicket.ticket_id == ticket_id
            ).delete(synchronize_session=False)
            if requester_id is not None:
                session.query(AuditLog).filter(AuditLog.user_id == requester_id).delete(
                    synchronize_session=False
                )
                session.query(User).filter(User.id == requester_id).delete(
                    synchronize_session=False
                )
            if reviewer_id is not None:
                session.query(AuditLog).filter(AuditLog.user_id == reviewer_id).delete(
                    synchronize_session=False
                )
                session.query(User).filter(User.id == reviewer_id).delete(
                    synchronize_session=False
                )
            session.commit()
        engine.dispose()


def test_postgres_approval_concurrency_and_rollback() -> None:
    assert DATABASE_URL is not None
    engine = create_engine(DATABASE_URL)
    ticket_id = f"TKT-{uuid4().hex[:12].upper()}"
    requester_id = None
    reviewer_ids = []
    approval_id = None
    settings = Settings(mock_llm=True)
    try:
        with Session(engine, expire_on_commit=False) as session:
            requester = User(
                email=f"{uuid4().hex}@approval-test.invalid",
                display_name="Rollback requester",
                role="employee",
                is_active=True,
            )
            reviewers = [
                User(
                    email=f"{uuid4().hex}@approval-test.invalid",
                    display_name=f"Concurrent reviewer {index}",
                    role="approver",
                    is_active=True,
                )
                for index in range(2)
            ]
            session.add_all([requester, *reviewers])
            session.flush()
            requester_id = requester.id
            reviewer_ids = [reviewer.id for reviewer in reviewers]
            TicketRepository(session).create(
                SupportTicket(
                    ticket_id=ticket_id,
                    title="Concurrent approval integration test",
                    description="Verify row locking and transaction rollback.",
                    priority="low",
                    status="open",
                    user_id=requester.id,
                )
            )
            approval = ApprovalService(session, settings).create_request(
                requester_id=requester.id,
                requested_action="close_support_ticket",
                ticket_id=ticket_id,
            )
            approval_id = approval.id

            failing_service = ApprovalService(session, settings)

            def fail_execution(_approval: ApprovalRequest):
                raise SQLAlchemyError("forced integration rollback")

            failing_service._execute_allowlisted_action = fail_execution
            with pytest.raises(RuntimeError, match="temporarily unavailable"):
                failing_service.approve(
                    approval.id,
                    approver_id=reviewers[0].id,
                    approver_role="approver",
                )
            persisted = ApprovalRepository(session).get(approval.id)
            ticket = TicketRepository(session).get_by_ticket_id(ticket_id)
            assert persisted is not None and persisted.status == "pending"
            assert ticket is not None and ticket.status == "open"

        barrier = Barrier(2)

        def approve(reviewer_id):
            with Session(engine) as session:
                barrier.wait(timeout=10)
                try:
                    ApprovalService(session, settings).approve(
                        approval_id,
                        approver_id=reviewer_id,
                        approver_role="approver",
                    )
                except ApprovalConflictError:
                    return "conflict"
                return "approved"

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(approve, reviewer_ids))
        assert sorted(outcomes) == ["approved", "conflict"]

        with Session(engine) as session:
            persisted = ApprovalRepository(session).get(approval_id)
            ticket = TicketRepository(session).get_by_ticket_id(ticket_id)
            close_events = (
                session.query(AuditLog)
                .filter(
                    AuditLog.action == "support_ticket.close",
                    AuditLog.resource_id == ticket_id,
                )
                .count()
            )
            assert persisted is not None and persisted.status == "approved"
            assert ticket is not None and ticket.status == "closed"
            assert close_events == 1
    finally:
        with Session(engine) as session:
            if approval_id is not None:
                approval = ApprovalRepository(session).get(approval_id)
                if approval is not None:
                    session.delete(approval)
            session.query(AuditLog).filter(AuditLog.resource_id == ticket_id).delete(
                synchronize_session=False
            )
            if requester_id is not None:
                session.query(AuditLog).filter(
                    AuditLog.user_id.in_([requester_id, *reviewer_ids])
                ).delete(synchronize_session=False)
            session.query(SupportTicket).filter(
                SupportTicket.ticket_id == ticket_id
            ).delete(synchronize_session=False)
            if requester_id is not None:
                session.query(User).filter(
                    User.id.in_([requester_id, *reviewer_ids])
                ).delete(synchronize_session=False)
            session.commit()
        engine.dispose()
