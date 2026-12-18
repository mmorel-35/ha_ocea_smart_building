"""Shared Home Assistant device helpers for OCEA Smart Building."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .ocea import OCEAMeter
from .ocea.exceptions import OCEADataError
from .ocea.models import resolve_device_suggested_area


def physical_device_info(
    device_id: str,
    serial_number: str,
    suggested_area: str | None,
) -> DeviceInfo:
    """Build the shared Home Assistant descriptor for a physical OCEA device."""
    if not isinstance(device_id, str) or not device_id.strip():
        raise OCEADataError("Invalid device identifier")
    if not isinstance(serial_number, str) or not serial_number.strip():
        raise OCEADataError("Invalid device serial number")

    return DeviceInfo(
        identifiers={(DOMAIN, device_id)},
        serial_number=serial_number,
        suggested_area=resolve_device_suggested_area((suggested_area,)),
        translation_key="meter",
        translation_placeholders={"serial_number": serial_number},
    )


def meter_device_info(meter: OCEAMeter) -> DeviceInfo | None:
    """Build a device descriptor only when this PDS has an associated device."""
    if meter.device_id is None:
        return None
    if meter.serial_number is None:
        raise OCEADataError("Invalid device serial number")
    return physical_device_info(
        meter.device_id,
        meter.serial_number,
        meter.device_suggested_area,
    )
