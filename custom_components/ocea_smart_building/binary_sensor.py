"""Binary sensors for OCEA Smart Building alerts and leak detection."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alert_coordinator import OCEADwellingAlertCoordinator
from .const import PDS_FLUID_METADATA
from .coordinator import OCEAConfigEntry, OCEADataUpdateCoordinator
from .devices import meter_device_info, physical_device_info
from .entity import (
    OCEAEntity,
    OCEAMeterEntity,
    meter_entity_unique_id,
)
from .ocea import OCEAMeter
from .ocea.alert_categories import (
    DEVICE_ALERT_CATEGORIES,
    OCEAAlertCategory,
    category_for_api_value,
)
from .ocea.alerts import (
    AlertMatchStatus,
    OCEAAlertDevice,
    find_alert_device_candidate,
)
from .ocea.models import OCEADwellingAlert

PARALLEL_UPDATES = 0

_UNCERTAIN_ALERT_MATCH_STATUSES = {
    AlertMatchStatus.NOT_FOUND,
    AlertMatchStatus.MISSING_SERIAL,
    AlertMatchStatus.AMBIGUOUS,
    AlertMatchStatus.FLUID_CONFLICT,
    AlertMatchStatus.INVALID_DATE,
    AlertMatchStatus.DATE_CONFLICT,
}


def _alert_date_metadata(value: object) -> str | None:
    """Expose a parsed OCEA date in its ISO representation only."""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return None


def _clean_optional_text(value: str | None) -> str | None:
    """Return usable text and omit None, empty strings and whitespace."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _alert_metadata(alert: OCEADwellingAlert) -> dict[str, object]:
    """Convert one OCEA alert to stable, JSON-safe entity attributes."""
    metadata: dict[str, object] = {}
    if start_date := _alert_date_metadata(alert.start_date):
        metadata["start_date"] = start_date
    if end_date := _alert_date_metadata(alert.end_date):
        metadata["end_date"] = end_date
    if level := _clean_optional_text(alert.level):
        metadata["level"] = level
    if alert.total_loss is not None:
        metadata["total_loss"] = float(alert.total_loss)
    if alert.average_flow is not None:
        metadata["average_flow"] = float(alert.average_flow)
    return metadata


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: OCEAConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up dwelling and device-scoped binary sensors."""
    runtime = config_entry.runtime_data
    for dwelling in runtime.dwellings.values():
        coordinator = dwelling.coordinator
        readings = coordinator.data.meters.values() if coordinator.data else ()
        leak_entities = [
            OCEALeakBinarySensor(coordinator, dwelling.local_id, reading.meter)
            for reading in readings
            if PDS_FLUID_METADATA[reading.meter.pds.fluid].supports_water_leak_sensors
        ]
        async_add_entities(leak_entities, config_subentry_id=dwelling.subentry_id)

        alert_entity_keys: set[tuple[str, str]] = set()
        alert_entities: list[BinarySensorEntity] = []
        if dwelling.alerts is not None:
            alert_entities.append(
                OCEADwellingAlertSensor(
                    dwelling.alerts,
                    dwelling.local_id,
                )
            )
            alert_entities.extend(
                _new_device_alert_entities(
                    dwelling.alerts,
                    dwelling.local_id,
                    coordinator.alert_devices,
                    lambda dwelling_coordinator=coordinator: dwelling_coordinator.alert_devices,
                    lambda dwelling_coordinator=coordinator: (
                        dwelling_coordinator.alert_inventory_complete
                    ),
                    alert_entity_keys,
                )
            )
            async_add_entities(alert_entities, config_subentry_id=dwelling.subentry_id)

        leak_meter_ids = {
            entity._meter.identifier for entity in leak_entities
        }

        @callback
        def _async_add_new_entities(
            dwelling_runtime=dwelling,
            dwelling_coordinator=coordinator,
            existing_meter_ids=leak_meter_ids,
            existing_entity_keys=alert_entity_keys,
        ) -> None:
            if dwelling_coordinator.data is None:
                return
            new_entities: list[BinarySensorEntity] = []
            if dwelling_runtime.alerts is not None:
                new_entities.extend(
                    _new_device_alert_entities(
                        dwelling_runtime.alerts,
                        dwelling_runtime.local_id,
                        dwelling_coordinator.alert_devices,
                        lambda: dwelling_coordinator.alert_devices,
                        lambda: dwelling_coordinator.alert_inventory_complete,
                        existing_entity_keys,
                    )
                )
            for reading in dwelling_coordinator.data.meters.values():
                meter = reading.meter
                if (
                    meter.identifier in existing_meter_ids
                    or not PDS_FLUID_METADATA[meter.pds.fluid].supports_water_leak_sensors
                ):
                    continue
                existing_meter_ids.add(meter.identifier)
                new_entities.append(
                    OCEALeakBinarySensor(
                        dwelling_coordinator, dwelling_runtime.local_id, meter
                    )
                )
            if new_entities:
                async_add_entities(
                    new_entities,
                    config_subentry_id=dwelling_runtime.subentry_id,
                )

        config_entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


def _new_device_alert_entities(
    alerts: OCEADwellingAlertCoordinator,
    local_id: str,
    devices: tuple[OCEAAlertDevice, ...],
    current_devices: Callable[[], tuple[OCEAAlertDevice, ...]],
    inventory_complete: Callable[[], bool],
    existing_entity_keys: set[tuple[str, str]],
) -> list[BinarySensorEntity]:
    """Create one stable alert entity per category for each physical device."""
    id_counts: dict[str, int] = {}
    for device in devices:
        id_counts[device.device_id] = id_counts.get(device.device_id, 0) + 1
    entities: list[BinarySensorEntity] = []
    for device in devices:
        device_id = device.device_id
        if id_counts[device_id] != 1:
            continue
        for category in DEVICE_ALERT_CATEGORIES:
            entity_key = (device_id, category.key)
            if entity_key in existing_entity_keys:
                continue
            existing_entity_keys.add(entity_key)
            entities.append(
                OCEADwellingDeviceAlertSensor(
                    alerts,
                    local_id,
                    device,
                    category,
                    current_devices,
                    inventory_complete,
                )
            )
    return entities


class OCEALeakBinarySensor(OCEAMeterEntity, BinarySensorEntity):
    """Represent whether OCEA estimates a leak for one PDS consumption feed."""

    _attr_translation_key = "fuite"
    _attr_device_class = BinarySensorDeviceClass.MOISTURE

    def __init__(
        self,
        coordinator: OCEADataUpdateCoordinator,
        local_id: str,
        meter: OCEAMeter,
    ) -> None:
        """Initialize a leak binary sensor."""
        super().__init__(coordinator, meter)
        self._attr_unique_id = meter_entity_unique_id(local_id, meter, "fuite_detectee")
        self._attr_device_info = meter_device_info(meter)

    @property
    def is_on(self) -> bool | None:
        """Return whether the meter reports an estimated leak."""
        reading = self._reading
        if reading is None or reading.estimated_leak is None:
            return None
        return reading.estimated_leak > 0


class OCEADwellingAlertSensor(
    OCEAEntity[OCEADwellingAlertCoordinator], BinarySensorEntity
):
    """Represent the complete dwelling alert feed."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "dwelling_alert"

    def __init__(
        self,
        coordinator: OCEADwellingAlertCoordinator,
        local_id: str,
    ) -> None:
        """Create a dwelling-scoped alert entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"dwelling_{local_id}_alert"

    @property
    def is_on(self) -> bool | None:
        """Report whether the successfully fetched dwelling feed has alerts."""
        alerts = self.coordinator.data
        return None if alerts is None else bool(alerts)

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Expose every active alert and its available OCEA metadata."""
        alerts = self.coordinator.data
        if alerts is None:
            return None
        exposed_alerts = [
            metadata
            for alert in alerts
            if (metadata := _alert_metadata(alert))
        ]
        return {"alerts": exposed_alerts} if exposed_alerts else None


