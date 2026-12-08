from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Conversation, Message


class ChatRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_conversation(self, user_id: UUID | None = None) -> Conversation:
        conversation = Conversation(user_id=user_id)
        self.session.add(conversation)
        self.session.commit()
        self.session.refresh(conversation)
        return conversation

    def add_message(
        self,
        conversation_id: UUID,
        role: str,
        content: str,
        tool_calls: list[object] | None = None,
        sources: list[object] | None = None,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            tool_calls=tool_calls,
            sources=sources,
        )
        self.session.add(message)
        self.session.commit()
        self.session.refresh(message)
        return message

    def get_messages(self, conversation_id: UUID) -> list[Message]:
        statement = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at)
        )
        return list(self.session.scalars(statement).all())

    def get_conversation(self, conversation_id: UUID) -> Conversation | None:
        return self.session.get(Conversation, conversation_id)
