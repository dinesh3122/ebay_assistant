"""Presentation-safe price calculations for normalized Search listings."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


def market_price(item_price: str | None, shipping_price: str | None) -> float | None:
    """Return item plus shipping only when both Browse values are known."""

    if item_price is None or shipping_price is None:
        return None
    try:
        return float(Decimal(item_price) + Decimal(shipping_price))
    except (InvalidOperation, ValueError):
        return None


def display_price_label(
    item_price: str | None,
    shipping_price: str | None,
    tax_price: str | None,
) -> str:
    """Format a total only when item, shipping, and tax are all available."""

    if item_price is None:
        return "Price unavailable"
    try:
        item = Decimal(item_price)
        if shipping_price is not None and tax_price is not None:
            total = item + Decimal(shipping_price) + Decimal(tax_price)
            return f"${total:,.2f} total"
        return f"${item:,.2f} + shipping/tax"
    except (InvalidOperation, ValueError):
        return "Price unavailable"
