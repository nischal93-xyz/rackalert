"""Encryption at rest for TOTP secrets (Fernet = AES-128-CBC + HMAC-SHA256)."""

from __future__ import annotations

from cryptography.fernet import Fernet


class SecretBox:
    def __init__(self, key: str) -> None:
        self._f = Fernet(key.encode() if isinstance(key, str) else key)

    def seal(self, plaintext: str) -> str:
        return self._f.encrypt(plaintext.encode()).decode()

    def open(self, token: str) -> str:
        return self._f.decrypt(token.encode()).decode()

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()
