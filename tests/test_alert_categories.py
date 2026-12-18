"""Tests for stable OCEA alert category identities and translations."""

import json
from pathlib import Path

import pytest

from custom_components.ocea_smart_building.ocea.alert_categories import (
    DEVICE_ALERT_CATEGORIES,
    OCEA_ALERT_CATEGORIES,
    UNKNOWN_ALERT_CATEGORY,
    category_for_api_value,
)


@pytest.mark.parametrize(
    ("api_value", "expected_key"),
    [
        ("Fuite", "leak"),
        ("Declipsage", "unclipping"),
        ("Depassement", "threshold_exceeded"),
        ("Residuel", "residual"),
        ("Autre", "other"),
    ],
)
def test_known_api_category_uses_stable_english_key(
    api_value: str, expected_key: str
) -> None:
    assert category_for_api_value(api_value).key == expected_key


@pytest.mark.parametrize(
    ("api_value", "expected_key"),
    [
        (" Fuite ", "leak"),
        ("\tfUiTe\n", "leak"),
        (" declipsage ", "unclipping"),
        ("DEPASSEMENT", "threshold_exceeded"),
        (" résiduel ", "unknown"),
        (" autre ", "other"),
    ],
)
def test_category_normalization_handles_case_and_whitespace(
    api_value: str, expected_key: str
) -> None:
    assert category_for_api_value(api_value).key == expected_key


@pytest.mark.parametrize("api_value", [None, "", "  ", "Catégorie future"])
def test_unknown_category_uses_non_semantic_fallback(api_value: str | None) -> None:
    assert category_for_api_value(api_value) is UNKNOWN_ALERT_CATEGORY


def test_category_keys_and_api_values_are_unique() -> None:
    keys = [category.key for category in DEVICE_ALERT_CATEGORIES]
    normalized_values = [
        " ".join(value.casefold().split())
        for category in OCEA_ALERT_CATEGORIES
        for value in category.api_values
    ]

    assert len(keys) == len(set(keys))
    assert len(normalized_values) == len(set(normalized_values))


@pytest.mark.parametrize(
    "filename", ["strings.json", "translations/en.json", "translations/fr.json"]
)
def test_each_category_has_a_nonempty_translation(filename: str) -> None:
    root = Path(__file__).parents[1] / "custom_components" / "ocea_smart_building"
    translations = json.loads((root / filename).read_text(encoding="utf-8"))
    binary_sensors = translations["entity"]["binary_sensor"]

    for category in DEVICE_ALERT_CATEGORIES:
        translation = binary_sensors[f"device_{category.key}_alert"]
        assert isinstance(translation.get("name"), str)
        assert translation["name"]
