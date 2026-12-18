"""Tests for associating OCEA dwelling alerts with physical devices."""

import pytest

from custom_components.ocea_smart_building.binary_sensor import _alert_metadata
from custom_components.ocea_smart_building.ocea.alerts import (
    AlertMatchStatus,
    OCEAAlertDevice,
    build_alert_business_key,
    find_alert_device_candidate,
    find_alert_identity_collisions,
)
from custom_components.ocea_smart_building.ocea.models import (
    OCEADeviceData,
    OCEADwellingAlert,
)


def _device(
    local_id: str,
    pds_id: str,
    serial: str,
    *,
    device_id: str = "device-1",
    installation: str | None = None,
    fluid: str | None = None,
) -> OCEAAlertDevice:
    """Create a typed physical-device reference."""
    data: dict[str, object] = {
        "id": device_id,
        "pdsId": pds_id,
        "numeroSerie": serial,
    }
    if installation is not None:
        data["datePose"] = installation
    device = OCEADeviceData.from_api(data)
    return OCEAAlertDevice.from_device(local_id, device, fluid, "autre")


def test_unique_serial_selects_device_id_without_using_pds_identity() -> None:
    """A unique exact serial resolves to the OCEA device, not its PDS."""
    device = _device("dwelling-1", "pds-1", "serial-1", device_id="device-a")
    result = find_alert_device_candidate(
        OCEADwellingAlert("Fuite", "serial-1"), [device]
    )
    assert result.status is AlertMatchStatus.MATCHED
    assert result.device is device
    assert result.device.device_id == "device-a"
    assert result.device.pds_id == "pds-1"


@pytest.mark.parametrize(
    ("serial", "expected"),
    [
        (None, AlertMatchStatus.MISSING_SERIAL),
        ("", AlertMatchStatus.MISSING_SERIAL),
        (" ", AlertMatchStatus.MISSING_SERIAL),
        ("SERIAL-1", AlertMatchStatus.NOT_FOUND),
        (" serial-1", AlertMatchStatus.NOT_FOUND),
        ("serial-1 ", AlertMatchStatus.NOT_FOUND),
    ],
)
def test_missing_or_different_serial_is_not_matched(
    serial: str | None, expected: AlertMatchStatus
) -> None:
    """Do not normalize or guess a serial."""
    result = find_alert_device_candidate(
        OCEADwellingAlert("Fuite", serial),
        [_device("dwelling-1", "pds-1", "serial-1")],
    )
    assert result.status is expected
    assert result.device is None


def test_duplicate_serial_is_ambiguous_within_one_dwelling() -> None:
    """Do not choose between same-dwelling devices with duplicate serials."""
    devices = [
        _device("dwelling-1", "pds-1", "serial-1", device_id="device-a"),
        _device("dwelling-1", "pds-2", "serial-1", device_id="device-b"),
    ]
    result = find_alert_device_candidate(
        OCEADwellingAlert("Fuite", "serial-1"), devices
    )
    assert result.status is AlertMatchStatus.AMBIGUOUS


def test_devices_sharing_pds_remain_distinct_and_can_match_by_serial() -> None:
    """Two device IDs on one PDS remain separate candidates."""
    devices = [
        _device("dwelling-1", "pds-1", "serial-a", device_id="device-a"),
        _device("dwelling-1", "pds-1", "serial-b", device_id="device-b"),
    ]
    result = find_alert_device_candidate(
        OCEADwellingAlert("Fuite", "serial-b"), devices
    )
    assert result.status is AlertMatchStatus.MATCHED
    assert result.device is not None
    assert result.device.device_id == "device-b"
    assert result.device.pds_id == "pds-1"


def test_one_device_associated_with_multiple_pds_matches_once() -> None:
    devices = [
        _device("dwelling-1", "pds-1", "serial-1", device_id="shared-device"),
        _device("dwelling-1", "pds-2", "serial-1", device_id="shared-device"),
    ]
    result = find_alert_device_candidate(
        OCEADwellingAlert("Fuite", "serial-1"), devices
    )
    assert result.status is AlertMatchStatus.MATCHED
    assert result.device is devices[0]


