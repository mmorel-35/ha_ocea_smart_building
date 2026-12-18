"""DataUpdateCoordinator for OCEA Smart Building."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

from aiohttp import ClientError, ClientSession
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ALERTS_BETA,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PDS_FLUID_METADATA,
)
from .ocea import (
    OCEAApiClient,
    OCEAApiError,
    OCEAAuthError,
    OCEADataError,
    OCEADwelling,
    OCEAMeter,
    is_temporary_api_error,
)
from .ocea.alerts import OCEAAlertDevice
from .ocea.const import DEFAULT_DEVICE_AREA, OCEA_TIME_ZONE
from .ocea.models import (
    OCEAConsumptionDataItem,
    OCEAConsumptionRequest,
    OCEAConsumptionSeries,
    OCEADashboardData,
    OCEADeviceData,
    OCEADevicesRequest,
    OCEAUnclassifiedConsumptionData,
    OCEAWaterConsumptionData,
    resolve_device_suggested_area,
)

if TYPE_CHECKING:
    from .alert_coordinator import OCEADwellingAlertCoordinator
    from .history import OCEAHistoryManager


@dataclass(frozen=True, slots=True)
class OCEADailyConsumption:
    """One dated OCEA consumption value."""

    day: date
    value: Decimal
    consent: bool | None = None


@dataclass(frozen=True, slots=True)
class OCEAMeterReading:
    """Current-month consumption for one OCEA meter."""

    meter: OCEAMeter
    value: Decimal | None
    latest_date: date | datetime | None
    unit: str | None = None
    estimated_leak: Decimal | None = None
    consent: bool | None = None
    response_type: str | None = None
    daily_consumptions: tuple[OCEADailyConsumption, ...] | None = None
    fetch_succeeded: bool = True


@dataclass(frozen=True, slots=True)
class OCEAData:
    """Coordinator payload: dwelling totals and per-meter readings."""

    totals: dict[str, Decimal]
    meters: dict[str, OCEAMeterReading]


_LOGGER = logging.getLogger(__name__)


def consumption_day(value: date | datetime) -> date:
    """Return the OCEA calendar day for a date or timestamp."""
    return value.astimezone(OCEA_TIME_ZONE).date() if isinstance(value, datetime) else value


def daily_consumptions_from_series(
    response: OCEAConsumptionSeries,
) -> tuple[OCEADailyConsumption, ...] | None:
    """Convert complete typed readings to OCEA calendar days."""
    if not response.complete or "consommations" not in response.raw:
        return None
    readings: list[OCEADailyConsumption] = []
    for item in response.items:
        if item.date is None or item.value is None:
            return None
        day = consumption_day(item.date)
        readings.append(OCEADailyConsumption(day, item.value, item.consent))
    return tuple(readings)


def _current_month_payload(now: datetime) -> OCEAConsumptionRequest:
    """Build the daily consumption request for the current local month."""
    today = now.astimezone(OCEA_TIME_ZONE).date()
    return {
        "debut": f"{today.replace(day=1).isoformat()}T00:00:00.000Z",
        "fin": f"{today.isoformat()}T23:59:59.999Z",
        "granularity": "Day",
    }


def _build_meter_data(meter: OCEAMeter, response: OCEAConsumptionSeries) -> OCEAMeterReading:
    """Aggregate one PDS response while preserving its metadata."""
    total = Decimal(0)
    valid_items: list[tuple[date, OCEAConsumptionDataItem]] = []
    dated_items: list[tuple[date, OCEAConsumptionDataItem]] = []
    unknown_date = not response.complete
    for item in response.items:
        if item.date is None:
            unknown_date = True
            continue
        day = consumption_day(item.date)
        dated_items.append((day, item))
        if item.value is None:
            continue
        total += item.value
        valid_items.append((day, item))
    if len(valid_items) != len(response.items):
        _LOGGER.warning("Some meter readings were invalid; the consumption total may be incomplete")
    if (response.items or not response.complete) and not valid_items:
        return OCEAMeterReading(meter=meter, value=None, latest_date=None, unit=response.unit)

    latest_date: date | datetime | None = None
    latest_item: OCEAConsumptionDataItem | None = None
    if unknown_date:
        _LOGGER.warning("Some meter readings or dates are invalid; latest metadata is unavailable")
    elif dated_items:
        latest_day = max(day for day, _ in dated_items)
        candidates = [item for day, item in dated_items if day == latest_day]
        instants = [(item.date, item) for item in candidates if isinstance(item.date, datetime)]
        if instants and len(instants) != len(candidates):
            _LOGGER.warning("The latest meter reading date is ambiguous; metadata is unavailable")
            latest_date = latest_day
        elif instants:
            _, latest_item = max(
                enumerate(instants),
                key=lambda pair: (pair[1][0].astimezone(timezone.utc), pair[0]),
            )[1]
            latest_date = latest_item.date
        else:
            latest_item = candidates[-1]
            latest_date = latest_item.date
        if latest_item is not None and latest_item.value is None:
            _LOGGER.warning("The latest meter reading is invalid; metadata is unavailable")
            latest_item = None
    estimated_leak = (
        latest_item.estimated_leak
        if isinstance(latest_item, (OCEAWaterConsumptionData, OCEAUnclassifiedConsumptionData))
        else None
    )
    return OCEAMeterReading(
        meter=meter,
        value=total,
        latest_date=latest_date,
        unit=response.unit,
        estimated_leak=estimated_leak,
        consent=latest_item.consent if latest_item is not None else None,
        response_type=latest_item.response_type if latest_item is not None else None,
        daily_consumptions=daily_consumptions_from_series(response),
    )


def _as_update_error(err: Exception) -> Exception:
    """Translate a client error into the matching coordinator exception."""
    if isinstance(err, OCEAAuthError):
        return ConfigEntryAuthFailed(f"Authentication failed: {err}")
    if isinstance(err, OCEADataError):
        return ConfigEntryError(f"Invalid OCEA dwelling data: {err}")
    if isinstance(err, OCEAApiError):
        if err.status == 401:
            return ConfigEntryAuthFailed("OCEA account authentication failed")
        if not is_temporary_api_error(err):
            return ConfigEntryError(f"OCEA dwelling request failed: HTTP {err.status}")
        return UpdateFailed(f"Error fetching data: {err}")
    if isinstance(err, (ClientError, TimeoutError)):
        return UpdateFailed("Error connecting to OCEA")
    return UpdateFailed("Unexpected error fetching data")


class OCEADataUpdateCoordinator(DataUpdateCoordinator[OCEAData]):
    """Manage fetching OCEA consumption data."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: OCEAApiClient,
        config_entry: OCEAConfigEntry,
        dwelling: OCEADwelling,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=config_entry,
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        self.client = client
        self.dwelling = dwelling
        self._meters: dict[str, OCEAMeter] = {}
        self.alert_devices: tuple[OCEAAlertDevice, ...] = ()
        self.alert_inventory_complete = False
        self._has_inventory_snapshot = False
        self._skip_next_inventory_refresh = False
        self._discovery_complete = False
        self._unavailable_meters: set[str] = set()

    @property
    def local_id(self) -> str:
        """Return the dwelling's OCEA identifier."""
        return self.dwelling.id

    async def _async_setup(self) -> None:
        """Discover supported dwelling meters once, before the first refresh."""
        try:
            self._meters = await self._discover_meters()
            self._has_inventory_snapshot = True
            self._skip_next_inventory_refresh = True
        except Exception as err:
            raise _as_update_error(err) from err

    async def _async_update_data(self) -> OCEAData:
        """Fetch data from the OCEA API."""
        _LOGGER.debug("OCEA coordinator: starting data fetch")
        try:
            if self._skip_next_inventory_refresh:
                self._skip_next_inventory_refresh = False
            else:
                await self._async_refresh_inventory()
            raw_data = await self.client.get_consumptions(self.local_id)
            payload = _current_month_payload(dt_util.now())
            meters = await self._fetch_readings(payload)
        except Exception as err:
            raise _as_update_error(err) from err

        data = OCEAData(totals=self._aggregate_totals(raw_data), meters=meters)
        _LOGGER.debug(
            "OCEA consumption data updated: %d aggregate values, %d individual meters",
            len(data.totals),
            len(data.meters),
        )
        return data

    async def _async_refresh_inventory(self) -> None:
        """Refresh inventory without replacing the last complete snapshot on failure."""
        previous_meters = self._meters
        previous_alert_devices = self.alert_devices
        previous_alert_complete = self.alert_inventory_complete
        try:
            meters = await self._discover_meters()
        except OCEAAuthError:
            raise
        except OCEADataError:
            _LOGGER.warning("Unable to refresh the OCEA device inventory")
            self.alert_devices = previous_alert_devices
            self.alert_inventory_complete = previous_alert_complete
            return
        except OCEAApiError as err:
            if err.status == 401:
                raise OCEAAuthError("OCEA account authentication failed") from err
            _LOGGER.warning("Unable to refresh the OCEA device inventory")
            self.alert_devices = previous_alert_devices
            self.alert_inventory_complete = previous_alert_complete
            return
        except (ClientError, TimeoutError):
            _LOGGER.warning("Unable to refresh the OCEA device inventory")
            self.alert_devices = previous_alert_devices
            self.alert_inventory_complete = previous_alert_complete
            return

        if self._discovery_complete or not self._has_inventory_snapshot:
            self._meters = meters
            self._has_inventory_snapshot = True
        else:
            self._meters = previous_meters
            self.alert_devices = previous_alert_devices
            self.alert_inventory_complete = previous_alert_complete
            _LOGGER.warning("OCEA device inventory is incomplete; keeping the last valid inventory")
            return

        if (
            self.config_entry.options.get(CONF_ALERTS_BETA, False)
            and not self.alert_inventory_complete
            and previous_alert_devices
        ):
            self.alert_devices = previous_alert_devices
            self.alert_inventory_complete = previous_alert_complete

    async def _discover_meters(self) -> dict[str, OCEAMeter]:
        """Discover the configured dwelling's supported meters."""
        all_pds = await self.client.get_pds(self.local_id)
        pds_response_complete = getattr(all_pds, "complete", True)
        pds_by_id = {item.id: item for item in all_pds}
        pds_data = [
            item for item in all_pds if item.fluid is not None and item.fluid in PDS_FLUID_METADATA
        ]
        alert_enabled = self.config_entry.options.get(CONF_ALERTS_BETA, False)
        payload: OCEADevicesRequest = {"pdsIds": [item.id for item in pds_data]}
        appareils = await self.client.get_appareils(payload) if pds_data else []
        identity_devices = appareils
        primary_complete = getattr(appareils, "complete", True)
        discovery_complete = pds_response_complete and primary_complete
        if alert_enabled:
            additional_pds = [item.id for item in all_pds if item not in pds_data]
            additional_devices = []
            complete = pds_response_complete and primary_complete
            if additional_pds:
                try:
                    additional_devices = await self.client.get_appareils(
                        {"pdsIds": additional_pds}
                    )
                    complete = (
                        complete and getattr(additional_devices, "complete", True)
                    )
                except OCEAAuthError:
                    raise
                except OCEADataError:
                    _LOGGER.warning("Unable to load additional devices for OCEA alerts")
                    complete = False
                except OCEAApiError as err:
                    if err.status == 401:
                        raise OCEAAuthError("OCEA account authentication failed") from err
                    _LOGGER.warning("Unable to load additional devices for OCEA alerts")
                    complete = False
                except (ClientError, TimeoutError):
                    _LOGGER.warning("Unable to load additional devices for OCEA alerts")
                    complete = False
            fluids = {item.id: item.fluid for item in all_pds}
            alert_devices = [*appareils, *additional_devices]
            identity_devices = alert_devices
        device_locations: dict[str, list[str | None]] = {}
        for device in identity_devices:
            pds = pds_by_id.get(device.pds_id)
            device_locations.setdefault(device.device_id, []).append(
                pds.location if pds is not None else None
            )
        suggested_areas = {
            device_id: resolve_device_suggested_area(locations)
            for device_id, locations in device_locations.items()
        }
        if alert_enabled:
            alert_device_records = tuple(
                OCEAAlertDevice.from_device(
                    self.local_id,
                    device,
                    fluids.get(device.pds_id),
                    suggested_areas.get(device.device_id, DEFAULT_DEVICE_AREA),
                )
                for device in alert_devices
            )
            alert_devices_by_id: dict[str, OCEAAlertDevice] = {}
            conflicting_alert_device_ids: set[str] = set()
            for device in alert_device_records:
                known_device = alert_devices_by_id.setdefault(device.device_id, device)
                if not known_device.has_same_physical_metadata(device):
                    conflicting_alert_device_ids.add(device.device_id)
            self.alert_devices = tuple(
                device
                for device_id, device in alert_devices_by_id.items()
                if device_id not in conflicting_alert_device_ids
            )
            self.alert_inventory_complete = (
                complete
                and not conflicting_alert_device_ids
                and len({
                    (device.pds_id, device.device_id)
                    for device in alert_device_records
                }) == len(alert_device_records)
                and all(item.installation_date_valid for item in alert_device_records)
                and all(item.pds_id in fluids for item in alert_device_records)
            )
        appareils_by_pds: dict[str, list[OCEADeviceData]] = {}
        device_id_counts: dict[tuple[str, str], int] = {}
        device_identity: dict[str, tuple[str, str, bool]] = {}
        conflicting_device_ids: set[str] = set()
        for device in appareils:
            appareils_by_pds.setdefault(device.pds_id, []).append(device)
        for device in identity_devices:
            link = (device.pds_id, device.device_id)
            device_id_counts[link] = (
                device_id_counts.get(link, 0) + 1
            )
            metadata = (
                device.serial_number,
                device.installation_date,
                device.installation_date_valid,
            )
            known_metadata = device_identity.setdefault(device.device_id, metadata)
            if known_metadata != metadata:
                conflicting_device_ids.add(device.device_id)
                discovery_complete = False
        meters = {}
        for item in pds_data:
            try:
                meter = item.as_meter(None)
            except OCEADataError:
                _LOGGER.warning("Ignoring an invalid OCEA measurement point")
                discovery_complete = False
                continue
            devices_for_pds = appareils_by_pds.get(item.id, [])
            if len(devices_for_pds) == 1:
                device = devices_for_pds[0]
                if (
                    device.device_id not in conflicting_device_ids
                    and device_id_counts[(device.pds_id, device.device_id)] == 1
                ):
                    try:
                        meter = item.as_meter(device)
                    except OCEADataError:
                        _LOGGER.warning("Ignoring invalid OCEA device metadata")
                        discovery_complete = False
                else:
                    discovery_complete = False
            elif len(devices_for_pds) > 1:
                discovery_complete = False
            if meter.device_id is not None:
                meter = replace(
                    meter,
                    device_suggested_area=suggested_areas.get(
                        meter.device_id, DEFAULT_DEVICE_AREA
                    ),
                )
            meters[item.id] = meter
        self._discovery_complete = discovery_complete
        return meters

    async def _fetch_readings(self, payload: OCEAConsumptionRequest) -> dict[str, OCEAMeterReading]:
        """Fetch current-month consumption for each meter."""
        readings = {
            pds_id: OCEAMeterReading(
                meter=meter, value=None, latest_date=None, fetch_succeeded=False
            )
            for pds_id, meter in self._meters.items()
        }
        for pds_id, meter in self._meters.items():
            try:
                response = await self.client.get_pds_consumption(self.local_id, pds_id, payload)
                readings[pds_id] = _build_meter_data(meter, response)
            except OCEAAuthError:
                raise
            except OCEAApiError as err:
                if err.status == 401:
                    raise OCEAAuthError("OCEA account authentication failed") from err
                continue
            except (ClientError, TimeoutError):
                continue
        unavailable = {
            pds_id for pds_id, reading in readings.items() if not reading.fetch_succeeded
        }
        newly_unavailable = unavailable - self._unavailable_meters
        recovered = self._unavailable_meters - unavailable
        if newly_unavailable:
            _LOGGER.info("%d OCEA meter(s) became unavailable", len(newly_unavailable))
        if recovered:
            _LOGGER.info("%d OCEA meter(s) became available again", len(recovered))
        self._unavailable_meters = unavailable
        return readings

    @staticmethod
    def _aggregate_totals(raw_data: list[OCEADashboardData]) -> dict[str, Decimal]:
        """Map the dwelling's dashboard consumption entries to sensor keys."""
        totals: dict[str, Decimal] = {}
        for item in raw_data:
            fluid_metadata = PDS_FLUID_METADATA.get(item.fluid)
            if fluid_metadata is None:
                _LOGGER.warning("Ignoring unsupported dashboard fluid")
                continue
            if item.value is None:
                _LOGGER.warning("Ignoring invalid dashboard consumption value")
                continue
            totals[fluid_metadata.dashboard_sensor_key] = item.value
        return totals


@dataclass(slots=True)
class OCEADwellingRuntime:
    """Runtime resources owned by one dwelling subentry."""

    subentry_id: str
    dwelling: OCEADwelling
    coordinator: OCEADataUpdateCoordinator
    history: OCEAHistoryManager
    alerts: OCEADwellingAlertCoordinator | None = None

    @property
    def local_id(self) -> str:
        """Return the dwelling's OCEA identifier."""
        return self.dwelling.id


@dataclass(slots=True)
class OCEAAccountRuntime:
    """Shared account resources and independently managed dwellings."""

    session: ClientSession
    client: OCEAApiClient
    dwellings: dict[str, OCEADwellingRuntime]
    # Dwellings resolved from the API, keyed by local_id; runtimes are keyed by subentry_id.
    known_dwellings: dict[str, OCEADwelling]


OCEAConfigEntry = ConfigEntry[OCEAAccountRuntime]
