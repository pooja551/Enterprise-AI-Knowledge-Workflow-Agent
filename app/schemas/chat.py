from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=10_000)


class ChatResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    conversation_id: str
    answer: str
    sources: list[dict[str, object]] = Field(default_factory=list)
    tool_calls: list[dict[str, object]] = Field(default_factory=list)
    requires_approval: bool = False
    approval_status: Literal["pending"] | None = None
    approval_id: str | None = None
