import argparse
from getpass import getpass

from app.auth.passwords import hash_password
from app.database.models import User
from app.database.repositories.user_repository import UserRepository
from app.database.session import get_session_factory

USER_ROLES = ("employee", "support", "approver", "admin")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Provision an Enterprise AI application user."
    )
    parser.add_argument("email")
    parser.add_argument("display_name")
    parser.add_argument("--role", choices=USER_ROLES)
    args = parser.parse_args()

    password = getpass("Password (minimum 12 characters): ")
    repeated = getpass("Repeat password: ")
    if password != repeated:
        parser.error("Passwords do not match")
    try:
        encoded_password = hash_password(password)
    except ValueError as exc:
        parser.error(str(exc))

    with get_session_factory()() as session:
        repository = UserRepository(session)
        email = args.email.strip().lower()
        existing_user = repository.get_by_email(email)
        if existing_user is not None:
            existing_user.password_hash = encoded_password
            existing_user.display_name = args.display_name.strip()
            if args.role is not None:
                existing_user.role = args.role
            session.commit()
        else:
            repository.create(
                User(
                    email=email,
                    display_name=args.display_name.strip(),
                    role=args.role or "employee",
                    password_hash=encoded_password,
                    is_active=True,
                )
            )
    action = "Updated credentials for" if existing_user else "Created"
    role = existing_user.role if existing_user else (args.role or "employee")
    print(f"{action} {role} user {email}")
