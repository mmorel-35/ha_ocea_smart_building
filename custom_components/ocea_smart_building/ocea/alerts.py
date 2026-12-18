"""Conservative association of OCEA dwelling alerts to physical devices."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum

from .alert_categories import category_for_api_value
from .models import (
    OCEADeviceData,
    OCEADwellingAlert,
    parse_reading_date,
    resolve_device_suggested_area,
)

type OCEAAlertBusinessKey = tuple[str, str, str]


class OCEAAlertIdentityCollision(ValueError):
    """Raised when distinct alerts resolve to the same business identity."""


def normalize_alert_serial(value: str | None) -> str | None:
    """Normalize a serial for comparison without changing association behavior."""
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def normalize_alert_category(value: str | None) -> str | None:
    """Use the stable category key for comparison while preserving the raw label."""
    if value is None:
        return None
    normalized = category_for_api_value(value).key
    return normalized or None


def normalize_alert_date(value: date | datetime | None) -> str | None:
    """Normalize an alert date to an UTC ISO instant or an ISO calendar day."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return None


def build_alert_business_key(
    alert: OCEADwellingAlert,
) -> OCEAAlertBusinessKey | None:
    """Build the composite identity reserved for future alert history support."""
    start = normalize_alert_date(alert.start_date)
    serial = normalize_alert_serial(alert.serial_number)
    category = normalize_alert_category(alert.category)
    if start is None or serial is None or category is None:
        return None
    return (start, serial, category)


def find_alert_identity_collisions(
    alerts: Iterable[OCEADwellingAlert],
) -> tuple[tuple[OCEAAlertBusinessKey, ...], tuple[OCEAAlertBusinessKey, ...]]:
    """Return exact duplicate keys and keys shared by distinct alert metadata."""
    seen: dict[OCEAAlertBusinessKey, OCEADwellingAlert] = {}
    duplicates: set[OCEAAlertBusinessKey] = set()
    collisions: set[OCEAAlertBusinessKey] = set()
    for alert in alerts:
        key = build_alert_business_key(alert)
        if key is None:
            continue
        previous = seen.get(key)
        if previous is None:
            seen[key] = alert
        elif previous == alert:
            duplicates.add(key)
        else:
            collisions.add(key)
    return (tuple(sorted(duplicates)), tuple(sorted(collisions)))


def validate_alert_identity_collisions(
    alerts: Iterable[OCEADwellingAlert],
) -> None:
    """Reject distinct alerts that would share a future business identity."""
    _, collisions = find_alert_identity_collisions(alerts)
    if collisions:
        raise OCEAAlertIdentityCollision(
            "Distinct OCEA alerts share a business identity key"
        )


@dataclass(frozen=True, slots=True)
class OCEAAlertDevice:
    """A physical device, its PDS relationship, and matching metadata."""

    local_id: str
    device_id: str
    pds_id: str
    serial_number: str
    suggested_area: str
    fluid: str | None = None
    installation_date: str | None = None
    installation_date_valid: bool = True

    def __post_init__(self) -> None:
        """Keep physical devices' suggested areas nonempty."""
        object.__setattr__(
            self,
            "suggested_area",
            resolve_device_suggested_area((self.suggested_area,)),
        )

    def has_same_physical_metadata(self, other: OCEAAlertDevice) -> bool:
        """Check duplicate PDS records agree on one physical device."""
        return (
            self.device_id == other.device_id
            and self.serial_number == other.serial_number
            and self.fluid == other.fluid
            and self.installation_date == other.installation_date
            and self.installation_date_valid == other.installation_date_valid
        )

    @classmethod
    def from_device(
        cls,
        local_id: str,
        device: OCEADeviceData,
        fluid: str | None,
        suggested_area: str,
    ) -> OCEAAlertDevice:
        """Create an alert inventory item without exposing API dictionaries."""
        return cls(
            local_id=local_id,
            device_id=device.device_id,
            pds_id=device.pds_id,
            serial_number=device.serial_number,
            suggested_area=suggested_area,
            fluid=fluid,
            installation_date=device.installation_date,
            installation_date_valid=device.installation_date_valid,
        )


class AlertMatchStatus(StrEnum):
    """Reason an alert was or was not associated with a device."""

    MATCHED = "matched"
    MISSING_SERIAL = "missing_serial"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"
    FLUID_CONFLICT = "fluid_conflict"
    INVALID_DATE = "invalid_date"
    DATE_CONFLICT = "date_conflict"


@dataclass(frozen=True, slots=True)
class AlertDeviceMatch:
    """Explicit result of attempting an exact alert-to-device match."""

    status: AlertMatchStatus
    device: OCEAAlertDevice | None = None


def find_alert_device_candidate(
    alert: OCEADwellingAlert, devices: Iterable[OCEAAlertDevice]
) -> AlertDeviceMatch:
    """Find a unique exact-serial candidate, rejecting known contradictions."""
    serial_number = alert.serial_number
    if not serial_number or not serial_number.strip():
        return AlertDeviceMatch(AlertMatchStatus.MISSING_SERIAL)

    devices_by_id: dict[str, list[OCEAAlertDevice]] = {}
    for item in devices:
        devices_by_id.setdefault(item.device_id, []).append(item)

    matching_groups = [
        group
        for group in devices_by_id.values()
        if any(item.serial_number == serial_number for item in group)
    ]
    if not matching_groups:
        return AlertDeviceMatch(AlertMatchStatus.NOT_FOUND)
    if len(matching_groups) != 1:
        return AlertDeviceMatch(AlertMatchStatus.AMBIGUOUS)

    group = matching_groups[0]
    match = group[0]
    if any(not match.has_same_physical_metadata(item) for item in group[1:]):
        return AlertDeviceMatch(AlertMatchStatus.AMBIGUOUS)
    if (
        alert.fluid
        and match.fluid
        and alert.fluid != "Inconnu"
        and match.fluid != "Inconnu"
        and alert.fluid != match.fluid
    ):
        return AlertDeviceMatch(AlertMatchStatus.FLUID_CONFLICT)
    if alert.start_date_invalid:
        return AlertDeviceMatch(AlertMatchStatus.INVALID_DATE)
    if alert.start_date is not None and not match.installation_date_valid:
        return AlertDeviceMatch(AlertMatchStatus.INVALID_DATE)
    if alert.start_date is not None and match.installation_date:
        start = alert.start_date
        installation = parse_reading_date(match.installation_date)
        if start is None or installation is None:
            return AlertDeviceMatch(AlertMatchStatus.INVALID_DATE)
        start_day = start.date() if isinstance(start, datetime) else start
        installation_day = (
            installation.date() if isinstance(installation, datetime) else installation
        )
        if installation_day > start_day:
            return AlertDeviceMatch(AlertMatchStatus.DATE_CONFLICT)
    return AlertDeviceMatch(AlertMatchStatus.MATCHED, match)
