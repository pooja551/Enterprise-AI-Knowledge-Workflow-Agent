import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.tools.ticket_tools import TicketStatusArgs
from app.config import Settings
from app.database.models import ApprovalRequest, AuditLog
from app.database.repositories.approval_repository import ApprovalRepository
from app.database.repositories.audit_repository import AuditRepository
from app.database.repositories.ticket_repository import TicketRepository
from app.observability.context import request_id_context

logger = logging.getLogger(__name__)
APPROVER_ROLES = {"approver", "admin"}


class ApprovalNotFoundError(LookupError):
    pass


class ApprovalForbiddenError(PermissionError):
    pass


class ApprovalConflictError(ValueError):
    pass


class ApprovalService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.repository = ApprovalRepository(session)
        self.audit_repository = AuditRepository(session)
        self.ticket_repository = TicketRepository(session)

    def list_available(
        self,
        *,
        actor_id: UUID,
        actor_role: str,
    ) -> list[ApprovalRequest]:
        try:
            requests = self.repository.list_available(
                actor_id=actor_id,
                can_review=actor_role in APPROVER_ROLES,
            )
            for approval in requests:
                if self._is_expired(approval) and approval.status == "pending":
                    self._mark_expired(approval, actor_id)
            return requests
        except SQLAlchemyError as exc:
            self.session.rollback()
            logger.exception("Could not list approval requests")
            raise RuntimeError("Approval service is temporarily unavailable") from exc

    def create_request(
        self,
        *,
        requester_id: UUID,
        requested_action: str,
        ticket_id: str,
    ) -> ApprovalRequest:
        if requested_action != "close_support_ticket":
            raise ValueError("Unsupported approval action")
        validated_ticket_id = TicketStatusArgs.model_validate(
            {"ticket_id": ticket_id}
        ).ticket_id
        try:
            ticket = self.ticket_repository.get_by_ticket_id(validated_ticket_id)
            if ticket is None or ticket.user_id != requester_id:
                raise ApprovalNotFoundError("Ticket not found")
            if ticket.status != "open":
                raise ApprovalConflictError("Ticket is not open")

            now = datetime.now(UTC)
            approval = ApprovalRequest(
                requested_action=requested_action,
                requester_id=requester_id,
                action_arguments={"ticket_id": validated_ticket_id},
                status="pending",
                expires_at=now
                + timedelta(minutes=self.settings.approval_expiration_minutes),
            )
            self.repository.add(approval, commit=False)
            self._add_audit(
                user_id=requester_id,
                action="approval.request",
                approval=approval,
                outcome="success",
            )
            self.session.commit()
            logger.info(
                "approval_request_created",
                extra={
                    "event": "approval_created",
                    "approval_id": str(approval.id),
                    "approval_action": approval.requested_action,
                    "approval_status": approval.status,
                    "outcome": "pending",
                },
            )
            return approval
        except (ApprovalNotFoundError, ApprovalConflictError, ValueError):
            self.session.rollback()
            raise
        except SQLAlchemyError as exc:
            self.session.rollback()
            logger.exception("Could not create approval request")
            raise RuntimeError("Approval service is temporarily unavailable") from exc

    def get_request(
        self,
        approval_id: UUID,
        *,
        actor_id: UUID,
        actor_role: str,
    ) -> ApprovalRequest:
        try:
            approval = self.repository.get(approval_id)
            if approval is None:
                raise ApprovalNotFoundError("Approval request not found")
            if approval.requester_id != actor_id and actor_role not in APPROVER_ROLES:
                raise ApprovalNotFoundError("Approval request not found")
            if self._is_expired(approval) and approval.status == "pending":
                self._mark_expired(approval, actor_id)
            return approval
        except ApprovalNotFoundError:
            self.session.rollback()
            raise
        except SQLAlchemyError as exc:
            self.session.rollback()
            logger.exception("Could not retrieve approval request")
            raise RuntimeError("Approval service is temporarily unavailable") from exc

    def approve(
        self,
        approval_id: UUID,
        *,
        approver_id: UUID,
        approver_role: str,
    ) -> ApprovalRequest:
        if approver_role not in APPROVER_ROLES:
            raise ApprovalForbiddenError("Approval permission required")
        try:
            approval = self.repository.get_for_update(approval_id)
            if approval is None:
                raise ApprovalNotFoundError("Approval request not found")
            if approval.requester_id == approver_id:
                raise ApprovalForbiddenError(
                    "Requesters cannot approve their own request"
                )
            if self._is_expired(approval) and approval.status == "pending":
                self._mark_expired(approval, approver_id)
                raise ApprovalConflictError("Approval request has expired")
            if approval.status != "pending":
                raise ApprovalConflictError("Approval request is no longer pending")

            now = datetime.now(UTC)
            approval.status = "approved"
            approval.approver_id = approver_id
            approval.executed_at = now
            execution_result, error_code = self._execute_allowlisted_action(approval)
            approval.execution_result = execution_result
            approval.execution_error_code = error_code
            self._add_audit(
                user_id=approver_id,
                action="approval.approve",
                approval=approval,
                outcome="success",
            )
            self._add_audit(
                user_id=approver_id,
                action="support_ticket.close",
                approval=approval,
                outcome=str(execution_result["status"]),
                resource_type=(
                    "support_ticket"
                    if execution_result.get("ticket_id")
                    else "approval_request"
                ),
                resource_id=str(execution_result.get("ticket_id") or approval.id),
            )
            self.session.commit()
            logger.info(
                "approval_request_reviewed",
                extra={
                    "event": "approval_reviewed",
                    "approval_id": str(approval.id),
                    "approval_action": approval.requested_action,
                    "approval_status": approval.status,
                    "outcome": str(execution_result["status"]),
                },
            )
            return approval
        except (ApprovalNotFoundError, ApprovalForbiddenError, ApprovalConflictError):
            self.session.rollback()
            raise
        except SQLAlchemyError as exc:
            self.session.rollback()
            logger.exception("Could not approve and execute approval request")
            raise RuntimeError("Approval service is temporarily unavailable") from exc

    def reject(
        self,
        approval_id: UUID,
        *,
        approver_id: UUID,
        approver_role: str,
    ) -> ApprovalRequest:
        if approver_role not in APPROVER_ROLES:
            raise ApprovalForbiddenError("Approval permission required")
        try:
            approval = self.repository.get_for_update(approval_id)
            if approval is None:
                raise ApprovalNotFoundError("Approval request not found")
            if approval.requester_id == approver_id:
                raise ApprovalForbiddenError(
                    "Requesters cannot review their own request"
                )
            if self._is_expired(approval) and approval.status == "pending":
                self._mark_expired(approval, approver_id)
                raise ApprovalConflictError("Approval request has expired")
            if approval.status != "pending":
                raise ApprovalConflictError("Approval request is no longer pending")

            approval.status = "rejected"
            approval.approver_id = approver_id
            self._add_audit(
                user_id=approver_id,
                action="approval.reject",
                approval=approval,
                outcome="success",
            )
            self.session.commit()
            logger.info(
                "approval_request_reviewed",
                extra={
                    "event": "approval_reviewed",
                    "approval_id": str(approval.id),
                    "approval_action": approval.requested_action,
                    "approval_status": approval.status,
                    "outcome": "rejected",
                },
            )
            return approval
        except (ApprovalNotFoundError, ApprovalForbiddenError, ApprovalConflictError):
            self.session.rollback()
            raise
        except SQLAlchemyError as exc:
            self.session.rollback()
            logger.exception("Could not reject approval request")
            raise RuntimeError("Approval service is temporarily unavailable") from exc

    def _execute_allowlisted_action(
        self,
        approval: ApprovalRequest,
    ) -> tuple[dict[str, object], str | None]:
        if approval.requested_action != "close_support_ticket":
            return {"status": "failed"}, "unsupported_action"
        try:
            args = TicketStatusArgs.model_validate(approval.action_arguments)
        except ValidationError:
            return {"status": "failed"}, "invalid_action_arguments"

        ticket = self.ticket_repository.get_by_ticket_id(args.ticket_id)
        if (
            ticket is None
            or ticket.user_id != approval.requester_id
            or ticket.status != "open"
        ):
            return {
                "status": "failed",
                "ticket_id": args.ticket_id,
            }, "ticket_not_available"
        self.ticket_repository.update_status(ticket, "closed", commit=False)
        return {
            "status": "succeeded",
            "ticket_id": ticket.ticket_id,
            "ticket_status": ticket.status,
        }, None

    def _mark_expired(self, approval: ApprovalRequest, actor_id: UUID) -> None:
        approval.status = "expired"
        self._add_audit(
            user_id=actor_id,
            action="approval.expire",
            approval=approval,
            outcome="expired",
        )
        self.session.commit()
        logger.info(
            "approval_request_expired",
            extra={
                "event": "approval_expired",
                "approval_id": str(approval.id),
                "approval_action": approval.requested_action,
                "approval_status": approval.status,
                "outcome": "expired",
            },
        )

    def _add_audit(
        self,
        *,
        user_id: UUID,
        action: str,
        approval: ApprovalRequest,
        outcome: str,
        resource_type: str = "approval_request",
        resource_id: str | None = None,
    ) -> None:
        self.audit_repository.add(
            AuditLog(
                user_id=user_id,
                request_id=request_id_context.get(),
                action=action,
                resource_type=resource_type,
                resource_id=resource_id or str(approval.id),
                outcome=outcome,
                metadata_={
                    "requested_action": approval.requested_action,
                    "approval_id": str(approval.id),
                },
            ),
            commit=False,
        )

    @staticmethod
    def _is_expired(approval: ApprovalRequest) -> bool:
        expires_at = approval.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        return expires_at <= datetime.now(UTC)
