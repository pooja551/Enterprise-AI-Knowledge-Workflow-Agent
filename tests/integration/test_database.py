from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.base import Base
from app.database.models import Document, SupportTicket
from app.database.repositories.chat_repository import ChatRepository
from app.database.repositories.document_repository import DocumentRepository
from app.database.repositories.ticket_repository import TicketRepository


def test_database_models_and_repositories() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        chat_repository = ChatRepository(session)
        conversation = chat_repository.create_conversation()
        message = chat_repository.add_message(
            conversation.id,
            "user",
            "What is the travel policy?",
        )
        assert conversation.id
        assert chat_repository.get_messages(conversation.id)[0].id == message.id

        ticket_repository = TicketRepository(session)
        ticket = ticket_repository.create(
            SupportTicket(
                ticket_id="TKT-1001",
                title="Laptop issue",
                description="The laptop does not start.",
                priority="high",
                status="open",
            )
        )
        assert ticket_repository.get_by_ticket_id("TKT-1001").id == ticket.id

        document_repository = DocumentRepository(session)
        document = document_repository.add(
            Document(
                name="travel-policy.pdf",
                source="travel-policy.pdf",
                content_type="application/pdf",
                file_size=1024,
                department="Finance",
                access_scope="employee",
                status="ingested",
                checksum="a" * 64,
            )
        )
        assert document_repository.get(document.id) is document
