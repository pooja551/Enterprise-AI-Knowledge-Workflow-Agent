from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import SupportTicket


class TicketRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        ticket: SupportTicket,
        *,
        commit: bool = True,
    ) -> SupportTicket:
        self.session.add(ticket)
        if commit:
            self.session.commit()
        else:
            self.session.flush()
        self.session.refresh(ticket)
        return ticket

    def get_by_ticket_id(self, ticket_id: str) -> SupportTicket | None:
        statement = select(SupportTicket).where(SupportTicket.ticket_id == ticket_id)
        return self.session.scalar(statement)

    def update_status(
        self,
        ticket: SupportTicket,
        status: str,
        *,
        commit: bool = True,
    ) -> SupportTicket:
        ticket.status = status
        if commit:
            self.session.commit()
        else:
            self.session.flush()
        self.session.refresh(ticket)
        return ticket
