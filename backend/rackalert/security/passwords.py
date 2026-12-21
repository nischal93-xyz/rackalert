"""Argon2id password hashing (argon2-cffi)."""

from __future__ import annotations

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LEN = 12
MAX_LEN = 256
_COMMON = {
    "password1234",
    "123456789012",
    "qwertyuiop12",
    "letmein12345",
    "rackalert123",
    "administrator",
    "changeme1234",
}


class WeakPassword(ValueError):
    pass


def check_policy(password: str, email: str | None = None) -> None:
    if len(password) < MIN_LEN:
        raise WeakPassword(f"password must be at least {MIN_LEN} characters")
    if len(password) > MAX_LEN:
        raise WeakPassword(f"password must be at most {MAX_LEN} characters")
    if len(set(password)) < 4:
        raise WeakPassword("password is too repetitive")
    if password.lower() in _COMMON:
        raise WeakPassword("password is too common")
    if email and email.split("@")[0].lower() in password.lower() and len(email) > 4:
        raise WeakPassword("password must not contain your email name")


class PasswordService:
    def __init__(self, time_cost: int = 3, memory_kib: int = 65536, parallelism: int = 4):
        self._ph = PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_kib,
            parallelism=parallelism,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        # Used to spend equal time when the account does not exist.
        self._dummy = self._ph.hash("rackalert-timing-equaliser")

    def hash(self, password: str) -> str:
        return self._ph.hash(password)

    def verify(self, stored_hash: str | None, password: str) -> bool:
        try:
            return self._ph.verify(stored_hash or self._dummy, password) and stored_hash is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, stored_hash: str) -> bool:
        return self._ph.check_needs_rehash(stored_hash)
