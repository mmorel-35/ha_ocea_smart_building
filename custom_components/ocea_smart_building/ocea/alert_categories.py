"""Stable internal categories for OCEA alert labels."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OCEAAlertCategory:
    """Map known OCEA labels to stable English keys."""

    key: str
    api_values: tuple[str, ...]


OCEA_ALERT_CATEGORIES = (
    OCEAAlertCategory("leak", ("Fuite",)),
    OCEAAlertCategory("unclipping", ("Declipsage",)),
    OCEAAlertCategory("threshold_exceeded", ("Depassement",)),
    OCEAAlertCategory("residual", ("Residuel",)),
    OCEAAlertCategory("other", ("Autre",)),
)
UNKNOWN_ALERT_CATEGORY = OCEAAlertCategory("unknown", ())
DEVICE_ALERT_CATEGORIES = (*OCEA_ALERT_CATEGORIES, UNKNOWN_ALERT_CATEGORY)


def _normalize_api_value(value: str) -> str:
    """Normalize casing and whitespace without changing category meaning."""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


_CATEGORY_BY_API_VALUE = {
    _normalize_api_value(value): category
    for category in OCEA_ALERT_CATEGORIES
    for value in category.api_values
}


def category_for_api_value(value: str | None) -> OCEAAlertCategory:
    """Return a known category or the non-semantic unknown fallback."""
    if value is None:
        return UNKNOWN_ALERT_CATEGORY
    return _CATEGORY_BY_API_VALUE.get(
        _normalize_api_value(value), UNKNOWN_ALERT_CATEGORY
    )
