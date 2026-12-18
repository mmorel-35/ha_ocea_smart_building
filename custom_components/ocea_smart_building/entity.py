"""Shared entity helpers for OCEA Smart Building."""

from __future__ import annotations

from typing import TypeVar

from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from .const import DOMAIN
from .coordinator import OCEADataUpdateCoordinator, OCEAMeterReading
from .ocea import OCEAMeter


def meter_entity_unique_id(local_id: str, meter: OCEAMeter, key: str) -> str:
    """Build the established PDS-scoped unique ID for a meter entity."""
    return f"{DOMAIN}_{local_id}_{meter.identifier}_{key}"


_CoordinatorT = TypeVar("_CoordinatorT", bound=DataUpdateCoordinator)


class OCEAEntity(CoordinatorEntity[_CoordinatorT]):
    """Base class for OCEA coordinator entities."""

    _attr_has_entity_name = True


class OCEAMeterEntity(OCEAEntity[OCEADataUpdateCoordinator]):
    """Base entity for a single meter."""

    def __init__(self, coordinator: OCEADataUpdateCoordinator, meter: OCEAMeter) -> None:
        """Associate the entity with its meter."""
        super().__init__(coordinator)
        self._meter = meter

    @property
    def _reading(self) -> OCEAMeterReading | None:
        """Return the current reading for this meter."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.meters.get(self._meter.identifier)

    @property
    def available(self) -> bool:
        """Return whether the meter's data could be fetched."""
        reading = self._reading
        return super().available and reading is not None and reading.fetch_succeeded
