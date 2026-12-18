"""Tests for typed OCEA meter models."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from custom_components.ocea_smart_building.coordinator import OCEAMeterReading
from custom_components.ocea_smart_building.devices import meter_device_info
from custom_components.ocea_smart_building.ocea import (
    OCEAApiError,
    OCEADataError,
    OCEAMeter,
    OCEAPds,
    OCEAResidentIdentityError,
)
from custom_components.ocea_smart_building.ocea.models import (
    OccupationStatus,
    OCEAAddress,
    OCEAConsumptionSeries,
    OCEADashboardData,
    OCEADeviceData,
    OCEADwelling,
    OCEADwellingAlert,
    OCEADwellingDetails,
    OCEADwellingFluids,
    OCEADwellingReference,
    OCEAOccupation,
    OCEAPdsData,
    OCEAResident,
    OCEARfcConsumptionData,
    OCEAWaterConsumptionData,
    is_generic_consumption,
    is_rfc_consumption,
    is_water_consumption,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12,340", Decimal("12.340")),
        (0.25, Decimal("0.25")),
        (5, Decimal(5)),
        (None, None),
        (True, None),
        ("not-a-number", None),
        ("Infinity", None),
        ("NaN", None),
    ],
)
def test_consumption_values_are_finite_decimals(raw, expected) -> None:
    """Convert supported JSON numbers without inventing missing values."""
    data = OCEAConsumptionSeries.from_api({"consommations": [{"valeur": raw}]})
    assert data.items[0].value == expected
    assert data.raw["consommations"] == [{"valeur": raw}]
    assert OCEADashboardData.from_api({"valeur": raw}).value == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-01-02", date(2026, 1, 2)),
        ("2026-01-02T03:04:05", datetime(2026, 1, 2, 3, 4, 5, tzinfo=ZoneInfo("Europe/Paris"))),
        ("2026-07-02T03:04:05", datetime(2026, 7, 2, 3, 4, 5, tzinfo=ZoneInfo("Europe/Paris"))),
        ("2026-01-02T03:04:05Z", datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)),
        ("2026-01-02T03:04:05+02:00",
         datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=2)))),
        ("2026-03-29T02:30:00", None),
        ("2026-10-25T02:30:00", None),
        ("2026-03-29T01:59:59", datetime(2026, 3, 29, 1, 59, 59, tzinfo=ZoneInfo("Europe/Paris"))),
        ("2026-03-29T03:00:00", datetime(2026, 3, 29, 3, tzinfo=ZoneInfo("Europe/Paris"))),
        ("2026-10-25T02:30:00+02:00", datetime(2026, 10, 25, 2, 30, tzinfo=timezone(timedelta(hours=2)))),
        ("2026-10-25T02:30:00+01:00", datetime(2026, 10, 25, 2, 30, tzinfo=timezone(timedelta(hours=1)))),
        ("2024-02-29", date(2024, 2, 29)),
        ("2025-02-29", None),
        ("2024-12-31T23:59:59Z", datetime(2024, 12, 31, 23, 59, 59, tzinfo=timezone.utc)),
        ("invalid", None),
        (None, None),
        (False, None),
    ],
)
def test_consumption_dates_preserve_day_or_instant(raw, expected) -> None:
    """Preserve explicit offsets and reject ambiguous or nonexistent Paris times."""
    data = OCEAConsumptionSeries.from_api({"consommations": [{"date": raw, "valeur": 1}]})
    assert data.items[0].date == expected
    assert type(data.items[0].date) is type(expected)
    if isinstance(expected, datetime) and isinstance(data.items[0].date, datetime):
        assert data.items[0].date.utcoffset() == expected.utcoffset()


def test_optional_consumption_numbers_are_typed_and_invalid_values_are_reported(caplog) -> None:
    """Keep corrected values precise and do not expose invalid metadata in logs."""
    data = {"consommations": [
        {"type": "ConsommationRfcResponse", "valeur": 1, "valeurCoefficientee": "1,50"},
        {"type": "ConsommationEauResponse", "valeur": 2, "fuiteEstimee": "private-value"},
    ]}
    series = OCEAConsumptionSeries.from_api(data)
    corrected, water = series.items
    assert isinstance(corrected, OCEARfcConsumptionData)
    assert corrected.corrected_value == Decimal("1.50")
    assert isinstance(water, OCEAWaterConsumptionData)
    assert water.estimated_leak is None
    assert "Invalid optional numeric value" in caplog.text
    assert "private-value" not in caplog.text


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"type": "ConsommationResponse", "isEstimated": True}, (True, False, False)),
        ({"type": "ConsommationEauResponse", "fuiteEstimee": None}, (False, True, False)),
        (
            {"type": "ConsommationRfcResponse", "valeurCoefficientee": "1,5",
             "emplacement": "synthetic"},
            (False, False, True),
        ),
        ({"type": "ConsommationRfcResponse", "valeurCoefficientee": None}, (False, False, True)),
        ({"type": "ConsommationRfcResponse", "valeurCoefficientee": True}, (False, False, False)),
        ({"type": "ConsommationRfcResponse", "emplacement": 42}, (False, False, False)),
        ({"type": "ConsommationEauResponse", "isEstimated": "unknown"}, (False, False, False)),
        ({"type": "FutureResponse"}, (False, False, False)),
        ({}, (False, False, False)),
        ({"type": None}, (False, False, False)),
    ],
)
def test_consumption_variant_guards(item, expected) -> None:
    """Only refine a variant when its discriminator and typed fields are valid."""
    assert (
        is_generic_consumption(item),
        is_water_consumption(item),
        is_rfc_consumption(item),
    ) == expected


def test_pds_model_maps_ocea_response() -> None:
    """Test PDS fields are normalized from the OCEA response."""
    pds = OCEAPds.from_api(
        {
            "id": "pds-cold-1",
            "fluide": "EauFroide",
            "emplacement": "Cuisine",
            "typeReleve": "Tele",
            "fce": 1.0,
        }
    )

    assert pds == OCEAPds(
        id="pds-cold-1",
        fluid="EauFroide",
        location="Cuisine",
        reading_type="Tele",
        fce=1.0,
    )


def test_meter_model_links_pds_and_device() -> None:
    """Test a PDS is enriched with its OCEA device metadata."""
    meter = OCEAMeter.from_api(
        {
            "id": "pds-cold-1",
            "fluide": "EauFroide",
        },
        {
            "id": "device-cold-1",
            "pdsId": "pds-cold-1",
            "numeroSerie": "SERIAL-1",
            "datePose": "2023-07-07T00:00:00Z",
        },
    )

    assert meter.pds.id == "pds-cold-1"
    assert meter.device_id == "device-cold-1"
    assert meter.serial_number == "SERIAL-1"
    assert meter.identifier == "pds-cold-1"
    device_info = meter_device_info(meter)
    assert device_info is not None
    assert device_info["identifiers"] == {
        ("ocea_smart_building", "device-cold-1")
    }
    assert device_info["serial_number"] == "SERIAL-1"
    assert device_info["suggested_area"] == "autre"
    assert device_info["translation_key"] == "meter"
    assert device_info["translation_placeholders"] == {"serial_number": "SERIAL-1"}
    assert device_info.get("manufacturer") is None
    assert device_info.get("model") is None
    assert device_info.get("hw_version") is None
    assert device_info.get("sw_version") is None


def test_meter_without_associated_device_has_no_physical_device_descriptor() -> None:
    """Do not substitute a PDS identity when no device is associated."""
    meter = OCEAMeter.from_api(
        {"id": "pds-cold-1", "fluide": "EauFroide"},
        None,
    )

    assert meter_device_info(meter) is None


def test_device_model_keeps_device_and_pds_ids_separate() -> None:
    device = OCEADeviceData.from_api(
        {
            "id": "device-1",
            "pdsId": "pds-1",
            "numeroSerie": "SERIAL-1",
            "datePose": "2023-07-07",
        }
    )
    assert device.device_id == "device-1"
    assert device.pds_id == "pds-1"
    assert device.serial_number == "SERIAL-1"
    assert device.installation_date == "2023-07-07"


@pytest.mark.parametrize(
    "device",
    [
        {"pdsId": "pds-1"},
        {"id": None, "pdsId": "pds-1"},
        {"id": "", "pdsId": "pds-1"},
        {"id": "  ", "pdsId": "pds-1"},
        {"id": 42, "pdsId": "pds-1"},
    ],
)
def test_device_requires_a_nonempty_string_identity(device: dict) -> None:
    with pytest.raises(OCEAApiError, match="device identifier"):
        OCEADeviceData.from_api(device)
    with pytest.raises(OCEAApiError, match="device identifier"):
        OCEAMeter.from_api({"id": "pds-1"}, device)


@pytest.mark.parametrize(
    "device",
    [
        {"id": "device-1", "pdsId": "pds-1"},
        {"id": "device-1", "pdsId": "pds-1", "numeroSerie": None},
        {"id": "device-1", "pdsId": "pds-1", "numeroSerie": ""},
        {"id": "device-1", "pdsId": "pds-1", "numeroSerie": " \t "},
        {"id": "device-1", "pdsId": "pds-1", "numeroSerie": 42},
        {"id": "device-1", "pdsId": "pds-1", "numeroSerie": True},
    ],
)
def test_physical_device_requires_nonempty_string_serial(device: dict) -> None:
    """Reject physical-device records without a valid serial number."""
    with pytest.raises(OCEADataError, match="device serial number"):
        OCEADeviceData.from_api(device)
    with pytest.raises(OCEADataError, match="device serial number"):
        OCEAMeter.from_api({"id": "pds-1"}, device)


def test_pds_without_device_is_valid_without_a_serial_number() -> None:
    """A PDS remains valid when no physical device is associated."""
    pds = OCEAPdsData.from_api({"id": "pds-1", "emplacement": "Cuisine"})
    meter = pds.as_meter(None)

    assert meter.pds.id == "pds-1"
    assert meter.pds.location == "Cuisine"
    assert meter.device_id is None
    assert meter.serial_number is None
    assert meter.device_suggested_area is None


@pytest.mark.parametrize(
    ("location", "expected_area"),
    [(None, "autre"), ("", "autre"), ("Salon", "Salon")],
)
def test_physical_device_uses_pds_location_as_suggested_area(
    location: str | None, expected_area: str
) -> None:
    """Use a PDS location or the documented fallback for physical devices."""
    pds = OCEAPdsData.from_api({
        "id": "pds-1",
        "fluide": "EauFroide",
        "emplacement": location,
    })
    meter = pds.as_meter(
        OCEADeviceData.from_api({
            "id": "device-1",
            "pdsId": "pds-1",
            "numeroSerie": "SERIAL-1",
        }),
    )

    assert meter.device_suggested_area == expected_area


def test_dwelling_alert_typed_model() -> None:
    dwelling_alert = OCEADwellingAlert.from_api({
        "typeAlerte": "Fuite",
        "numeroSerieAppareil": "SERIAL-1",
        "fluide": "EauFroide",
        "dateDebut": "2026-01-02",
        "dateFin": "2026-01-03T12:30:00+02:00",
        "niveau": "Deux",
        "perteTotale": 1.25,
        "debitMoyen": 0.5,
    })
    assert dwelling_alert.category == "Fuite"
    assert dwelling_alert.level == "Deux"
    assert dwelling_alert.start_date == date(2026, 1, 2)
    assert dwelling_alert.end_date == datetime(
        2026, 1, 3, 12, 30, tzinfo=timezone(timedelta(hours=2))
    )
    assert dwelling_alert.total_loss == Decimal("1.25")
    assert dwelling_alert.average_flow == Decimal("0.5")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-01-02T12:30:00+02:00", datetime(2026, 1, 2, 12, 30, tzinfo=timezone(timedelta(hours=2)))),
        ("2026-01-02T12:30:00", datetime(2026, 1, 2, 12, 30, tzinfo=ZoneInfo("Europe/Paris"))),
        ("2026-01-02", date(2026, 1, 2)),
    ],
)
def test_dwelling_alert_dates_keep_timezone(value: str, expected: date | datetime) -> None:
    alert = OCEADwellingAlert.from_api({
        "dateDebut": value,
        "dateFin": None,
    })
    assert alert.start_date == expected


@pytest.mark.parametrize(
    "value",
    ["2026-03-29T02:30:00", "2026-10-25T02:30:00", "not-a-date"],
)
def test_dwelling_alert_invalid_or_dst_ambiguous_dates_are_none(value: str) -> None:
    alert = OCEADwellingAlert.from_api({"dateDebut": value})
    assert alert.start_date is None
    assert alert.start_date_invalid


def test_dwelling_alert_absent_and_invalid_numeric_values_are_distinct() -> None:
    absent = OCEADwellingAlert.from_api({"perteTotale": None})
    invalid = OCEADwellingAlert.from_api({"perteTotale": "not-a-number"})
    assert absent.total_loss is None
    assert absent.total_loss_invalid is False
    assert invalid.total_loss is None
    assert invalid.total_loss_invalid is True


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (OCEADwellingAlert, {"typeAlerte": 42}),
        (OCEADwellingAlert, {"dateDebut": 42}),
    ],
)
def test_invalid_alert_fields_raise_data_error(model, payload) -> None:
    with pytest.raises(OCEAApiError, match="Invalid"):
        model.from_api(payload)


def test_meter_reading_can_be_unavailable() -> None:
    """Test an unavailable reading still identifies its meter."""
    meter = OCEAMeter.from_api(
        {"id": "pds-cold-1", "fluide": "EauFroide"},
        None,
    )

    reading = OCEAMeterReading(meter=meter, value=None, latest_date=None)

    assert reading.meter is meter
    assert reading.value is None
    assert reading.latest_date is None


def test_meter_keeps_ocea_device_factor() -> None:
    """Test the device correction factor is retained when provided."""
    meter = OCEAMeter.from_api(
        {"id": "pds-cold-1", "fluide": "EauFroide"},
        {
            "id": "device-cold-1",
            "pdsId": "pds-cold-1",
            "numeroSerie": "SERIAL-1",
            "fc": 1.25,
        },
    )

    assert meter.correction_factor == 1.25


def test_meter_reading_keeps_consumption_metadata() -> None:
    """Test consumption metadata is represented by the typed reading."""
    meter = OCEAMeter.from_api(
        {"id": "pds-cold-1", "fluide": "EauFroide"},
        None,
    )

    reading = OCEAMeterReading(
        meter=meter,
        value=Decimal("0.321"),
        latest_date=date(2026, 9, 15),
        unit="m3",
        estimated_leak=Decimal(0),
        consent=True,
        response_type="ConsommationEauResponse",
    )

    assert reading.unit == "m3"
    assert reading.estimated_leak == 0.0
    assert reading.consent is True
    assert reading.response_type == "ConsommationEauResponse"


@pytest.mark.parametrize(
    ("field", "value"),
    [("numeroSerie", 3), ("datePose", False), ("fc", "invalid")],
)
def test_invalid_device_fields_are_explicit_errors(field: str, value: object) -> None:
    """Reject invalid response types without including field values in errors."""
    with pytest.raises(OCEAApiError, match="Invalid"):
        OCEAMeter.from_api(
            {"id": "pds-1"},
            {
                "id": "device-1",
                "pdsId": "pds-1",
                "numeroSerie": "SERIAL-1",
                field: value,
            },
        )


def test_invalid_pds_factor_is_an_explicit_error() -> None:
    with pytest.raises(OCEAApiError, match="Invalid meter field: fce"):
        OCEAPds.from_api({"id": "pds-1", "fce": True})


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2025-01-01T00:00:00Z", None, OccupationStatus.CURRENT),
        ("2027-01-01T01:00:00+01:00", None, OccupationStatus.FUTURE),
        ("2024-01-01T00:00:00Z", "2025-01-01T00:00:00Z", OccupationStatus.ENDED),
        ("2024-01-01T00:00:00Z", "2027-01-01T00:00:00Z", OccupationStatus.CURRENT),
        ("2026-01-01T00:00:00Z", None, OccupationStatus.UNKNOWN),
        ("2024-01-01T00:00:00Z", "2026-01-01T00:00:00Z", OccupationStatus.UNKNOWN),
        ("2027-01-01T00:00:00Z", "2025-01-01T00:00:00Z", OccupationStatus.UNKNOWN),
        ("2024-01-01", None, OccupationStatus.UNKNOWN),
        ("not-a-date", None, OccupationStatus.UNKNOWN),
        ("2024-01-01T00:00:00Z", "bad", OccupationStatus.UNKNOWN),
        (None, None, OccupationStatus.UNKNOWN),
    ],
)
def test_occupation_status(start: object, end: object, expected: OccupationStatus) -> None:
    occupation = OCEAOccupation.from_api({"dateDebut": start, "dateFin": end})
    assert occupation.status(datetime(2026, 1, 1, tzinfo=timezone.utc)) == expected


def test_occupation_preserves_offset_and_compares_instants() -> None:
    """Keep the original calendar day while comparing aware instants."""
    occupation = OCEAOccupation.from_api({
        "dateDebut": "2026-01-01T00:00:00+01:00",
        "dateFin": "2026-01-02T00:00:00+01:00",
    })
    assert occupation.start is not None
    assert occupation.start.date() == date(2026, 1, 1)
    assert occupation.start.utcoffset() == timedelta(hours=1)
    assert occupation.status(datetime(2025, 12, 31, 22, 59, tzinfo=timezone.utc)) is (
        OccupationStatus.FUTURE
    )
    assert occupation.status(datetime(2025, 12, 31, 23, tzinfo=timezone.utc)) is (
        OccupationStatus.UNKNOWN
    )
    assert occupation.status(datetime(2026, 1, 1, 0, tzinfo=timezone.utc)) is (
        OccupationStatus.CURRENT
    )
    assert occupation.status(datetime(2026, 1, 1, 23, 1, tzinfo=timezone.utc)) is (
        OccupationStatus.ENDED
    )


def test_occupation_missing_end_is_unknown() -> None:
    occupation = OCEAOccupation.from_api({"dateDebut": "2024-01-01T00:00:00Z"})
    assert occupation.status(datetime(2026, 1, 1, tzinfo=timezone.utc)) is OccupationStatus.UNKNOWN


def test_used_resource_uuid_v4_values_are_preserved() -> None:
    resident_id = "7bb10000-0000-4000-8000-000000000001"
    dwelling_id = "b6c10000-0000-4000-8000-000000000002"

    resident = OCEAResident.from_api({
        "resident": {"id": resident_id, "prenom": "Synthetic"},
        "occupations": [{
            "residentId": resident_id,
            "logementId": dwelling_id,
            "dateDebut": "2024-01-01T00:00:00Z",
        }],
    })
    pds = OCEAPds.from_api({
        "id": "ID-796",
        "fluide": "EauFroide",
    })

    assert resident.id == resident_id
    assert resident.dwellings[0].id == dwelling_id
    assert pds.id == "ID-796"


@pytest.mark.parametrize(
    "identifier",
    [
        "11111111-1111-1111-8111-111111111111",
        "77777777-7777-7777-8777-777777777777",
        "44444444-4444-4444-8444-444444444444",
        "opaque-id",
    ],
)
def test_technical_resource_identifiers_preserve_non_v4_and_opaque_values(
    identifier: str,
) -> None:
    """PDS identifiers remain opaque strings when matching device responses."""
    meter = OCEAMeter.from_api(
        {"id": identifier},
        {
            "id": "device-opaque",
            "pdsId": identifier,
            "numeroSerie": "SERIAL-1",
        },
    )
    assert meter.pds.id == identifier
    assert meter.device_id == "device-opaque"


def test_unused_resource_identifiers_do_not_reject_usable_data() -> None:
    """Unconsumed metadata cannot invalidate otherwise usable dates or addresses."""
    occupation = OCEAOccupation.from_api({
        "residentId": [], "dateDebut": "2024-01-01T00:00:00Z", "dateFin": None,
    })
    assert occupation.status(datetime(2026, 1, 1, tzinfo=timezone.utc)) is OccupationStatus.CURRENT
    details = OCEADwellingDetails.from_api({"local": {"id": "local", "adresse": {"ville": "Example"}}})
    assert details.address == OCEAAddress(city="Example")


@pytest.mark.parametrize(
    ("identifier", "expected"),
    [
        ("11111111-1111-1111-8111-111111111111", "11111111-1111-1111-8111-111111111111"),
        ("77777777-7777-7777-8777-777777777777", "77777777-7777-7777-8777-777777777777"),
        ("opaque-id", "opaque-id"),
        ("  opaque-id  ", "opaque-id"),
        ("  AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA  ",
         "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"),
        ("AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA", "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"),
        ("AAAAAAAAAAAA4AAA8AAAAAAAAAAAAAAA", "AAAAAAAAAAAA4AAA8AAAAAAAAAAAAAAA"),
    ],
)
def test_resident_identity_accepts_nonempty_identifiers(identifier: str, expected: str) -> None:
    """Keep nonempty identifiers without interpreting their format."""
    resident = OCEAResident.from_api({"resident": {"id": identifier}})
    assert resident.id == expected


@pytest.mark.parametrize("resident", [{}, {"id": None}])
def test_missing_or_null_resident_identity_cannot_identify_account(
    resident: dict[str, object],
) -> None:
    with pytest.raises(OCEAResidentIdentityError):
        OCEAResident.from_api({"resident": resident})


@pytest.mark.parametrize("value", [None, "", "   ", 42, True, []])
def test_required_identifiers_are_rejected(value: object) -> None:
    """Missing or invalid identity values cannot reach entity construction."""
    with pytest.raises(OCEAResidentIdentityError):
        OCEAResident.from_api({"resident": {"id": value}})
    with pytest.raises(OCEAResidentIdentityError):
        OCEAResident(name="", dwellings=(), id=value)  # type: ignore[arg-type]
    resident = OCEAResident.from_api({
        "resident": {"id": "resident"}, "occupations": [{"logementId": value}]
    })
    assert not resident.dwellings
    with pytest.raises(OCEAApiError):
        OCEADwellingDetails.from_api({"local": {"id": value, "adresse": {}}})
    with pytest.raises(OCEAApiError):
        OCEAPdsData.from_api({"id": value})
    with pytest.raises(OCEAApiError):
        OCEADeviceData.from_api({
            "id": "device-1", "pdsId": value, "numeroSerie": "SERIAL-1"
        })
    with pytest.raises(OCEAApiError):
        OCEAPds.from_api({"id": value})


def test_absent_required_identifiers_and_direct_entity_models_fail() -> None:
    with pytest.raises(OCEAResidentIdentityError):
        OCEAResident.from_api({})
    assert not OCEAResident.from_api(
        {"resident": {"id": "resident"}, "occupations": [{}]}
    ).dwellings
    with pytest.raises(OCEAApiError):
        OCEADwellingDetails.from_api({"local": {"adresse": {}}})
    with pytest.raises(OCEAApiError):
        OCEAPds.from_api({})
    with pytest.raises(OCEAApiError):
        OCEADwellingReference(id="", occupations=())
    with pytest.raises(OCEAApiError):
        OCEAPds(id="", fluid="EauFroide")


def test_non_uuid_business_identifiers_are_accepted() -> None:
    resident = OCEAResident.from_api({
        "resident": {"id": "resident-opaque"},
        "occupations": [{"logementId": "dwelling-opaque"}],
    })
    details = OCEADwellingDetails.from_api({
        "local": {"id": "dwelling-opaque", "adresse": {}}
    })
    pds = OCEAPdsData.from_api({"id": "ID-796"})
    device = OCEADeviceData.from_api({
        "id": "device-796", "pdsId": "ID-796", "numeroSerie": "SERIAL-796"
    })
    assert resident.id == "resident-opaque"
    assert resident.dwellings[0].id == details.id == "dwelling-opaque"
    assert pds.as_meter(device).identifier == device.pds_id == "ID-796"


def test_business_identifiers_are_trimmed_consistently() -> None:
    resident = OCEAResident.from_api({
        "resident": {"id": " Resident-X "},
        "occupations": [{"logementId": " OCEADwelling-X "}],
    })
    details = OCEADwellingDetails.from_api({
        "local": {"id": " OCEADwelling-X ", "adresse": {}}
    })
    pds = OCEAPdsData.from_api({"id": " PDS-X "})
    device = OCEADeviceData.from_api({
        "id": " device-x ", "pdsId": " PDS-X ", "numeroSerie": "SERIAL-X"
    })
    assert resident.id == "Resident-X"
    assert resident.dwellings[0].id == details.id == "OCEADwelling-X"
    assert pds.as_meter(device).identifier == "PDS-X"
    assert device.device_id == " device-x "


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        (OCEAAddress(), ""),
        (OCEAAddress(city="  Paris  "), "Paris"),
        (OCEAAddress(postal_code=" 75000 ", city=" Paris "), "75000 Paris"),
        (
            OCEAAddress(
                street_number=" 12  rue Exemple ", complement=" Bâtiment A ",
                postal_code="75000", city="Paris", country="France",
            ),
            "12 rue Exemple, Bâtiment A, 75000 Paris, France",
        ),
        (OCEAAddress(street_number=" ", complement="", country=" France "), "France"),
    ],
)
def test_address_display_name(address: OCEAAddress, expected: str) -> None:
    assert address.display_name == expected


def test_dwelling_merges_reference_and_details() -> None:
    occupation = OCEAOccupation.from_api({"dateDebut": "2020-01-01T00:00:00Z", "dateFin": None})
    details = OCEADwellingDetails.from_api({
        "local": {
            "id": "local",
            "adresse": {"numeroRue": "12 rue Exemple", "ville": "Paris"},
            "batiment": "B",
            "etage": "02",
            "numeroPorte": "A1",
        }
    })
    dwelling = OCEADwelling.from_sources(
        OCEADwellingReference("local", (occupation,)), details,
    )
    assert dwelling == OCEADwelling(
        "local", OCEAAddress(street_number="12 rue Exemple", city="Paris"), (occupation,),
        building="B", floor="02", door_number="A1",
    )


@pytest.mark.parametrize("key", ["batiment", "etage", "numeroPorte"])
@pytest.mark.parametrize("value", [None, 1, True, [], {}])
def test_dwelling_location_ignores_invalid_optional_values(key: str, value: object) -> None:
    details = OCEADwellingDetails.from_api({
        "local": {"id": "local", "adresse": {}, key: value}
    })
    assert (details.building, details.floor, details.door_number) == (None, None, None)


def test_dwelling_location_preserves_empty_and_missing_values() -> None:
    reference = OCEADwellingReference("local", ())
    details = OCEADwellingDetails.from_api({
        "local": {"id": "local", "adresse": {}, "batiment": ""}
    })
    dwelling = OCEADwelling.from_sources(reference, details)
    assert (dwelling.building, dwelling.floor, dwelling.door_number) == ("", None, None)


def test_dwelling_rejects_mismatch_and_invalid_values() -> None:
    with pytest.raises(OCEAApiError):
        OCEADwelling.from_sources(
            OCEADwellingReference("a", ()), OCEADwellingDetails("b", OCEAAddress())
        )
    with pytest.raises(OCEAApiError):
        OCEADwelling(" ", OCEAAddress(), ())
    with pytest.raises(OCEAApiError):
        OCEADwelling("local", None, ())  # type: ignore[arg-type]


@pytest.mark.parametrize("local_id", ["", "  ", None, 12])
def test_dwelling_requires_a_valid_identifier(local_id: object) -> None:
    with pytest.raises(OCEAApiError):
        OCEADwelling(local_id, OCEAAddress(), ())  # type: ignore[arg-type]


def test_dwelling_accepts_any_nonempty_identifier_format() -> None:
    assert OCEADwelling(" not-a-uuid ", OCEAAddress(), ()).id == "not-a-uuid"


def test_dwellings_with_same_address_stay_distinct_in_local_id_map() -> None:
    address = OCEAAddress(street_number="12 rue Exemple", postal_code="75000", city="Paris")
    first, second = OCEADwelling("first", address, ()), OCEADwelling("second", address, ())
    known = {dwelling.id: dwelling for dwelling in (first, second)}

    assert first.address.display_name == second.address.display_name == "12 rue Exemple, 75000 Paris"
    assert known["second"] is second
    assert len(known) == 2


@pytest.mark.parametrize(
    "device",
    [
        {"id": "device-1"},
        {"id": "device-1", "pdsId": None, "numeroSerie": "SERIAL-1"},
        {"id": "device-1", "pdsId": "other", "numeroSerie": "SERIAL-1"},
    ],
)
def test_meter_rejects_missing_or_mismatched_device_pds(device: dict) -> None:
    with pytest.raises(OCEAApiError, match="PDS identifier"):
        OCEAMeter.from_api({"id": "ID-796"}, device)


def test_resident_deduplicates_and_does_not_infer_conflicting_statuses() -> None:
    resident = OCEAResident.from_api({
        "resident": {"id": "resident", "prenom": "Synthetic"},
        "occupations": [
            {"logementId": "one", "dateDebut": "2024-01-01T00:00:00Z", "dateFin": None},
            {"logementId": "one", "dateDebut": "2027-01-01T00:00:00Z", "dateFin": None},
        ],
    })
    assert len(resident.dwellings) == 1
    assert resident.dwellings[0].status(datetime(2026, 1, 1, tzinfo=timezone.utc)) is OccupationStatus.UNKNOWN


@pytest.mark.parametrize(
    "data",
    [
        {"resident": []},
        {"resident": {"prenom": 12}},
        {"occupations": {}},
    ],
)
def test_invalid_resident_fields_raise(data: dict[str, object]) -> None:
    with pytest.raises(OCEAApiError):
        OCEAResident.from_api({"resident": {"id": "resident"}, **data})


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"local": {"id": "local", "adresse": {}}}, OCEAAddress()),
        (
            {"local": {"id": "local", "adresse": {
                "numeroRue": "7",
                "complement": " Unit A ",
                "ville": "Example",
                "codePostal": "12345",
                "pays": "Country",
            }}},
            OCEAAddress(
                street_number="7",
                complement=" Unit A ",
                postal_code="12345",
                city="Example",
                country="Country",
            ),
        ),
    ],
)
def test_dwelling_address(data: dict[str, object], expected: OCEAAddress) -> None:
    assert OCEADwellingDetails.from_api(data) == OCEADwellingDetails(
        id="local", address=expected
    )


@pytest.mark.parametrize("key", ["numeroRue", "complement", "codePostal", "ville", "pays"])
@pytest.mark.parametrize("value", [None, 7, True, [], {}])
def test_dwelling_address_ignores_invalid_optional_fields(key: str, value: object) -> None:
    details = OCEADwellingDetails.from_api({
        "local": {"id": "local", "adresse": {key: value}}
    })
    assert details.address == OCEAAddress()


def test_unused_meter_metadata_is_ignored() -> None:
    pds = OCEAPds.from_api({"id": "ID-796", "fluide": "EauFroide", "code": 123})
    device = OCEADeviceData.from_api({
        "id": "device-796", "pdsId": "ID-796", "numeroSerie": "SERIAL-796"
    })
    meter = OCEAMeter.from_api(
        {"id": "ID-796", "fluide": "EauFroide", "code": {}},
        {
            "id": "device-796",
            "pdsId": "ID-796",
            "numeroSerie": "SERIAL-796",
        },
    )

    assert pds == OCEAPds(id="ID-796", fluid="EauFroide")
    assert device.pds_id == "ID-796"
    assert meter == OCEAMeter(
        pds=OCEAPds(id="ID-796", fluid="EauFroide"),
        device_id="device-796",
        serial_number="SERIAL-796",
    )


def test_invalid_occupations_do_not_hide_valid_dwellings() -> None:
    resident = OCEAResident.from_api({
        "resident": {"id": "resident"},
        "occupations": [None, {"logementId": ""}, {"logementId": "local"}],
    })
    assert [dwelling.id for dwelling in resident.dwellings] == ["local"]


@pytest.mark.parametrize(
    "data", [
        {}, {"local": {}}, {"local": {"id": "local", "adresse": None}},
        {"local": {"id": "local", "adresse": []}},
    ]
)
def test_invalid_dwelling_details_raise(data: dict[str, object]) -> None:
    with pytest.raises(OCEAApiError):
        OCEADwellingDetails.from_api(data)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"fluidesRestitues": []}, ()),
        (
            {"local": None, "fluidesRestitues": [
                {"fluide": "EauFroide"}, {"fluide": "Cetc"}, {"fluide": "Other"}
            ]},
            ("EauFroide", "Cetc", "Other"),
        ),
    ],
)
def test_dwelling_fluids(data: dict[str, object], expected: tuple[str, ...]) -> None:
    """Map all advertised fluids independently of the address."""
    assert OCEADwellingFluids.from_api(data).fluids == expected


@pytest.mark.parametrize(
    "data",
    [{}, {"fluidesRestitues": None}, {"fluidesRestitues": [None]},
     {"fluidesRestitues": [{}]}, {"fluidesRestitues": [{"fluide": None}]}],
)
def test_invalid_dwelling_fluids_raise(data: dict[str, object]) -> None:
    """Reject malformed discovery data instead of treating it as an empty list."""
    with pytest.raises(OCEAApiError, match="Invalid dwelling fluid"):
        OCEADwellingFluids.from_api(data)
