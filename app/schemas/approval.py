from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ApprovalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requested_action: Literal["close_support_ticket"]
    ticket_id: str = Field(
        min_length=3,
        max_length=32,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{2,31}$",
    )

    def validated_ticket_id(self) -> str:
        return self.ticket_id.strip()


class ApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    requested_action: str
    requester_id: UUID
    action_arguments: dict[str, object]
    status: str
    approver_id: UUID | None
    expires_at: datetime
    execution_result: dict[str, object] | None
    executed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ApprovalListResponse(BaseModel):
    approvals: list[ApprovalResponse] = Field(default_factory=list)
