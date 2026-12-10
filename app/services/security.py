"""Password hashing and validation helpers."""

from pwdlib import PasswordHash
from pwdlib.exceptions import HashVerificationError, UnknownHashError

password_hash = PasswordHash.recommended()


def validate_password_strength(password: str) -> str:
    """Require a long password with varied characters and reject whitespace-only input."""
    if len(password) < 12 or len(password) > 128:
        raise ValueError("Password must contain between 12 and 128 characters")
    if password.isspace():
        raise ValueError("Password must not contain only whitespace")
    categories = sum(
        (
            any(char.islower() for char in password),
            any(char.isupper() for char in password),
            any(char.isdigit() for char in password),
            any(not char.isalnum() for char in password),
        )
    )
    if categories < 3:
        raise ValueError("Password must use at least three character types")
    return password


def hash_password(password: str) -> str:
    """Hash a password with the recommended Argon2id configuration."""
    return password_hash.hash(validate_password_strength(password))


def verify_password(password: str, encoded: str) -> bool:
    """Verify using pwdlib's constant-time Argon2 implementation."""
    try:
        return password_hash.verify(password, encoded)
    except (HashVerificationError, UnknownHashError, ValueError, TypeError):
        return False
