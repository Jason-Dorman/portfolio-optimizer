"""Vendor-layer DTOs: raw price data returned by adapters before domain mapping.

VendorPriceBar is what every VendorAdapter.fetch_price_history() returns.
Command handlers receive this DTO and are responsible for resolving asset_id
and vendor_id before constructing the domain PriceBar.

This keeps infrastructure concerns (vendor API shapes) out of the domain layer
and domain concerns (asset identity, vendor provenance) out of the vendor layer.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from src.domain.models.enums import Frequency


class VendorPriceBar(BaseModel):
    """Raw OHLC bar from a vendor API, not yet mapped to a domain PriceBar.

    The four OHLC fields are the vendor's *raw* (unadjusted) prices; open/high/low
    that a vendor omits must be filled from close before constructing this object.

    ``adj_close`` is the vendor's split/dividend-adjusted close and is the basis
    for all downstream return computation (DATA-MODEL §4.1). It is optional
    because not every vendor exposes an adjusted series: adapters set it only when
    the vendor genuinely provides adjusted prices, and leave it ``None`` otherwise.
    Keeping it distinct from ``close`` prevents silently treating a raw close as
    adjusted (which corrupts returns across any split/dividend); the ingest layer
    decides — visibly and with a logged warning — how to handle a ``None``.
    """

    model_config = ConfigDict(frozen=True)

    ticker: str
    bar_date: date
    frequency: Frequency
    open: float = Field(gt=0.0)
    high: float = Field(gt=0.0)
    low: float = Field(gt=0.0)
    close: float = Field(gt=0.0)
    adj_close: float | None = Field(default=None, gt=0.0)
    volume: int | None = Field(default=None, ge=0)
    pulled_at: datetime
