from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.auth.passwords import hash_password
from app.auth.tokens import create_access_token
from app.config import Settings, get_settings
from app.database.models import User

TEST_PASSWORD = "correct horse battery staple 2026"


@dataclass(frozen=True)
class ProvisionedIdentity:
    id: UUID
    email: str
    role: str


def provision_user(session: Session, role: str = "employee") -> ProvisionedIdentity:
    user = User(
        email=f"{uuid4().hex}@example.test",
        display_name="Test User",
        role=role,
        password_hash=hash_password(TEST_PASSWORD),
        is_active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return ProvisionedIdentity(id=user.id, email=user.email, role=user.role)


def authorization_headers(
    user: ProvisionedIdentity,
    settings: Settings | None = None,
) -> dict[str, str]:
    token = create_access_token(user.id, settings or get_settings())
    return {"Authorization": f"Bearer {token}"}
