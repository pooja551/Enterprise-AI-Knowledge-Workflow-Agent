from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database.models import ApprovalRequest


class ApprovalRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, approval: ApprovalRequest, *, commit: bool = True) -> ApprovalRequest:
        self.session.add(approval)
        if commit:
            self.session.commit()
        else:
            self.session.flush()
        self.session.refresh(approval)
        return approval

    def get(self, approval_id: UUID) -> ApprovalRequest | None:
        return self.session.get(ApprovalRequest, approval_id)

    def get_for_update(self, approval_id: UUID) -> ApprovalRequest | None:
        statement = (
            select(ApprovalRequest)
            .where(ApprovalRequest.id == approval_id)
            .with_for_update()
        )
        return self.session.scalar(statement)

    def list_available(
        self,
        *,
        actor_id: UUID,
        can_review: bool,
        limit: int = 100,
    ) -> list[ApprovalRequest]:
        statement = select(ApprovalRequest).where(
            or_(
                ApprovalRequest.requester_id == actor_id,
                ((ApprovalRequest.status == "pending") if can_review else False),
            )
        )
        return list(
            self.session.scalars(
                statement.order_by(ApprovalRequest.created_at.desc()).limit(limit)
            ).all()
        )