class OCEADwellingDeviceAlertSensor(
    OCEAEntity[OCEADwellingAlertCoordinator], BinarySensorEntity
):
    """Represent one alert category associated with a physical device."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(
        self,
        coordinator: OCEADwellingAlertCoordinator,
        local_id: str,
        device: OCEAAlertDevice,
        category: OCEAAlertCategory,
        devices: Callable[[], tuple[OCEAAlertDevice, ...]],
        inventory_complete: Callable[[], bool],
    ) -> None:
        """Create a category entity with stable device and category identity."""
        super().__init__(coordinator)
        self._local_id = local_id
        self._device = device
        self._category = category
        self._devices = devices
        self._inventory_complete = inventory_complete
        device_id = device.device_id
        self._attr_unique_id = f"device_{device_id}_alert_{category.key}"
        self._attr_translation_key = f"device_{category.key}_alert"
        self._attr_device_info = physical_device_info(
            device_id,
            device.serial_number,
            device.suggested_area,
        )

    @property
    def _category_alerts(self) -> tuple[OCEADwellingAlert, ...] | None:
        """Return alerts belonging to this category, preserving raw labels."""
        alerts = self.coordinator.data
        if alerts is None:
            return None
        return tuple(
            alert
            for alert in alerts
            if category_for_api_value(alert.category).key == self._category.key
        )

    @property
    def is_on(self) -> bool | None:
        """Keep unresolved or partial alert associations unknown."""
        alerts = self._category_alerts
        if alerts is None:
            return None
        if not alerts:
            return False
        if not self._inventory_complete():
            return None

        matched = False
        unresolved = False
        for alert in alerts:
            match = find_alert_device_candidate(alert, self._devices())
            if match.status is AlertMatchStatus.MATCHED:
                candidate = match.device
                if (
                    candidate is not None
                    and candidate.local_id == self._local_id
                    and candidate.device_id == self._device.device_id
                ):
                    matched = True
            elif match.status in _UNCERTAIN_ALERT_MATCH_STATUSES:
                unresolved = True
        if unresolved:
            return None
        return bool(matched)

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Expose only alerts associated reliably with this physical device."""
        alerts = self._category_alerts
        if alerts is None:
            return None
        if not self._inventory_complete():
            return None
        relevant_alerts: list[OCEADwellingAlert] = []
        for alert in alerts:
            match = find_alert_device_candidate(alert, self._devices())
            candidate = match.device
            if (
                match.status is AlertMatchStatus.MATCHED
                and candidate is not None
                and candidate.local_id == self._local_id
                and candidate.device_id == self._device.device_id
            ):
                relevant_alerts.append(alert)
            elif match.status in _UNCERTAIN_ALERT_MATCH_STATUSES:
                return None
        exposed_alerts = [
            metadata
            for alert in relevant_alerts
            if (metadata := _alert_metadata(alert))
        ]
        return {"alerts": exposed_alerts} if exposed_alerts else None
