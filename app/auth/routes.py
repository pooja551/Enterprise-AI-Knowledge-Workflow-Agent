from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.auth.passwords import verify_password
from app.auth.schemas import TokenResponse, UserResponse
from app.auth.tokens import create_access_token
from app.config import Settings, get_settings
from app.database.models import User
from app.database.repositories.user_repository import UserRepository
from app.database.session import get_session

router = APIRouter(prefix="/auth", tags=["authentication"])
DatabaseSession = Annotated[Session, Depends(get_session)]
RuntimeSettings = Annotated[Settings, Depends(get_settings)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.post("/token", response_model=TokenResponse)
def issue_token(
    credentials: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: DatabaseSession,
    settings: RuntimeSettings,
) -> TokenResponse:
    user = UserRepository(session).get_by_email(credentials.username.lower())
    if (
        user is None
        or not user.is_active
        or not verify_password(credentials.password, user.password_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(access_token=create_access_token(user.id, settings))


@router.get("/me", response_model=UserResponse)
def get_profile(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
