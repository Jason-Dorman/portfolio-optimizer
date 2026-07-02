"""Authenticated encryption for OAuth tokens at rest.

OAuth access/refresh tokens are account-level credentials and must never be
stored in the database in cleartext (REQUIREMENTS NFR Security). TokenCipher
wraps Fernet (AES-128-CBC + HMAC-SHA256) so SqlTokenRepository can encrypt
before insert and decrypt after read, keyed by a secret supplied from the
environment / secrets manager — never hard-coded.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

__all__ = ["TokenCipher", "InvalidToken"]


class TokenCipher:
    """Encrypts/decrypts short secrets (OAuth tokens) with Fernet."""

    def __init__(self, fernet: Fernet) -> None:
        self._fernet = fernet

    @classmethod
    def from_secret(cls, secret: str) -> TokenCipher:
        """Build a cipher from an arbitrary non-empty secret string.

        A stable 32-byte urlsafe-base64 Fernet key is derived from the secret via
        SHA-256, so any sufficiently-random master key works (a value from
        ``Fernet.generate_key()`` is recommended). Fails closed on an empty
        secret rather than silently degrading to no encryption.
        """
        if not secret:
            raise ValueError("token encryption secret must be a non-empty string")
        key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
        return cls(Fernet(key))

    def encrypt(self, plaintext: str) -> str:
        """Return ciphertext (urlsafe token) for a plaintext string."""
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        """Return the plaintext for a ciphertext token.

        Raises cryptography.fernet.InvalidToken if the token was not produced by
        this key (e.g. a legacy plaintext row or a rotated key).
        """
        return self._fernet.decrypt(token.encode()).decode()
