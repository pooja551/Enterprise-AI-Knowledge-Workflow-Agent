from sqlalchemy.orm import Session

from app.database.models import AuditLog


class AuditRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, audit: AuditLog, *, commit: bool = True) -> AuditLog:
        self.session.add(audit)
        if commit:
            self.session.commit()
        else:
            self.session.flush()
        self.session.refresh(audit)
        return audit
