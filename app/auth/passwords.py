from pwdlib import PasswordHash

password_hasher = PasswordHash.recommended()
_DUMMY_PASSWORD_HASH = password_hasher.hash("not-a-real-user-password")


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    return password_hasher.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    encoded = stored_hash or _DUMMY_PASSWORD_HASH
    valid, _ = password_hasher.verify_and_update(password, encoded)
    return valid and stored_hash is not None
