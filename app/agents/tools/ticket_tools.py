import logging
import re
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.models import AuditLog, SupportTicket
from app.database.repositories.audit_repository import AuditRepository
from app.database.repositories.ticket_repository import TicketRepository
from app.observability.context import request_id_context

logger = logging.getLogger(__name__)


class CreateTicketArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=5000)
    priority: Literal["low", "medium", "high", "urgent"]


class TicketStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ticket_id: str = Field(min_length=3, max_length=32)

    @field_validator("ticket_id")
    @classmethod
    def validate_ticket_id(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{2,31}", value):
            raise ValueError("Invalid ticket ID")
        return value


class TicketTools:
    def __init__(
        self,
        session: Session,
        user_id: str | None = None,
        user_role: str | None = None,
    ) -> None:
        self.session = session
        self.ticket_repository = TicketRepository(session)
        self.audit_repository = AuditRepository(session)
        self.user_id = UUID(user_id) if user_id else None
        self.user_role = user_role

    def create_support_ticket(
        self,
        title: str,
        description: str,
        priority: str,
    ) -> dict[str, object]:
        args = CreateTicketArgs.model_validate(
            {"title": title, "description": description, "priority": priority}
        )
        ticket = SupportTicket(
            ticket_id=f"TKT-{uuid4().hex[:28].upper()}",
            title=args.title,
            description=args.description,
            priority=args.priority,
            status="open",
            user_id=self.user_id,
        )
        try:
            self.ticket_repository.create(ticket, commit=False)
            self.audit_repository.add(
                AuditLog(
                    user_id=self.user_id,
                    request_id=request_id_context.get(),
                    action="support_ticket.create",
                    resource_type="support_ticket",
                    resource_id=ticket.ticket_id,
                    outcome="success",
                    metadata_={"priority": ticket.priority},
                ),
                commit=False,
            )
            self.session.commit()
        except SQLAlchemyError:
            self.session.rollback()
            logger.exception("Could not persist support ticket or audit record")
            raise
        return {"ticket_id": ticket.ticket_id, "status": ticket.status}

    def get_ticket_status(self, ticket_id: str) -> dict[str, object]:
        args = TicketStatusArgs.model_validate({"ticket_id": ticket_id})
        try:
            ticket = self.ticket_repository.get_by_ticket_id(args.ticket_id)
        except SQLAlchemyError:
            self.session.rollback()
            logger.exception("Could not retrieve support ticket status")
            raise
        if ticket is None or (
            self.user_id is not None
            and ticket.user_id != self.user_id
            and self.user_role not in {"support", "admin"}
        ):
            return {"found": False}
        return {
            "found": True,
            "ticket_id": ticket.ticket_id,
            "status": ticket.status,
            "title": ticket.title,
            "priority": ticket.priority,
        }
