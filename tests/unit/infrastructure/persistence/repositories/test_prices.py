"""Tests for SqlPriceRepository — mapping, bulk_insert edge cases."""

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from src.domain.models.enums import Frequency
from src.domain.models.market_data import PriceBar
from src.infrastructure.persistence.repositories.prices import SqlPriceRepository


def _session_returning(rows):
    """AsyncMock session whose execute(...).scalars() yields the given rows."""
    session = AsyncMock()
    execute_result = MagicMock()
    execute_result.scalars.return_value = list(rows)
    session.execute.return_value = execute_result
    return session


def _orm_bar(**overrides):
    defaults = {
        "asset_id": uuid4(),
        "vendor_id": uuid4(),
        "bar_date": date(2025, 1, 2),
        "frequency": "daily",
        "adj_close": 450.0,
        "close": 451.0,
        "volume": 1_000_000,
        "pulled_at": datetime.now(timezone.utc),
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _price_bar(**overrides):
    defaults = dict(
        asset_id=uuid4(),
        bar_date=date(2025, 1, 2),
        frequency=Frequency.DAILY,
        adj_close=450.0,
        vendor_id=uuid4(),
    )
    defaults.update(overrides)
    return PriceBar(**defaults)


# --- _to_domain mapping ---

def test_to_domain_maps_frequency_enum():
    assert SqlPriceRepository._to_domain(_orm_bar()).frequency == Frequency.DAILY


def test_to_domain_maps_vendor_id():
    vid = uuid4()
    assert SqlPriceRepository._to_domain(_orm_bar(vendor_id=vid)).vendor_id == vid


def test_to_domain_maps_adj_close():
    assert SqlPriceRepository._to_domain(_orm_bar(adj_close=500.0)).adj_close == 500.0


# --- bulk_insert edge cases ---

async def test_bulk_insert_empty_list_returns_zero():
    repo = SqlPriceRepository(AsyncMock())
    assert await repo.bulk_insert([]) == 0


async def test_bulk_insert_raises_when_vendor_id_is_none():
    repo = SqlPriceRepository(AsyncMock())
    bar = _price_bar(vendor_id=None)
    with pytest.raises(ValueError, match="vendor_id"):
        await repo.bulk_insert([bar])


# --- get_prices: one bar per date, deterministic vendor selection (n3) ---

async def test_get_prices_collapses_duplicate_dates_deterministically():
    # Two vendors report the same asset/date/frequency. get_prices must return
    # exactly one bar for that date so downstream returns are not corrupted, and
    # the choice must be deterministic (lowest vendor_id, matching the ORDER BY).
    asset_id = uuid4()
    d = date(2025, 1, 2)
    lo = UUID("00000000-0000-0000-0000-000000000001")
    hi = UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")
    # Provided in ascending (bar_date, vendor_id) order, as the query would.
    rows = [
        _orm_bar(asset_id=asset_id, vendor_id=lo, bar_date=d, adj_close=100.0),
        _orm_bar(asset_id=asset_id, vendor_id=hi, bar_date=d, adj_close=999.0),
    ]
    repo = SqlPriceRepository(_session_returning(rows))
    bars = await repo.get_prices(asset_id, Frequency.DAILY)
    assert len(bars) == 1
    assert bars[0].adj_close == 100.0  # the lo-vendor bar deterministically wins


async def test_get_prices_pinned_vendor_returns_all_its_bars_unfiltered():
    asset_id = uuid4()
    vid = uuid4()
    rows = [
        _orm_bar(asset_id=asset_id, vendor_id=vid, bar_date=date(2025, 1, 2), adj_close=100.0),
        _orm_bar(asset_id=asset_id, vendor_id=vid, bar_date=date(2025, 1, 3), adj_close=101.0),
    ]
    repo = SqlPriceRepository(_session_returning(rows))
    bars = await repo.get_prices(asset_id, Frequency.DAILY, vendor_id=vid)
    assert [b.adj_close for b in bars] == [100.0, 101.0]
