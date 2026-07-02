"""Unit tests for TokenCipher (OAuth token encryption at rest)."""

from __future__ import annotations

import pytest

from src.infrastructure.auth.token_cipher import InvalidToken, TokenCipher


def test_round_trip_returns_original_plaintext():
    cipher = TokenCipher.from_secret("master-key")
    ciphertext = cipher.encrypt("super-secret-refresh-token")
    assert ciphertext != "super-secret-refresh-token"
    assert cipher.decrypt(ciphertext) == "super-secret-refresh-token"


def test_same_secret_yields_interoperable_ciphers():
    a = TokenCipher.from_secret("shared")
    b = TokenCipher.from_secret("shared")
    assert b.decrypt(a.encrypt("x")) == "x"


def test_empty_secret_fails_closed():
    with pytest.raises(ValueError):
        TokenCipher.from_secret("")


def test_wrong_key_cannot_decrypt():
    real = TokenCipher.from_secret("key-A")
    other = TokenCipher.from_secret("key-B")
    ciphertext = real.encrypt("payload")
    with pytest.raises(InvalidToken):
        other.decrypt(ciphertext)
