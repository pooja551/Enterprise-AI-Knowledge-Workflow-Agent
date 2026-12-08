from collections.abc import Iterator

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database.session import get_session


def settings_dependency() -> Settings:
    return get_settings()


def database_session() -> Iterator[Session]:
    yield from get_session()
