"""Unit tests for SqlTokenRepository.

The SQLAlchemy session is mocked — no database required.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.infrastructure.auth.token_cipher import TokenCipher
from src.infrastructure.auth.token_repository import ITokenRepository, SqlTokenRepository


# --------------------------------------------------------------------------- #
# Helpers                                                                       #
# --------------------------------------------------------------------------- #

# A real cipher (deterministic key) so tests exercise genuine encrypt/decrypt.
_CIPHER = TokenCipher.from_secret("unit-test-token-key")


def _repo(session, provider: str = "schwab") -> SqlTokenRepository:
    return SqlTokenRepository(session, cipher=_CIPHER, provider=provider)


def _expires() -> datetime:
    return datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _orm_row(**overrides) -> SimpleNamespace:
    # access/refresh stored as ciphertext, mirroring what save_tokens writes.
    defaults = {
        "provider": "schwab",
        "access_token": _CIPHER.encrypt("acc"),
        "refresh_token": _CIPHER.encrypt("ref"),
        "expires_at": _expires(),
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _mock_session(scalar_result=None) -> AsyncMock:
    session = AsyncMock()
    session.add = MagicMock()  # session.add() is synchronous in SQLAlchemy
    result_mock = MagicMock()
    result_mock.scalar_one_or_none.return_value = scalar_result
    session.execute.return_value = result_mock
    return session


# --------------------------------------------------------------------------- #
# ITokenRepository protocol satisfaction                                        #
# --------------------------------------------------------------------------- #

def test_sql_token_repository_satisfies_protocol():
    session = _mock_session()
    repo = _repo(session)
    assert isinstance(repo, ITokenRepository)


# --------------------------------------------------------------------------- #
# get_tokens                                                                    #
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_get_tokens_returns_none_when_no_row():
    repo = _repo(_mock_session(scalar_result=None))
    result = await repo.get_tokens()
    assert result is None


@pytest.mark.asyncio
async def test_get_tokens_returns_dict_when_row_exists():
    row = _orm_row()
    repo = _repo(_mock_session(scalar_result=row))
    result = await repo.get_tokens()
    assert result is not None
    assert result["access_token"] == "acc"
    assert result["refresh_token"] == "ref"
    assert result["expires_at"] == _expires()


@pytest.mark.asyncio
async def test_get_tokens_returns_none_when_ciphertext_unreadable():
    # Regression (n29): a row that cannot be decrypted with the configured key
    # (rotated key or legacy plaintext) fails safe to "disconnected", not a crash.
    row = _orm_row(access_token="not-valid-ciphertext", refresh_token="also-bad")
    repo = _repo(_mock_session(scalar_result=row))
    assert await repo.get_tokens() is None


# --------------------------------------------------------------------------- #
# save_tokens — insert path                                                     #
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_save_tokens_adds_new_row_when_none_exists():
    session = _mock_session(scalar_result=None)
    repo = _repo(session)
    await repo.save_tokens("new-acc", "new-ref", _expires())
    session.add.assert_called_once()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_save_tokens_persists_ciphertext_not_plaintext():
    # Regression (n29): the value handed to the DB must be encrypted, and must
    # round-trip back to the original plaintext via the cipher.
    session = _mock_session(scalar_result=None)
    repo = _repo(session)
    await repo.save_tokens("secret-access", "secret-refresh", _expires())

    added = session.add.call_args.args[0]
    assert added.access_token != "secret-access"
    assert added.refresh_token != "secret-refresh"
    assert _CIPHER.decrypt(added.access_token) == "secret-access"
    assert _CIPHER.decrypt(added.refresh_token) == "secret-refresh"


# --------------------------------------------------------------------------- #
# save_tokens — update path                                                     #
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_save_tokens_updates_existing_row():
    row = _orm_row()
    session = _mock_session(scalar_result=row)
    repo = _repo(session)
    new_expires = datetime(2026, 6, 1, tzinfo=timezone.utc)
    await repo.save_tokens("updated-acc", "updated-ref", new_expires)

    # Stored ciphertext decrypts back to the new plaintext.
    assert _CIPHER.decrypt(row.access_token) == "updated-acc"
    assert _CIPHER.decrypt(row.refresh_token) == "updated-ref"
    assert row.expires_at == new_expires
    session.add.assert_not_called()
    session.commit.assert_awaited_once()


# --------------------------------------------------------------------------- #
# clear_tokens                                                                  #
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_clear_tokens_deletes_existing_row():
    row = _orm_row()
    session = _mock_session(scalar_result=row)
    repo = _repo(session)
    await repo.clear_tokens()
    session.delete.assert_awaited_once_with(row)
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_clear_tokens_noop_when_no_row():
    session = _mock_session(scalar_result=None)
    repo = _repo(session)
    await repo.clear_tokens()
    session.delete.assert_not_called()
    session.commit.assert_not_awaited()


# --------------------------------------------------------------------------- #
# provider parameter                                                            #
# --------------------------------------------------------------------------- #

def test_default_provider_is_schwab():
    session = _mock_session()
    repo = _repo(session)
    assert repo._provider == "schwab"


def test_custom_provider_is_stored():
    session = _mock_session()
    repo = _repo(session, provider="tdameritrade")
    assert repo._provider == "tdameritrade"