@pytest.mark.parametrize(
    ("alert_fluid", "device_fluid"),
    [
        ("Inconnu", "EauFroide"),
        ("EauFroide", "Inconnu"),
    ],
)
def test_unknown_fluid_uses_exact_serial_match(
    alert_fluid: str, device_fluid: str
) -> None:
    result = find_alert_device_candidate(
        OCEADwellingAlert("Autre catégorie", "serial-1", alert_fluid),
        [_device("dwelling-1", "pds-1", "serial-1", fluid=device_fluid)],
    )
    assert result.status is AlertMatchStatus.MATCHED


def test_repeated_device_id_with_conflicting_metadata_is_ambiguous() -> None:
    devices = [
        _device("dwelling-1", "pds-1", "serial-1", device_id="shared-device"),
        _device("dwelling-1", "pds-2", "serial-2", device_id="shared-device"),
    ]
    result = find_alert_device_candidate(
        OCEADwellingAlert("Fuite", "serial-1"), devices
    )
    assert result.status is AlertMatchStatus.AMBIGUOUS


@pytest.mark.parametrize(
    ("fluid", "start", "installation", "expected"),
    [
        ("EauFroide", "2024-01-02", "2024-01-01", AlertMatchStatus.MATCHED),
        ("EauChaude", "2024-01-02", "2024-01-01", AlertMatchStatus.FLUID_CONFLICT),
        ("EauFroide", "2024-01-01", "2024-01-02", AlertMatchStatus.DATE_CONFLICT),
        ("EauFroide", "invalid", "2024-01-02", AlertMatchStatus.INVALID_DATE),
    ],
)
def test_known_contradictions_are_distinguished(
    fluid: str,
    start: str,
    installation: str,
    expected: AlertMatchStatus,
) -> None:
    """Identify fluid and date contradictions rather than returning an opaque None."""
    device = _device(
        "dwelling-1",
        "pds-1",
        "serial-1",
        installation=installation,
        fluid="EauFroide",
    )
    result = find_alert_device_candidate(
        OCEADwellingAlert("Fuite", "serial-1", fluid, start), [device]
    )
    assert result.status is expected


def test_alert_business_key_requires_complete_valid_components() -> None:
    alert = OCEADwellingAlert(
        "Fuite",
        " serial-1 ",
        start_date="2026-01-02T12:30:00+01:00",
    )
    key = build_alert_business_key(alert)
    assert key is not None
    assert key[1] == "serial-1"
    assert key[2] == "leak"
    assert build_alert_business_key(OCEADwellingAlert("Fuite", None)) is None


def test_alert_identity_collision_detection_does_not_merge_distinct_alerts() -> None:
    first = OCEADwellingAlert(
        "Fuite",
        "serial-1",
        start_date="2026-01-02T12:30:00+01:00",
        level="Deux",
    )
    second = OCEADwellingAlert(
        "Fuite",
        "serial-1",
        start_date="2026-01-02T12:30:00+01:00",
        level="Trois",
    )
    exact_duplicate = OCEADwellingAlert(
        "Fuite",
        "serial-1",
        start_date="2026-01-02T12:30:00+01:00",
        level="Deux",
    )
    duplicates, collisions = find_alert_identity_collisions(
        (first, exact_duplicate, second)
    )
    assert len(duplicates) == 1
    assert len(collisions) == 1


def test_alert_metadata_omits_duplicate_and_empty_values() -> None:
    alert = OCEADwellingAlert(
        "Fuite",
        "SERIAL-1",
        fluid="EauFroide",
        start_date="2026-01-02",
        end_date=None,
        level=" ",
        location="",
    )
    assert _alert_metadata(alert) == {"start_date": "2026-01-02"}
