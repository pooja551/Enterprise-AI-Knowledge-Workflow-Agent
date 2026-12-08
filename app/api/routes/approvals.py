from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, require_roles
from app.config import Settings, get_settings
from app.database.models import User
from app.database.session import get_session
from app.schemas.approval import (
    ApprovalCreateRequest,
    ApprovalListResponse,
    ApprovalResponse,
)
from app.services.approval_service import (
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalNotFoundError,
    ApprovalService,
)

router = APIRouter(prefix="/approvals", tags=["approvals"])
DatabaseSession = Annotated[Session, Depends(get_session)]
RuntimeSettings = Annotated[Settings, Depends(get_settings)]
CurrentUser = Annotated[User, Depends(get_current_user)]
ApprovalReviewer = Annotated[
    User,
    Depends(require_roles("approver", "admin")),
]


@router.post("", response_model=ApprovalResponse, status_code=status.HTTP_201_CREATED)
def create_approval_request(
    request: ApprovalCreateRequest,
    session: DatabaseSession,
    settings: RuntimeSettings,
    current_user: CurrentUser,
) -> ApprovalResponse:
    try:
        approval = ApprovalService(session, settings).create_request(
            requester_id=current_user.id,
            requested_action=request.requested_action,
            ticket_id=request.validated_ticket_id(),
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Ticket not found") from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid approval request") from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc
    return ApprovalResponse.model_validate(approval)


@router.get("", response_model=ApprovalListResponse)
def list_approval_requests(
    session: DatabaseSession,
    settings: RuntimeSettings,
    current_user: CurrentUser,
) -> ApprovalListResponse:
    try:
        approvals = ApprovalService(session, settings).list_available(
            actor_id=current_user.id,
            actor_role=current_user.role,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc
    return ApprovalListResponse(
        approvals=[ApprovalResponse.model_validate(approval) for approval in approvals]
    )


@router.get("/{approval_id}", response_model=ApprovalResponse)
def get_approval_request(
    approval_id: UUID,
    session: DatabaseSession,
    settings: RuntimeSettings,
    current_user: CurrentUser,
) -> ApprovalResponse:
    try:
        approval = ApprovalService(session, settings).get_request(
            approval_id,
            actor_id=current_user.id,
            actor_role=current_user.role,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc
    return ApprovalResponse.model_validate(approval)


@router.post("/{approval_id}/approve", response_model=ApprovalResponse)
def approve_request(
    approval_id: UUID,
    session: DatabaseSession,
    settings: RuntimeSettings,
    approver: ApprovalReviewer,
) -> ApprovalResponse:
    try:
        approval = ApprovalService(session, settings).approve(
            approval_id,
            approver_id=approver.id,
            approver_role=approver.role,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found",
        ) from exc
    except ApprovalForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc
    return ApprovalResponse.model_validate(approval)


@router.post("/{approval_id}/reject", response_model=ApprovalResponse)
def reject_request(
    approval_id: UUID,
    session: DatabaseSession,
    settings: RuntimeSettings,
    approver: ApprovalReviewer,
) -> ApprovalResponse:
    try:
        approval = ApprovalService(session, settings).reject(
            approval_id,
            approver_id=approver.id,
            approver_role=approver.role,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found",
        ) from exc
    except ApprovalForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc
    return ApprovalResponse.model_validate(approval)
