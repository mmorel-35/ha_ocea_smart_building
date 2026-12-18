"""Tests for integration setup lifecycle."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import MappingProxyType
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.recorder.statistics import (
    StatisticMeanType,
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntryState,
    ConfigSubentry,
)
from homeassistant.const import (
    CONF_EMAIL,
    CONF_PASSWORD,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from yarl import URL

from custom_components.ocea_smart_building import (
    PLATFORMS,
    _async_reconcile_history_caches,
    _async_update_listener,
    async_migrate_entry,
    async_remove_entry,
    async_setup_entry,
)
from custom_components.ocea_smart_building.alert_coordinator import (
    OCEADwellingAlertCoordinator,
)
from custom_components.ocea_smart_building.const import (
    CONF_ALERTS_BETA,
    CONF_KNOWN_LOCAL_IDS,
    CONF_LOCAL_ID,
    DOMAIN,
    LEGACY_TRANSITION_KEY,
    SUBENTRY_TYPE_DWELLING,
)
from custom_components.ocea_smart_building.history import (
    history_storage_key,
    history_store,
)
from custom_components.ocea_smart_building.ocea import (
    OCEAAddress,
    OCEAApiClient,
    OCEAApiError,
    OCEAAuthError,
    OCEADataError,
    OCEADwellingDetails,
)
from custom_components.ocea_smart_building.ocea.client import OCEAValidatedItems
from custom_components.ocea_smart_building.ocea.models import (
    OCEAConsumptionSeries,
    OCEADashboardData,
    OCEADeviceData,
    OCEADwellingAlert,
    OCEADwellingReference,
    OCEAOccupation,
    OCEAPdsData,
    OCEAResident,
)
from custom_components.ocea_smart_building.presentation import format_dwelling_title
from custom_components.ocea_smart_building.system_health import system_health_info
from tests.dwelling_helpers import dwelling_details


def _resident_for(entry: MockConfigEntry) -> OCEAResident:
    """Provide references for the configured synthetic dwellings."""
    return OCEAResident(
        name="",
        dwellings=tuple(
            OCEADwellingReference(local_id, ())
            for subentry in entry.subentries.values()
            if isinstance((local_id := subentry.data.get(CONF_LOCAL_ID)), str)
            and local_id.strip()
        ),
        id="resident-id",
    )


def _account_entry(
    *,
    local_id: str = "local",
    email: str = "resident@example.com",
    password: str = "secret",
) -> MockConfigEntry:
    """Build a parent entry with one dwelling subentry."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="resident-id",
        data={CONF_EMAIL: email, CONF_PASSWORD: password},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Logement 1",
                "unique_id": local_id,
            }
        ],
    )


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_beta_alerts_are_isolated_and_match_the_meter(hass: HomeAssistant) -> None:
    """Track independent alert feeds and do not infer a healthy state on error."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [
        OCEAPdsData.from_api({
            "id": "pds", "fluide": "EauFroide", "emplacement": "Shared meter area",
        }),
        OCEAPdsData.from_api({
            "id": "pds-2", "fluide": "EauFroide", "emplacement": "Shared meter area",
        }),
    ]
    client.get_appareils.return_value = [
        OCEADeviceData.from_api({
            "id": "device-1", "pdsId": "pds", "numeroSerie": "synthetic-serial"
        }),
        OCEADeviceData.from_api({
            "id": "device-1", "pdsId": "pds-2", "numeroSerie": "synthetic-serial"
        }),
    ]
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({
        "unite": "m3",
        "consommations": [{
            "type": "ConsommationEauResponse",
            "date": "2026-09-15",
            "valeur": 1.0,
            "fuiteEstimee": 0.0,
        }],
    })
    client.get_current_dwelling_alerts.return_value = [
        OCEADwellingAlert(
            "Fuite",
            "synthetic-serial",
            fluid="EauFroide",
            start_date="2026-01-02T12:30:00+01:00",
            end_date="2026-01-03T12:30:00+01:00",
            level="Deux",
            location="Alert-only area",
            total_loss=Decimal("1.25"),
            average_flow=Decimal("0.50"),
        )
    ]
    proposed_area = ar.async_get(hass).async_get_or_create("Shared meter area")
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)

        def state(unique_id: str) -> str:
            entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id)
            assert entity_id is not None
            return hass.states.get(entity_id).state

        dwelling = next(iter(entry.runtime_data.dwellings.values()))
        assert dwelling.coordinator.update_interval == timedelta(hours=5)
        assert dwelling.alerts is not None
        assert dwelling.alerts.update_interval == timedelta(minutes=15)
        assert registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{DOMAIN}_{entry.entry_id}_threshold_alert"
        ) is None
        assert state("dwelling_local_alert") == "on"
        category_keys = (
            "leak",
            "unclipping",
            "threshold_exceeded",
            "residual",
            "other",
            "unknown",
        )
        for category_key in category_keys:
            assert state(f"device_device-1_alert_{category_key}") == (
                "on" if category_key == "leak" else "off"
            )
        assert registry.async_get_entity_id(
            "sensor", DOMAIN, "dwelling_local_alert_oldest_start"
        ) is None
        assert registry.async_get_entity_id(
            "sensor", DOMAIN, "device_device-1_alert_leak_oldest_start"
        ) is None
        dwelling_alert_entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "dwelling_local_alert"
        )
        assert dwelling_alert_entity_id is not None
        dwelling_attributes = hass.states.get(dwelling_alert_entity_id).attributes
        assert dwelling_attributes["alerts"][0] == {
            "start_date": "2026-01-02T12:30:00+01:00",
            "end_date": "2026-01-03T12:30:00+01:00",
            "level": "Deux",
            "total_loss": 1.25,
            "average_flow": 0.5,
        }
        assert registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "device_device-1_alert"
        ) is None
        device_alert_entity_id = registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            "device_device-1_alert_leak",
        )
        assert device_alert_entity_id is not None
        device_alert_entry = registry.async_get(device_alert_entity_id)
        assert device_alert_entry is not None
        assert device_alert_entry.translation_key == "device_leak_alert"
        registered_device = dr.async_get(hass).async_get(device_alert_entry.device_id)
        assert registered_device is not None
        assert registered_device.area_id == proposed_area.id
        assert registered_device.manufacturer is None
        assert registered_device.model is None
        assert registered_device.hw_version is None
        assert registered_device.sw_version is None
        assert registered_device.identifiers == {
            (DOMAIN, "device-1")
        }
        client.get_current_dwelling_alerts.return_value = [
            OCEADwellingAlert("Fuite", "synthetic-serial"),
            OCEADwellingAlert("Fuite", "synthetic-serial"),
            OCEADwellingAlert("Declipsage", "synthetic-serial"),
        ]
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert state("device_device-1_alert_leak") == "on"
        assert state("device_device-1_alert_unclipping") == "on"
        assert state("device_device-1_alert_other") == "off"
        client.get_current_dwelling_alerts.return_value = [
            OCEADwellingAlert("Autre catégorie", "synthetic-serial"),
            OCEADwellingAlert(None, "synthetic-serial"),
            OCEADwellingAlert("Fuite", "synthetic-serial"),
        ]
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert state("device_device-1_alert_leak") == "on"
        assert state("device_device-1_alert_unknown") == "on"
        unknown_alert_entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "device_device-1_alert_unknown"
        )
        assert unknown_alert_entity_id is not None
        dwelling_alert_entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "dwelling_local_alert"
        )
        assert dwelling_alert_entity_id is not None
        client.get_current_dwelling_alerts.return_value = [
            OCEADwellingAlert("Autre catégorie", "synthetic-serial"),
            OCEADwellingAlert(None, "synthetic-serial"),
        ]
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert state("device_device-1_alert_leak") == "off"
        assert state("device_device-1_alert_unknown") == "on"
        client.get_current_dwelling_alerts.return_value = [
            OCEADwellingAlert("Autre", "synthetic-serial")
        ]
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert state("device_device-1_alert_other") == "on"
        assert state("device_device-1_alert_unknown") == "off"
        client.get_current_dwelling_alerts.return_value = []
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        for category_key in category_keys:
            assert state(f"device_device-1_alert_{category_key}") == "off"
        client.get_current_dwelling_alerts.return_value = [
            OCEADwellingAlert("Fuite", "synthetic-serial")
        ]
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert state("dwelling_local_alert") == "on"
        assert state("device_device-1_alert_leak") == "on"
        for pds_id in ("pds", "pds-2"):
            meter_sensor_entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{DOMAIN}_local_{pds_id}_fuite"
            )
            assert meter_sensor_entity_id is not None
            meter_sensor_entry = registry.async_get(meter_sensor_entity_id)
            assert meter_sensor_entry is not None
            assert meter_sensor_entry.device_id == device_alert_entry.device_id
        assert len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1
        entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, "dwelling_local_alert")
        assert entity_id is not None
        assert registry.async_get(entity_id).device_id is None
        client.get_consumptions.side_effect = OCEAApiError(
            "temporarily unavailable", status=503
        )
        await dwelling.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert not dwelling.coordinator.last_update_success
        assert state("dwelling_local_alert") == "on"
        assert dwelling.alerts is not None and dwelling.alerts.last_update_success
        client.get_consumptions.side_effect = None
        await dwelling.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert dwelling.coordinator.last_update_success
        for error in (
            OCEAApiError("unavailable", status=503),
            OCEADataError("invalid or empty response"),
            TimeoutError(),
        ):
            client.get_current_dwelling_alerts.side_effect = error
            await dwelling.alerts.async_refresh()
            await hass.async_block_till_done()
            assert state("dwelling_local_alert") == STATE_UNAVAILABLE
            assert dwelling.coordinator.last_update_success
        client.get_current_dwelling_alerts.side_effect = None
        client.get_current_dwelling_alerts.return_value = [
            OCEADwellingAlert("Fuite", "unknown")
        ]
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert state("dwelling_local_alert") == "on"
        assert state("device_device-1_alert_leak") == STATE_UNKNOWN
        client.get_current_dwelling_alerts.return_value = []
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert state("dwelling_local_alert") == "off"
        assert state("device_device-1_alert_leak") == "off"
        area = ar.async_get(hass).async_get_or_create("User meter area")
        dr.async_get(hass).async_update_device(
            registered_device.id,
            name_by_user="Custom physical meter",
            area_id=area.id,
        )
        client.get_pds.return_value = [
            OCEAPdsData.from_api({
                "id": "pds", "fluide": "EauFroide", "emplacement": "Updated OCEA area",
            }),
            OCEAPdsData.from_api({
                "id": "pds-2", "fluide": "EauFroide", "emplacement": "Updated OCEA area",
            }),
        ]
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        reloaded_device = dr.async_get(hass).async_get(registered_device.id)
        assert reloaded_device is not None
        assert reloaded_device.name_by_user == "Custom physical meter"
        assert reloaded_device.area_id == area.id
        reloaded_dwelling = next(iter(entry.runtime_data.dwellings.values()))
        await reloaded_dwelling.coordinator.async_refresh()
        await hass.async_block_till_done()
        device_after_refresh = dr.async_get(hass).async_get(registered_device.id)
        assert device_after_refresh is not None
        assert device_after_refresh.area_id == area.id
        assert device_after_refresh.name_by_user == "Custom physical meter"
        assert len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not dwelling.coordinator._listeners
        assert not dwelling.alerts._listeners


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_alert_and_meter_entities_use_autre_for_conflicting_pds_areas(
    hass: HomeAssistant,
) -> None:
    """Use the same safe initial area for alerts and meters sharing a device."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [
        OCEAPdsData.from_api({
            "id": "pds-1",
            "fluide": "EauFroide",
            "emplacement": "Cuisine",
        }),
        OCEAPdsData.from_api({
            "id": "pds-2",
            "fluide": "EauFroide",
            "emplacement": "Salle de bain",
        }),
    ]
    client.get_appareils.return_value = [
        OCEADeviceData.from_api({
            "id": "shared-device",
            "pdsId": "pds-1",
            "numeroSerie": "shared-serial",
        }),
        OCEADeviceData.from_api({
            "id": "shared-device",
            "pdsId": "pds-2",
            "numeroSerie": "shared-serial",
        }),
    ]
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = []
    fallback_area = ar.async_get(hass).async_get_or_create("autre")
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        alert_entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "device_shared-device_alert_leak"
        )
        assert alert_entity_id is not None
        alert_entry = registry.async_get(alert_entity_id)
        assert alert_entry is not None and alert_entry.device_id is not None
        device = dr.async_get(hass).async_get(alert_entry.device_id)
        assert device is not None
        assert device.identifiers == {(DOMAIN, "shared-device")}
        assert device.area_id == fallback_area.id
        for pds_id in ("pds-1", "pds-2"):
            meter_entity_id = registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                f"{DOMAIN}_local_{pds_id}_fuite_detectee",
            )
            assert meter_entity_id is not None
            meter_entry = registry.async_get(meter_entity_id)
            assert meter_entry is not None
            assert meter_entry.device_id == device.id
        assert len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_new_meter_entities_are_added_without_reload(
    hass: HomeAssistant,
) -> None:
    """A later inventory refresh adds newly discovered meter entities."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    pds_inventory = [
        OCEAPdsData.from_api({"id": "pds-1", "fluide": "EauFroide"})
    ]
    client.get_pds.side_effect = lambda _local_id: list(pds_inventory)
    client.get_appareils.return_value = []
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        dwelling = next(iter(entry.runtime_data.dwellings.values()))
        registry = er.async_get(hass)
        assert registry.async_get_entity_id(
            "binary_sensor", DOMAIN,
            "ocea_smart_building_local_pds-1_fuite_detectee"
        ) is not None
        assert registry.async_get_entity_id(
            "binary_sensor", DOMAIN,
            "ocea_smart_building_local_pds-2_fuite_detectee"
        ) is None

        pds_inventory.append(
            OCEAPdsData.from_api({"id": "pds-2", "fluide": "EauFroide"})
        )
        await dwelling.coordinator.async_refresh()
        await hass.async_block_till_done()

        entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN,
            "ocea_smart_building_local_pds-2_fuite_detectee"
        )
        assert entity_id is not None
        assert registry.async_get(entity_id).config_subentry_id == dwelling.subentry_id
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_beta_alerts_load_after_initial_consumption_failure(
    hass: HomeAssistant,
) -> None:
    """A temporary consumption failure does not block independent alert feeds."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [
        OCEAPdsData.from_api({"id": "pds-1", "fluide": "EauFroide"})
    ]
    client.get_appareils.return_value = [
        OCEADeviceData.from_api(
            {
                "id": "device-1",
                "pdsId": "pds-1",
                "numeroSerie": "serial-1",
            }
        )
    ]
    consumption_unavailable = True

    async def get_consumptions(_local_id: str) -> list[OCEADashboardData]:
        if consumption_unavailable:
            raise OCEAApiError("temporarily unavailable", status=503)
        return []

    client.get_consumptions.side_effect = get_consumptions
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = [
        OCEADwellingAlert("Fuite", "serial-1")
    ]
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        dwelling = next(iter(entry.runtime_data.dwellings.values()))
        assert not dwelling.coordinator.last_update_success
        assert dwelling.alerts is not None and dwelling.alerts.last_update_success
        registry = er.async_get(hass)
        for unique_id in (
            "dwelling_local_alert",
            "device_device-1_alert_leak",
        ):
            entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id)
            assert entity_id is not None
            assert hass.states.get(entity_id).state == "on"

        consumption_unavailable = False
        await dwelling.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert dwelling.coordinator.last_update_success
        assert dwelling.alerts.last_update_success
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    "error",
    [OCEAAuthError("authentication failed"), OCEAApiError("unauthorized", status=401)],
)
async def test_dwelling_alert_coordinator_preserves_authentication_failures(
    hass: HomeAssistant,
    error: Exception,
) -> None:
    """Translate both auth mechanisms into Home Assistant's auth failure."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    client = AsyncMock(spec=OCEAApiClient)
    client.get_current_dwelling_alerts.side_effect = error
    coordinator = OCEADwellingAlertCoordinator(hass, entry, client, "local")
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_beta_keeps_existing_account_alert_without_polling_it(
    hass: HomeAssistant,
) -> None:
    """Keep an existing account entity while polling only dwelling alerts."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        options={CONF_ALERTS_BETA: True},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Synthetic",
                "unique_id": local_id,
            }
            for local_id in ("local-a", "local-b")
        ],
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    previous_alert = registry.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        f"{DOMAIN}_{entry.entry_id}_threshold_alert",
        config_entry=entry,
        translation_key="threshold_alert",
    )
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.side_effect = lambda local_id: [
        OCEAPdsData.from_api({"id": local_id, "fluide": "EauFroide"})
    ]
    client.get_appareils.side_effect = lambda payload: [
        OCEADeviceData.from_api({
            "id": f"device-{payload['pdsIds'][0]}",
            "pdsId": payload["pdsIds"][0],
            "numeroSerie": "same",
        })
    ]
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = [
        OCEADwellingAlert("Fuite", "same")
    ]
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get(previous_alert.entity_id) is not None
        assert registry.async_get(previous_alert.entity_id).translation_key == "threshold_alert"
        previous_state = hass.states.get(previous_alert.entity_id)
        assert previous_state is None or previous_state.state == STATE_UNAVAILABLE
        for local_id in ("local-a", "local-b"):
            entity_id = registry.async_get_entity_id(
                "binary_sensor", DOMAIN, f"dwelling_{local_id}_alert"
            )
            assert entity_id is not None
            assert hass.states.get(entity_id).state == "on"
            threshold_entity_id = registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                f"device-{local_id}_threshold_alert",
            )
            assert threshold_entity_id is None
            device_alert_id = registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                f"device_device-{local_id}_alert_leak",
            )
            assert device_alert_id is not None
            assert hass.states.get(device_alert_id).state == "on"
        assert client.get_current_dwelling_alerts.await_count == 2
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
@pytest.mark.parametrize("enabled", [False, True])
async def test_beta_does_not_assign_a_multi_device_pds(
    hass: HomeAssistant, enabled: bool
) -> None:
    """Keep ambiguous physical meters at dwelling scope; disable all alert calls by default."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    if enabled:
        hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [OCEAPdsData.from_api({"id": "pds", "fluide": "EauFroide"})]
    client.get_appareils.return_value = [
        OCEADeviceData.from_api({
            "id": f"device-{index}",
            "pdsId": "pds",
            "numeroSerie": serial,
        })
        for index, serial in enumerate(("serial-a", "serial-b"))
    ]
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = [
        OCEADwellingAlert("Fuite", "serial-a")
    ]
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        if enabled:
            entity_id = registry.async_get_entity_id(
                "binary_sensor", DOMAIN, "dwelling_local_alert"
            )
            assert entity_id is not None
            assert hass.states.get(entity_id).state == "on"
            for device_id, expected in (
                ("device-0", "on"),
                ("device-1", "off"),
            ):
                entity_id = registry.async_get_entity_id(
                    "binary_sensor",
                    DOMAIN,
                    f"device_{device_id}_alert_leak",
                )
                assert entity_id is not None
                assert hass.states.get(entity_id).state == expected
                if expected == "off":
                    assert (
                        "alerts" not in hass.states.get(entity_id).attributes
                    )
            assert registry.async_get_entity_id(
                "binary_sensor", DOMAIN, "device_pds_alert_leak"
            ) is None
            dwelling = next(iter(entry.runtime_data.dwellings.values()))
            assert dwelling.alerts is not None
            client.get_current_dwelling_alerts.return_value = [
                OCEADwellingAlert("Depassement", "serial-a")
            ]
            await dwelling.alerts.async_refresh()
            await hass.async_block_till_done()
            for unique_id, expected in (
                ("dwelling_local_alert", "on"),
                ("device_device-0_alert_threshold_exceeded", "on"),
                ("device_device-1_alert_threshold_exceeded", "off"),
            ):
                entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id)
                assert entity_id is not None
                assert hass.states.get(entity_id).state == expected

            client.get_current_dwelling_alerts.return_value = [
                OCEADwellingAlert("Depassement", "unknown")
            ]
            await dwelling.alerts.async_refresh()
            await hass.async_block_till_done()
            entity_id = registry.async_get_entity_id(
                "binary_sensor", DOMAIN, "device_device-0_alert_threshold_exceeded"
            )
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            client.get_current_dwelling_alerts.return_value = []
            await dwelling.alerts.async_refresh()
            await hass.async_block_till_done()
            for unique_id in (
                "dwelling_local_alert",
                "device_device-0_alert_threshold_exceeded",
            ):
                entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id)
                assert entity_id is not None
                assert hass.states.get(entity_id).state == "off"
        else:
            client.get_current_dwelling_alerts.assert_not_awaited()
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_beta_conflicting_device_identity_across_pds_is_not_assigned(
    hass: HomeAssistant,
) -> None:
    """Reject repeated IDs with conflicting metadata instead of guessing."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [
        OCEAPdsData.from_api({"id": "pds-water", "fluide": "EauFroide"}),
        OCEAPdsData.from_api({"id": "pds-other", "fluide": "unsupported"}),
    ]

    def devices(payload: dict[str, list[str]]) -> list[OCEADeviceData]:
        pds_id = payload["pdsIds"][0]
        return [
            OCEADeviceData.from_api(
                {
                    "id": "duplicate-device",
                    "pdsId": pds_id,
                    "numeroSerie": f"serial-{pds_id}",
                }
            )
        ]

    client.get_appareils.side_effect = devices
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = []
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        dwelling = next(iter(entry.runtime_data.dwellings.values()))
        assert dwelling.coordinator.data is not None
        assert dwelling.coordinator.data.meters["pds-water"].meter.device_id is None
        assert not dwelling.coordinator.alert_inventory_complete
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_beta_options_reload_enables_and_disables_alerts(hass: HomeAssistant) -> None:
    """Changing the option reloads the account and preserves consumption."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = []
    client.get_appareils.return_value = []
    client.get_consumptions.return_value = []
    client.get_current_dwelling_alerts.return_value = []
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert next(iter(entry.runtime_data.dwellings.values())).alerts is None
        for enabled in (True, False, True):
            flow = await hass.config_entries.options.async_init(entry.entry_id)
            await hass.config_entries.options.async_configure(
                flow["flow_id"], {CONF_ALERTS_BETA: enabled}
            )
            await hass.async_block_till_done()
            dwelling = next(iter(entry.runtime_data.dwellings.values()))
            assert (dwelling.alerts is not None) is enabled
            assert dwelling.coordinator.last_update_success
            registry = er.async_get(hass)
            unique_id = "dwelling_local_alert"
            entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id)
            assert entity_id is not None
            assert sum(
                entity.unique_id == unique_id
                for entity in registry.entities.values()
            ) == 1
            state = hass.states.get(entity_id)
            assert state is not None
            if enabled:
                assert state.state == "off"
            else:
                assert state.state == STATE_UNAVAILABLE
        assert client.get_current_dwelling_alerts.await_count == 2
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
@pytest.mark.parametrize(
    "failure",
    [
        OCEAApiError("unavailable", status=503),
        OCEADataError("invalid device response"),
        TimeoutError(),
    ],
)
async def test_beta_incomplete_inventory_does_not_break_consumption(
    hass: HomeAssistant, failure: Exception
) -> None:
    """An additional inventory failure makes matching unknown, not consumption unavailable."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [
        OCEAPdsData.from_api({"id": "pds-water", "fluide": "EauFroide"}),
        OCEAPdsData.from_api({"id": "pds-other", "fluide": "unknown"}),
    ]
    fail_extra = True

    def devices(payload):
        if payload["pdsIds"] == ["pds-other"]:
            if fail_extra:
                raise failure
            return [OCEADeviceData.from_api({
                "id": "device-other",
                "pdsId": "pds-other",
                "numeroSerie": "other",
            })]
        return [OCEADeviceData.from_api({
            "id": "device-water",
            "pdsId": "pds-water",
            "numeroSerie": "serial",
        })]

    client.get_appareils.side_effect = devices
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = [
        OCEADwellingAlert("Fuite", "serial"),
        OCEADwellingAlert("Fuite", "other"),
    ]
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        dwelling = next(iter(entry.runtime_data.dwellings.values()))
        assert dwelling.coordinator.last_update_success
        assert not dwelling.coordinator.alert_inventory_complete
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "device_device-water_alert_leak"
        )
        assert entity_id is not None
        assert hass.states.get(entity_id).state == STATE_UNKNOWN
        fail_extra = False
        await dwelling.coordinator.async_refresh()
        await dwelling.alerts.async_refresh()
        await hass.async_block_till_done()
        assert dwelling.coordinator.alert_inventory_complete
        assert hass.states.get(entity_id).state == "on"
        added_entity_id = registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            "device_device-other_alert_leak",
        )
        assert added_entity_id is not None
        assert hass.states.get(added_entity_id).state == "on"
        assert registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "device_device-other_alert_unknown"
        ) is not None
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_beta_skips_empty_supported_pds_device_query(
    hass: HomeAssistant,
) -> None:
    """Unsupported-fluid PDS are queried once for alert device identity."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [
        OCEAPdsData.from_api({"id": "pds-other", "fluide": "unknown"})
    ]
    client.get_appareils.return_value = [
        OCEADeviceData.from_api({
            "id": "device-other",
            "pdsId": "pds-other",
            "numeroSerie": "other-serial",
        })
    ]
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = [
        OCEADwellingAlert("Autre", "other-serial")
    ]
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        dwelling = next(iter(entry.runtime_data.dwellings.values()))
        assert dwelling.coordinator.alert_inventory_complete
        assert [
            request.args[0]["pdsIds"]
            for request in client.get_appareils.await_args_list
        ] == [["pds-other"]]
        entity_id = er.async_get(hass).async_get_entity_id(
            "binary_sensor", DOMAIN, "device_device-other_alert_other"
        )
        assert entity_id is not None
        assert hass.states.get(entity_id).state == "on"
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_beta_invalid_device_is_not_promoted_from_pds(
    hass: HomeAssistant,
) -> None:
    """Keep malformed inventory incomplete without inventing a device from its PDS."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ALERTS_BETA: True})
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.return_value = [
        OCEAPdsData.from_api({"id": "pds-1", "fluide": "EauFroide"})
    ]
    client.get_appareils.return_value = OCEAValidatedItems([], complete=False)
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    client.get_current_dwelling_alerts.return_value = [
        OCEADwellingAlert("Fuite", "serial-1")
    ]
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        dwelling = next(iter(entry.runtime_data.dwellings.values()))
        assert dwelling.coordinator.last_update_success
        assert not dwelling.coordinator.alert_inventory_complete
        registry = er.async_get(hass)
        assert registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            "device_device-1_alert_leak",
        ) is None
        assert registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            "device_pds-1_alert_leak",
        ) is None
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("version", "extra_data"),
    [(3, {LEGACY_TRANSITION_KEY: "awaiting_restart"})],
)
@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_incompatible_entry_requires_replacement(
    hass: HomeAssistant, version: int, extra_data: dict[str, str]
) -> None:
    """Reject old entries without changing registries or attempting authentication."""
    data = {
        CONF_EMAIL: "resident@example.com",
        CONF_PASSWORD: "synthetic",
        CONF_LOCAL_ID: "local",
        **extra_data,
    }
    entry = MockConfigEntry(domain=DOMAIN, version=version, unique_id="old-id", data=data)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    entity = registry.async_get_or_create("sensor", DOMAIN, "old-sensor", config_entry=entry)
    issue_id = f"legacy_entry_{entry.entry_id}"
    with patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True) as client:
        assert not await hass.config_entries.async_setup(entry.entry_id)
        client.assert_not_called()
        assert entry.version == version
        assert dict(entry.data) == data
        assert registry.async_get(entity.entity_id) == entity
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert issue is not None
        assert issue.translation_key == "legacy_entry"
        assert await hass.config_entries.async_remove(entry.entry_id)
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_migrate_single_dwelling_and_resume(
    hass: HomeAssistant, version: int
) -> None:
    """Preserve registries and cached history even if migration is interrupted."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=version, unique_id="old-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic",
              CONF_LOCAL_ID: "local", "hidden": "value"},
    )
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "local_pds")},
        name="Meter",
    )
    devices.async_update_device(device.id, name_by_user="Custom meter")
    registry = er.async_get(hass)
    leak = registry.async_get_or_create(
        "binary_sensor", DOMAIN,
        "ocea_smart_building_local_pds_fuite_detectee",
        config_entry=entry, device_id=device.id, suggested_object_id="custom_leak",
    )
    registry.async_update_entity(leak.entity_id, name="Custom leak")
    obsolete = registry.async_get_or_create(
        "sensor", DOMAIN, f"{DOMAIN}_local_pds_eau_froide", config_entry=entry,
    )
    legacy = history_store(hass, entry.entry_id)
    cache = history_store(hass, history_storage_key("local"))
    await legacy.async_save({"meters": {"existing": {}}})
    with (
        patch.object(Store, "async_save", side_effect=OSError("disk unavailable")),
        pytest.raises(OSError, match="disk unavailable"),
    ):
        await async_migrate_entry(hass, entry)
    assert entry.version == version
    assert len(entry.subentries) == 1
    assert await legacy.async_load() == {"meters": {"existing": {}}}

    assert await async_migrate_entry(hass, entry)
    assert await async_migrate_entry(hass, entry)
    assert entry.version == 3
    assert entry.unique_id is None
    assert entry.data["hidden"] == "value"
    assert CONF_LOCAL_ID not in entry.data
    subentry = next(iter(entry.subentries.values()))
    assert subentry.unique_id == "local"
    assert registry.async_get(leak.entity_id).config_subentry_id == subentry.subentry_id
    assert registry.async_get(leak.entity_id).name == "Custom leak"
    assert registry.async_get(obsolete.entity_id).config_subentry_id == subentry.subentry_id
    current_device = devices.async_get(device.id)
    assert current_device.name_by_user == "Custom meter"
    assert current_device.config_entries_subentries[entry.entry_id] == {subentry.subentry_id}
    assert await cache.async_load() == {"meters": {"existing": {}}}
    assert await history_store(hass, entry.entry_id).async_load() is None

    # Simulate the config entry being saved before either registry.
    registry.async_update_entity(leak.entity_id, config_subentry_id=None)
    devices.async_update_device(
        device.id, add_config_entry_id=entry.entry_id, add_config_subentry_id=None
    )
    devices.async_update_device(
        device.id, remove_config_entry_id=entry.entry_id,
        remove_config_subentry_id=subentry.subentry_id,
    )
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True,
              **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}),
        patch("custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert entry.unique_id == "resident-id"
        assert registry.async_get(leak.entity_id).config_subentry_id == subentry.subentry_id
        assert devices.async_get(device.id).config_entries_subentries[entry.entry_id] == {
            subentry.subentry_id
        }
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_migrate_does_not_duplicate_dwelling(hass: HomeAssistant) -> None:
    """Reject a duplicate without changing either entry."""
    other = _account_entry()
    other.add_to_hass(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, unique_id="legacy",
        data={CONF_LOCAL_ID: "local"},
    )
    entry.add_to_hass(hass)
    assert not await async_migrate_entry(hass, entry)
    assert entry.version == 2
    assert not entry.subentries


async def test_migration_with_no_history_cache(hass: HomeAssistant) -> None:
    """A 1.2.1 installation did not have a private history cache."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=1, unique_id="legacy",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic",
              CONF_LOCAL_ID: "local"},
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry)
    assert await history_store(hass, history_storage_key("local")).async_load() is None


async def test_migrated_identity_does_not_replace_an_existing_account(
    hass: HomeAssistant,
) -> None:
    """Leave both entries intact when another entry already owns the resident ID."""
    existing = _account_entry(local_id="other")
    existing.add_to_hass(hass)
    migrated = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id=None,
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[{
            "data": {CONF_LOCAL_ID: "local"},
            "subentry_type": SUBENTRY_TYPE_DWELLING,
            "title": "Dwelling",
            "unique_id": "local",
        }],
    )
    migrated.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True,
              **{"return_value.get_resident.return_value": _resident_for(migrated),
              "return_value.get_dwelling_details.side_effect": dwelling_details}),
        pytest.raises(ConfigEntryError, match="already belongs"),
    ):
        await async_setup_entry(hass, migrated)
    assert existing.unique_id == "resident-id"
    assert migrated.unique_id is None
    assert len(migrated.subentries) == 1


async def test_removing_legacy_entry_removes_only_its_cache(hass: HomeAssistant) -> None:
    """The pre-subentry history cache used the entry ID, not the local ID."""
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={CONF_LOCAL_ID: "local"})
    legacy = history_store(hass, entry.entry_id)
    unrelated = history_store(hass, history_storage_key("other"))
    await legacy.async_save({"meters": {}})
    await unrelated.async_save({"meters": {"other": {}}})
    await async_remove_entry(hass, entry)
    await async_remove_entry(hass, entry)
    assert await legacy.async_load() is None
    assert await unrelated.async_load() == {"meters": {"other": {}}}


async def test_removing_release_121_entry_without_cache(hass: HomeAssistant) -> None:
    """Removing a pre-history installation succeeds even without a store."""
    entry = MockConfigEntry(domain=DOMAIN, version=1, data={CONF_LOCAL_ID: "local"})
    await async_remove_entry(hass, entry)
    await async_remove_entry(hass, entry)


async def test_removing_interrupted_migration_cleans_copied_cache(hass: HomeAssistant) -> None:
    """The cache can be saved before the migrated entry and subentry are persisted."""
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={CONF_LOCAL_ID: "local"})
    await history_store(hass, history_storage_key("local")).async_save({"meters": {}})
    await async_remove_entry(hass, entry)
    assert await history_store(hass, history_storage_key("local")).async_load() is None


async def test_removing_multiple_dwellings_cleans_only_owned_caches(
    hass: HomeAssistant,
) -> None:
    """Remove configured and offline-removed dwelling caches but not another account's."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="resident-a",
        data={CONF_KNOWN_LOCAL_IDS: ["removed", "local-a"]},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Dwelling",
                "unique_id": local_id,
            }
            for local_id in ("local-a", "local-b")
        ],
    )
    entry.add_to_hass(hass)
    other = _account_entry(local_id="other")
    other.add_to_hass(hass)
    for local_id in ("removed", "local-a", "local-b", "other"):
        await history_store(hass, history_storage_key(local_id)).async_save({"meters": {}})
    await async_remove_entry(hass, entry)
    for local_id in ("removed", "local-a", "local-b"):
        assert await history_store(hass, history_storage_key(local_id)).async_load() is None
    assert await history_store(hass, history_storage_key("other")).async_load() == {
        "meters": {}
    }


async def test_removing_entry_retains_cache_used_by_another_entry(hass: HomeAssistant) -> None:
    """Never remove a dwelling cache while another entry still references it."""
    first = _account_entry()
    first.add_to_hass(hass)
    other = _account_entry()
    other.add_to_hass(hass)
    store = history_store(hass, history_storage_key("local"))
    await store.async_save({"meters": {"existing": {}}})
    await async_remove_entry(hass, first)
    assert await history_store(hass, history_storage_key("local")).async_load() == {
        "meters": {"existing": {}}
    }


async def test_setup_rejects_different_resident_before_creating_entities(
    hass: HomeAssistant,
) -> None:
    """Never set up a dwelling for credentials belonging to another resident."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True) as client,
        patch.object(hass.config_entries, "async_forward_entry_setups") as forward,
        pytest.raises(ConfigEntryAuthFailed, match="does not match"),
    ):
        client.return_value.get_resident.return_value = OCEAResident(
            name="", dwellings=(), id="other-resident"
        )
        await async_setup_entry(hass, entry)
    forward.assert_not_called()


@pytest.mark.parametrize("data", [{}, {CONF_LOCAL_ID: ""}, {CONF_LOCAL_ID: 123}])
async def test_setup_rejects_invalid_dwelling_id_before_creating_entities(
    hass: HomeAssistant, data: dict
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[{
            "data": data, "subentry_type": SUBENTRY_TYPE_DWELLING,
            "title": "Dwelling", "unique_id": None,
        }],
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True) as client,
        patch.object(hass.config_entries, "async_forward_entry_setups") as forward,
    ):
        client.return_value.get_resident.return_value = OCEAResident(
            name="", dwellings=(), id="resident-id"
        )
        assert await async_setup_entry(hass, entry)
        assert not entry.runtime_data.dwellings
    forward.assert_awaited_once()


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_setup_does_not_create_entities_when_pds_identity_is_invalid(
    hass: HomeAssistant,
) -> None:
    entry = _account_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True) as client,
        patch.object(hass.config_entries, "async_forward_entry_setups") as forward,
    ):
        client.return_value.get_resident.return_value = _resident_for(entry)
        client.return_value.get_dwelling_details.side_effect = dwelling_details
        client.return_value.get_pds.side_effect = lambda _: [
            OCEAPdsData.from_api({"fluide": "EauFroide"})
        ]
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.LOADED
        client.return_value.get_pds.assert_awaited_once()
    forward.assert_awaited_once()
    assert not er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


@pytest.mark.parametrize("existing_id", [None, "established-id"])
async def test_setup_hydrates_only_missing_dwelling_identity(
    hass: HomeAssistant, existing_id: str | None
) -> None:
    """Hydrate a missing subentry ID without changing an established one."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[{
            "data": {CONF_LOCAL_ID: "local"},
            "subentry_type": SUBENTRY_TYPE_DWELLING,
            "title": "Dwelling",
            "unique_id": existing_id,
        }],
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True,
              **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}),
        patch("custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
        patch.object(hass.config_entries, "async_forward_entry_setups"),
    ):
        assert await async_setup_entry(hass, entry)
    assert next(iter(entry.subentries.values())).unique_id == (existing_id or "local")


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_removing_unloaded_dwelling_removes_private_cache(
    hass: HomeAssistant,
) -> None:
    entry = _account_entry(local_id="local")
    entry.add_to_hass(hass)
    await history_store(hass, history_storage_key("local")).async_save(
        {"meters": {"existing": {"cursor": "2024-01-01"}}}
    )

    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}),
        patch(
            "custom_components.ocea_smart_building.OCEADataUpdateCoordinator",
            autospec=True,
        ) as coordinator_class,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        coordinator_class.return_value.async_config_entry_first_refresh = AsyncMock()
        for _ in range(3):
            assert await hass.config_entries.async_setup(entry.entry_id)
            assert entry.update_listeners.count(_async_update_listener) == 1
            assert await hass.config_entries.async_unload(entry.entry_id)
            assert entry.update_listeners.count(_async_update_listener) == 1

        subentry_id = next(iter(entry.subentries))
        assert hass.config_entries.async_remove_subentry(entry, subentry_id)
        await hass.async_block_till_done()

    assert await history_store(hass, history_storage_key("local")).async_load() is None


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_setup_reconciles_removal_before_entry_first_load(hass: HomeAssistant) -> None:
    """Clean an offline removal on setup without touching another dwelling cache."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="resident-id",
        data={
            CONF_EMAIL: "resident@example.com",
            CONF_PASSWORD: "synthetic",
            CONF_KNOWN_LOCAL_IDS: ["removed", "remaining"],
        },
        subentries_data=[{
            "data": {CONF_LOCAL_ID: "remaining"},
            "subentry_type": SUBENTRY_TYPE_DWELLING,
            "title": "Remaining",
            "unique_id": "remaining",
        }],
    )
    entry.add_to_hass(hass)
    removed = history_store(hass, history_storage_key("removed"))
    remaining = history_store(hass, history_storage_key("remaining"))
    await removed.async_save({"meters": {"removed": {}}})
    await remaining.async_save({"meters": {"remaining": {}}})
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}),
        patch(
            "custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True
        ) as coordinator,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        coordinator.return_value.async_config_entry_first_refresh = AsyncMock()
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert await removed.async_load() is None
        assert await remaining.async_load() == {"meters": {"remaining": {}}}
        assert entry.data[CONF_KNOWN_LOCAL_IDS] == ["remaining"]
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_history_cleanup_failure_preserves_inventory_for_retry(
    hass: HomeAssistant,
) -> None:
    """A failed cache deletion remains visible and is retried on the next setup."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={CONF_KNOWN_LOCAL_IDS: ["removed"]},
    )
    entry.add_to_hass(hass)
    removed = history_store(hass, history_storage_key("removed"))
    await removed.async_save({"meters": {"existing": {}}})
    with (
        patch.object(Store, "async_remove", side_effect=OSError("disk unavailable")),
        pytest.raises(OSError, match="disk unavailable"),
    ):
        await _async_reconcile_history_caches(hass, entry)
    assert entry.data[CONF_KNOWN_LOCAL_IDS] == ["removed"]
    assert await removed.async_load() == {"meters": {"existing": {}}}

    assert await _async_reconcile_history_caches(hass, entry)
    assert entry.data[CONF_KNOWN_LOCAL_IDS] == []
    assert await history_store(hass, history_storage_key("removed")).async_load() is None


async def test_removing_entry_cleans_offline_removed_dwelling_cache(hass: HomeAssistant) -> None:
    """Use the persisted inventory when removing an entry that never loaded."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_KNOWN_LOCAL_IDS: ["removed"]}
    )
    store = history_store(hass, history_storage_key("removed"))
    await store.async_save({"meters": {}})
    await async_remove_entry(hass, entry)
    assert await store.async_load() is None


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_one_dwelling_refresh_failure_does_not_block_other(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "secret"},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: "local-a"},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Dwelling A",
                "unique_id": "local-a",
            },
            {
                "data": {CONF_LOCAL_ID: "local-b"},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Dwelling B",
                "unique_id": "local-b",
            },
        ],
    )
    entry.add_to_hass(hass)

    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}),
        patch(
            "custom_components.ocea_smart_building.OCEADataUpdateCoordinator",
            autospec=True,
        ) as coordinator_class,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        coordinators = [MagicMock(), MagicMock()]
        coordinators[0].async_config_entry_first_refresh = AsyncMock(
            side_effect=ConfigEntryNotReady("unavailable")
        )
        coordinators[1].async_config_entry_first_refresh = AsyncMock()
        coordinator_class.side_effect = coordinators
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert len(entry.runtime_data.dwellings) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_account_models_preserve_occupations_and_runtime_identity(
    hass: HomeAssistant,
) -> None:
    """Keep API-known models distinct from configured and initialized subentries."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Synthetic",
                "unique_id": local_id,
            }
            for local_id in ("local-a", "local-b")
        ],
    )
    entry.add_to_hass(hass)
    occupation = OCEAOccupation(datetime(2020, 1, 1, tzinfo=timezone.utc), None, True)
    resident = OCEAResident.from_api({
        "resident": {"id": "resident-id"},
        "occupations": [
            {"logementId": local_id, "dateDebut": "2020-01-01T00:00:00Z", "dateFin": None}
            for local_id in ("local-a", "local-b", "local-c")
        ],
    })
    address = OCEAAddress(city="Paris")
    client = AsyncMock()
    client.get_resident.return_value = resident
    client.get_dwelling_details.side_effect = lambda local_id: OCEADwellingDetails.from_api({
        "local": {
            "id": local_id, "adresse": {"ville": address.city},
            "batiment": "B", "etage": "02",
            "numeroPorte": {"local-a": "A1", "local-b": "A2", "local-c": "A3"}[local_id],
        }
    })
    client.get_pds.return_value = []
    client.get_appareils.return_value = []
    client.get_consumptions.return_value = []
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        account = entry.runtime_data
        assert set(account.known_dwellings) == {"local-a", "local-b", "local-c"}
        assert len(account.dwellings) == 2
        assert account.known_dwellings["local-a"] is not account.known_dwellings["local-b"]
        assert format_dwelling_title(
            account.known_dwellings["local-a"],
            no_address="",
        ) == "Paris — B / 02 / A1"
        assert format_dwelling_title(
            account.known_dwellings["local-b"],
            no_address="",
        ) == "Paris — B / 02 / A2"
        for runtime in account.dwellings.values():
            assert runtime.dwelling is account.known_dwellings[runtime.local_id]
            assert runtime.coordinator.dwelling is runtime.dwelling
            assert runtime.dwelling.occupations == (occupation,)
            assert (runtime.dwelling.building, runtime.dwelling.floor) == ("B", "02")
            assert runtime.dwelling.door_number == {"local-a": "A1", "local-b": "A2"}[
                runtime.local_id
            ]
        assert client.get_dwelling_details.await_count == 3
        await next(iter(account.dwellings.values())).coordinator.async_refresh()
        assert client.get_dwelling_details.await_count == 3
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_failed_dwelling_details_retried_without_blocking_others(
    hass: HomeAssistant, freezer,
) -> None:
    """Retry account discovery without manufacturing an incomplete dwelling."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Synthetic",
                "unique_id": local_id,
            }
            for local_id in ("local-a", "local-b")
        ],
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.get_resident.return_value = _resident_for(entry)
    attempts = 0

    def details(local_id: str) -> OCEADwellingDetails:
        nonlocal attempts
        if local_id == "local-a":
            attempts += 1
            if attempts == 1:
                raise OCEAApiError("temporary", status=500)
        return dwelling_details(local_id)

    client.get_dwelling_details.side_effect = details
    client.get_pds.return_value = []
    client.get_appareils.return_value = []
    client.get_consumptions.return_value = []
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
        patch(
            "custom_components.ocea_smart_building.system_health.system_health"
            ".async_check_can_reach_url",
            return_value="ok",
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert set(entry.runtime_data.known_dwellings) == {"local-b"}
        assert {runtime.local_id for runtime in entry.runtime_data.dwellings.values()} == {"local-b"}
        info = await system_health_info(hass)
        assert await info["can_reach_server"] == "ok"
        assert info["dwelling_count"] == 2
        assert info["dwellings_available"] == 1
        assert info["dwellings_unavailable"] == 1
        assert info["last_update_success"] is False
        freezer.tick(timedelta(hours=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert set(entry.runtime_data.known_dwellings) == {"local-a", "local-b"}
        assert {runtime.local_id for runtime in entry.runtime_data.dwellings.values()} == {
            "local-a", "local-b"
        }
        assert attempts == 2
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (OCEAApiError("unavailable", status=500), ConfigEntryNotReady),
        (OCEAApiError("unauthorized", status=401), ConfigEntryAuthFailed),
        (OCEAAuthError("unauthorized"), ConfigEntryAuthFailed),
    ],
)
async def test_dwelling_detail_failure_when_no_runtime_can_start(
    hass: HomeAssistant, failure: Exception, expected: type[Exception],
) -> None:
    """Authentication errors are distinct from retriable discovery failures."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True) as client,
        pytest.raises(expected),
    ):
        client.return_value.get_resident.return_value = _resident_for(entry)
        client.return_value.get_dwelling_details.side_effect = failure
        await async_setup_entry(hass, entry)
    assert client.call_args.kwargs["session"].closed


async def test_unconfigured_forbidden_dwelling_does_not_schedule_reload(
    hass: HomeAssistant,
) -> None:
    """An inaccessible unconfigured dwelling must not cause endless reloads."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    resident = replace(
        _resident_for(entry),
        dwellings=(*_resident_for(entry).dwellings, OCEADwellingReference("other", ())),
    )

    def details(local_id: str) -> OCEADwellingDetails:
        if local_id == "other":
            raise OCEAApiError("forbidden", status=403)
        return dwelling_details(local_id)

    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True) as client,
        patch("custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
        patch.object(hass.config_entries, "async_forward_entry_setups"),
        patch("custom_components.ocea_smart_building.async_call_later") as call_later,
    ):
        client.return_value.get_resident.return_value = resident
        client.return_value.get_dwelling_details.side_effect = details
        assert await async_setup_entry(hass, entry)
        assert set(entry.runtime_data.known_dwellings) == {"local"}
        call_later.assert_not_called()


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
@pytest.mark.parametrize("failure", [OCEADataError("invalid details"), OCEAApiError("forbidden", status=403)])
async def test_permanent_dwelling_error_does_not_reload_or_block_other(
    hass: HomeAssistant, failure: Exception
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Synthetic",
                "unique_id": local_id,
            }
            for local_id in ("local-a", "local-b")
        ],
    )
    entry.add_to_hass(hass)
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)

    def details(local_id: str) -> OCEADwellingDetails:
        if local_id == "local-a":
            raise failure
        return dwelling_details(local_id)

    client.get_dwelling_details.side_effect = details
    client.get_pds.return_value = []
    client.get_appareils.return_value = []
    client.get_consumptions.return_value = []
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
        patch("custom_components.ocea_smart_building.async_call_later") as call_later,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert {item.local_id for item in entry.runtime_data.dwellings.values()} == {"local-b"}
        call_later.assert_not_called()
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
@pytest.mark.parametrize(
    ("failure", "retained"),
    [(OCEADataError("invalid devices"), False), (OCEAApiError("unavailable", status=503), True)],
)
async def test_device_request_failure_is_isolated_to_dwelling(
    hass: HomeAssistant, failure: Exception, retained: bool
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": "Synthetic",
                "unique_id": local_id,
            }
            for local_id in ("local-a", "local-b")
        ],
    )
    entry.add_to_hass(hass)
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_pds.side_effect = lambda local_id: [
        OCEAPdsData.from_api({"id": local_id, "fluide": "EauFroide"})
    ]

    def devices(payload):
        if payload["pdsIds"] == ["local-a"]:
            raise failure
        return []

    client.get_appareils.side_effect = devices
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({})
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
        patch("custom_components.ocea_smart_building.async_call_later") as call_later,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        runtimes = {item.local_id: item for item in entry.runtime_data.dwellings.values()}
        assert runtimes["local-b"].coordinator.last_update_success
        assert ("local-a" in runtimes) is retained
        if retained:
            assert not runtimes["local-a"].coordinator.last_update_success
        call_later.assert_not_called()
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_all_permanent_dwelling_errors_load_account_without_retry(hass: HomeAssistant) -> None:
    entry = _account_entry()
    entry.add_to_hass(hass)
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = OCEADataError("invalid details")
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.async_call_later") as call_later,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert not entry.runtime_data.dwellings
        call_later.assert_not_called()
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_malformed_dwelling_response_retries_setup(hass: HomeAssistant) -> None:
    """A malformed JSON body is temporary even when its HTTP status is 200."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = _resident_for(entry)
    client.get_dwelling_details.side_effect = OCEAApiError(
        "Invalid API JSON response"
    )
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        pytest.raises(ConfigEntryNotReady),
    ):
        await async_setup_entry(hass, entry)


async def test_unconfigured_temporary_failure_does_not_retry_whole_setup(
    hass: HomeAssistant,
) -> None:
    entry = _account_entry()
    entry.add_to_hass(hass)
    resident = replace(
        _resident_for(entry),
        dwellings=(*_resident_for(entry).dwellings, OCEADwellingReference("other", ())),
    )
    client = AsyncMock(spec=OCEAApiClient)
    client.get_resident.return_value = resident

    def details(local_id: str) -> OCEADwellingDetails:
        if local_id == "other":
            raise OCEAApiError("unavailable", status=503)
        raise OCEADataError("invalid details")

    client.get_dwelling_details.side_effect = details
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch.object(hass.config_entries, "async_forward_entry_setups"),
        patch("custom_components.ocea_smart_building.async_call_later") as call_later,
    ):
        assert await async_setup_entry(hass, entry)
        assert not entry.runtime_data.dwellings
        call_later.assert_called_once()


async def test_all_dwellings_unavailable_retries_setup(hass: HomeAssistant) -> None:
    """Retry promptly through Home Assistant when no dwelling initializes."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True,
              **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client,
        patch("custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True)
        as coordinator,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True)
        as history,
        pytest.raises(ConfigEntryNotReady, match="No OCEA dwelling"),
    ):
        coordinator.return_value.async_config_entry_first_refresh.side_effect = ConfigEntryNotReady
        await async_setup_entry(hass, entry)
    history.return_value.async_stop.assert_awaited_once()
    assert client.call_args.kwargs["session"].closed


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
@pytest.mark.parametrize("failures_before_success", [1, 3])
async def test_failed_dwelling_recovers_and_creates_entities(
    hass: HomeAssistant, freezer, caplog: pytest.LogCaptureFixture, failures_before_success: int
) -> None:
    """A first discovery failure must not stop another dwelling or prevent later recovery."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
        subentries_data=[
            {
                "data": {CONF_LOCAL_ID: local_id},
                "subentry_type": SUBENTRY_TYPE_DWELLING,
                "title": local_id,
                "unique_id": local_id,
            }
            for local_id in ("local-a", "local-b")
        ],
    )
    entry.add_to_hass(hass)
    failures = {"local-a": failures_before_success}
    client = AsyncMock()
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_resident.return_value = _resident_for(entry)

    async def get_pds(local_id: str):
        if failures.get(local_id, 0):
            failures[local_id] -= 1
            raise OCEAApiError("temporary", status=500)
        return [OCEAPdsData.from_api({"id": f"pds-{local_id}", "fluide": "EauFroide"})]

    client.get_pds.side_effect = get_pds
    client.get_appareils.return_value = []
    client.get_consumptions.return_value = []
    client.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({
        "unite": "m3",
        "consommations": [{
            "date": "2024-01-01",
            "valeur": 0.1,
            "fuiteEstimee": 0.01,
            "type": "ConsommationEauResponse",
        }],
    })
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", return_value=client),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        first_unique = "ocea_smart_building_local-a_pds-local-a_fuite_detectee"
        second_unique = "ocea_smart_building_local-b_pds-local-b_fuite_detectee"
        assert registry.async_get_entity_id("binary_sensor", DOMAIN, first_unique) is None
        assert registry.async_get_entity_id("binary_sensor", DOMAIN, second_unique) is not None
        dwelling = next(
            item for item in entry.runtime_data.dwellings.values() if item.local_id == "local-a"
        )
        runtime = entry.runtime_data
        warnings = [
            record.getMessage() for record in caplog.records
            if record.name == "custom_components.ocea_smart_building"
        ]
        assert any(
            "Unable to initialize OCEA dwelling" in message
            and dwelling.subentry_id in message for message in warnings
        )
        assert all(
            sensitive not in message
            for message in warnings
            for sensitive in ("local-a", "resident@example.com", "synthetic")
        )
        for remaining in range(failures_before_success):
            calls_before = client.get_pds.await_count
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            assert client.get_pds.await_count == calls_before
            freezer.tick(timedelta(hours=5, seconds=-1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            assert entry.runtime_data is runtime
            if remaining < failures_before_success - 1:
                assert registry.async_get_entity_id("binary_sensor", DOMAIN, first_unique) is None
        binary_id = registry.async_get_entity_id("binary_sensor", DOMAIN, first_unique)
        sensor_id = registry.async_get_entity_id(
            "sensor", DOMAIN,
            "ocea_smart_building_local-a_pds-local-a_fuite"
        )
        assert binary_id is not None and hass.states.get(binary_id).state == "on"
        assert sensor_id is not None and hass.states.get(sensor_id).state == "0.01"
        assert registry.async_get(binary_id).config_subentry_id == dwelling.subentry_id
        assert sum(
            call.args == ("local-b",) for call in client.get_consumptions.await_args_list
        ) >= failures_before_success + 1
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_parent_remains_loaded_when_last_dwelling_is_removed(
    hass: HomeAssistant,
) -> None:
    """A parent with zero dwellings stays loaded and can accept a new subentry."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.get_dwelling_details.side_effect = dwelling_details
    client.get_resident.return_value = _resident_for(entry)
    client.get_pds.return_value = []
    client.get_appareils.return_value = []
    client.get_consumptions.return_value = []

    with (
        patch(
            "custom_components.ocea_smart_building.OCEAApiClient",
            return_value=client,
        ),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        subentry_id = next(iter(entry.subentries))
        assert hass.config_entries.async_remove_subentry(entry, subentry_id)
        await hass.async_block_till_done()

        assert entry.state.name == "LOADED"
        assert not entry.runtime_data.dwellings
        assert entry.update_listeners

        assert hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType({CONF_LOCAL_ID: "local"}),
                subentry_type=SUBENTRY_TYPE_DWELLING,
                title="Logement 1",
                unique_id="local",
            ),
        )
        await hass.async_block_till_done()
        assert entry.state.name == "LOADED"
        assert len(entry.runtime_data.dwellings) == 1
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_migrating_legacy_entry_uses_new_entity_ids_without_losing_old_data(
    hass: HomeAssistant, real_recorder: Recorder,
) -> None:
    """Keep old registry data while creating entities with the current ID scheme."""
    data = {
        CONF_EMAIL: "resident@example.com",
        CONF_PASSWORD: "secret",
        CONF_LOCAL_ID: "local",
        "hidden": "value",
    }
    entry = MockConfigEntry(domain=DOMAIN, version=1, unique_id="resident@example.com", data=data)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old_entities = [
        registry.async_get_or_create("sensor", DOMAIN, unique_id, config_entry=entry)
        for unique_id in (
            f"{DOMAIN}_local_eau_froide",
            f"{DOMAIN}_local_pds-1_eau_froide",
        )
    ]
    old_leak = registry.async_get_or_create(
        "sensor", DOMAIN, f"{DOMAIN}_local_pds-1_fuite",
        config_entry=entry, suggested_object_id="custom_leak",
    )
    registry.async_update_entity(old_leak.entity_id, name="Custom leak")
    start = dt_util.utcnow() - timedelta(minutes=1)
    stats_start = dt_util.utcnow().replace(
        minute=0, second=0, microsecond=0
    ) - timedelta(hours=5)
    for old in old_entities:
        hass.states.async_set(old.entity_id, "42")
        async_import_statistics(
            hass,
            {
                "has_sum": True,
                "mean_type": StatisticMeanType.NONE,
                "name": None,
                "source": "recorder",
                "statistic_id": old.entity_id,
                "unit_class": "volume",
                "unit_of_measurement": "m³",
            },
            [{"start": stats_start, "sum": 42.0}],
        )
    await hass.async_block_till_done()
    await real_recorder.async_block_till_done()

    def recorded_statistics():
        return statistics_during_period(
            hass, stats_start, None, {old.entity_id for old in old_entities},
            "hour", None, {"sum"},
        )

    before_stats = await real_recorder.async_add_executor_job(recorded_statistics)
    assert all(before_stats[old.entity_id][0]["sum"] == 42 for old in old_entities)
    for old in old_entities:
        hass.states.async_remove(old.entity_id)

    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        client.return_value.get_resident.return_value = OCEAResident(
            name="Synthetic",
            dwellings=(OCEADwellingReference("local", ()),),
            id="resident-id",
        )
        client.return_value.get_pds.return_value = [
            OCEAPdsData.from_api({"id": "pds-1", "fluide": "EauFroide"})
        ]
        client.return_value.get_appareils.return_value = []
        client.return_value.get_consumptions.return_value = [
            OCEADashboardData.from_api({"fluide": "EauFroide", "valeur": "1"})
        ]
        client.return_value.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({
            "unite": "m3",
            "consommations": [{
                "date": "2024-01-01",
                "valeur": 0.1,
                "fuiteEstimee": 0.01,
                "type": "ConsommationEauResponse",
            }],
        })
        for _ in range(2):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            leak_id = registry.async_get_entity_id(
                "sensor", DOMAIN,
                "ocea_smart_building_local_pds-1_fuite"
            )
            binary_id = registry.async_get_entity_id(
                "binary_sensor", DOMAIN,
                "ocea_smart_building_local_pds-1_fuite_detectee"
            )
            assert leak_id is not None and binary_id is not None
            assert hass.states.get(leak_id).state == "0.01"
            assert leak_id == old_leak.entity_id
            assert registry.async_get(old_leak.entity_id).name == "Custom leak"
            assert registry.async_get(leak_id).name == "Custom leak"
            assert hass.states.get(binary_id).state == "on"
            assert registry.async_get(binary_id).device_id is None
            subentry_id = next(iter(entry.subentries))
            for entity_id in (leak_id, binary_id):
                current = registry.async_get(entity_id)
                assert current.config_subentry_id == subentry_id
            for old in old_entities:
                state = hass.states.get(old.entity_id)
                assert state is None or state.state == "unavailable"
                assert registry.async_get(old.entity_id) is not None
            assert await hass.config_entries.async_unload(entry.entry_id)
    await real_recorder.async_block_till_done()
    assert await real_recorder.async_add_executor_job(recorded_statistics) == before_stats
    history = await real_recorder.async_add_executor_job(
        lambda: get_significant_states(
            hass, start, entity_ids=[old.entity_id for old in old_entities],
            significant_changes_only=False,
        )
    )
    assert all(
        any(state.state == "42" for state in history[old.entity_id])
        for old in old_entities
    )


async def test_removing_entry_removes_cached_history(hass: HomeAssistant) -> None:
    """Removing an entry removes its cache, not Recorder statistics."""
    entry = _account_entry()
    store = history_store(hass, history_storage_key("local"))
    await store.async_save({"meters": {}})
    await async_remove_entry(hass, entry)
    assert await store.async_load() is None


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_unload_cancels_history_task(hass: HomeAssistant) -> None:
    """An ongoing history request is cancelled before unloading the entry."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    started = asyncio.Event()
    cancelled = asyncio.Event()

    calls = 0

    async def blocked_resident() -> OCEAResident:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _resident_for(entry)
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client:
        client.return_value.get_resident.side_effect = blocked_resident
        client.return_value.get_pds.return_value = []
        client.return_value.get_appareils.return_value = []
        client.return_value.get_consumptions.return_value = []
        assert await hass.config_entries.async_setup(entry.entry_id)
        await asyncio.wait_for(started.wait(), timeout=3)
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert cancelled.is_set()
        assert not any(
            task.get_name() == "OCEA consumption history" and not task.done()
            for task in asyncio.all_tasks()
        )


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_meter_availability_and_logging_transitions(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Keep other meters available and distinguish a failed fetch from missing data."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    good = OCEAConsumptionSeries.from_api({
        "consommations": [{
            "date": "2026-09-15",
            "valeur": 1,
            "fuiteEstimee": 0.1,
            "type": "ConsommationEauResponse",
        }],
    })
    missing = OCEAConsumptionSeries.from_api({"consommations": []})
    responses: dict[str, OCEAConsumptionSeries | Exception] = {
        "pds-1": good,
        "pds-2": good,
    }

    async def meter_reading(
        _local_id: str, pds_id: str, _payload: object
    ) -> OCEAConsumptionSeries:
        response = responses[pds_id]
        if isinstance(response, Exception):
            raise response
        return response

    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
        caplog.at_level(logging.INFO, logger="custom_components.ocea_smart_building.coordinator"),
    ):
        api = client.return_value
        api.get_pds.return_value = [
            OCEAPdsData.from_api({"id": pds_id, "fluide": "EauFroide"})
            for pds_id in responses
        ]
        api.get_appareils.return_value = []
        api.get_consumptions.return_value = []
        api.get_pds_consumption.side_effect = meter_reading
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        ids = {entity.unique_id: entity.entity_id for entity in entities}
        sensor = ids["ocea_smart_building_local_pds-1_fuite"]
        binary = ids["ocea_smart_building_local_pds-1_fuite_detectee"]
        other = ids["ocea_smart_building_local_pds-2_fuite_detectee"]
        coordinator = next(iter(entry.runtime_data.dwellings.values())).coordinator

        assert hass.states.get(sensor).state == "0.1"
        assert hass.states.get(binary).state == "on"

        responses["pds-1"] = TimeoutError("sensitive-placeholder")
        for _ in range(2):
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(sensor).state == STATE_UNAVAILABLE
            assert hass.states.get(binary).state == STATE_UNAVAILABLE
            assert hass.states.get(other).state == "on"

        responses["pds-1"] = missing
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(sensor).state == STATE_UNKNOWN
        assert hass.states.get(binary).state == STATE_UNKNOWN

        responses["pds-1"] = good
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(sensor).state == "0.1"
        assert hass.states.get(binary).state == "on"

        api.get_consumptions.side_effect = OCEAApiError("temporarily unavailable")
        for _ in range(2):
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(sensor).state == STATE_UNAVAILABLE
            assert hass.states.get(binary).state == STATE_UNAVAILABLE
            assert hass.states.get(other).state == STATE_UNAVAILABLE
        api.get_consumptions.side_effect = None
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(binary).state == "on"

        messages = [
            record.getMessage()
            for record in caplog.records
            if record.name == "custom_components.ocea_smart_building.coordinator"
        ]
        assert messages.count("1 OCEA meter(s) became unavailable") == 1
        assert messages.count("1 OCEA meter(s) became available again") == 1
        assert messages.count(
            "Error fetching ocea_smart_building data: Error fetching data: temporarily unavailable"
        ) == 1
        assert messages.count("Fetching ocea_smart_building data recovered") == 1
        assert all(
            "sensitive-placeholder" not in message and "pds-1" not in message
            for message in messages
        )
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("method", ["get_pds", "get_consumptions", "get_pds_consumption"])
@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_auth_failure_during_setup_or_update_starts_reauth(
    hass: HomeAssistant, method: str
) -> None:
    """Authentication failures during discovery and updates start reauthentication."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        api = client.return_value
        api.get_pds.return_value = [OCEAPdsData.from_api({"id": "pds", "fluide": "EauFroide"})]
        api.get_appareils.return_value = []
        api.get_consumptions.return_value = []
        api.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api({"consommations": []})
        if method == "get_pds":
            api.get_pds.side_effect = OCEAAuthError("API authentication failed: HTTP 401")
            assert not await hass.config_entries.async_setup(entry.entry_id)
        else:
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            getattr(api, method).side_effect = OCEAAuthError("API authentication failed: HTTP 401")
            await next(iter(entry.runtime_data.dwellings.values())).coordinator.async_refresh()
        await hass.async_block_till_done()
        flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        assert any(
            flow["context"]["source"] == SOURCE_REAUTH
            and flow["context"]["entry_id"] == entry.entry_id
            for flow in flows
        )
        if method != "get_pds":
            assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_setup_keeps_only_water_leak_entities(
    hass: HomeAssistant,
) -> None:
    """Water leaks remain entities, while CETC cannot create leak entities."""
    entry = _account_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        client.return_value.get_pds.return_value = [
            OCEAPdsData.from_api({"id": "pds-1", "fluide": "EauFroide"}),
            OCEAPdsData.from_api({"id": "pds-2", "fluide": "Cetc"}),
            OCEAPdsData.from_api({"id": "pds-3", "fluide": "CETC"}),
        ]
        client.return_value.get_appareils.return_value = []
        client.return_value.get_consumptions.return_value = [
            OCEADashboardData.from_api({"fluide": "EauFroide", "valeur": "1"}),
            OCEADashboardData.from_api({"fluide": "Cetc", "valeur": "2"}),
        ]
        client.return_value.get_pds_consumption.side_effect = [
            OCEAConsumptionSeries.from_api({
                "unite": "m3",
                "consommations": [
                    {
                        "date": "2024-01-01",
                        "valeur": 0.1,
                        "fuiteEstimee": 0.01,
                        "type": "ConsommationEauResponse",
                    }
                ],
            }),
            OCEAConsumptionSeries.from_api({
                "unite": "kWh",
                "consommations": [
                    {
                        "date": "2024-01-01",
                        "valeur": 1,
                        "type": "ConsommationResponse",
                    }
                ],
            }),
            OCEAConsumptionSeries.from_api({
                "unite": "m3",
                "consommations": [
                    {
                        "date": "2024-01-01",
                        "valeur": 0.1,
                        "fuiteEstimee": 0.01,
                        "type": "ConsommationEauResponse",
                    }
                ],
            }),
            OCEAConsumptionSeries.from_api({
                "unite": "kWh",
                "consommations": [
                    {
                        "date": "2024-01-01",
                        "valeur": 1,
                        "type": "ConsommationResponse",
                    }
                ],
            }),
        ]
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert {entity.unique_id for entity in entities} == {
            "ocea_smart_building_local_pds-1_fuite",
            "ocea_smart_building_local_pds-1_fuite_detectee",
        }
        subentry_id = next(iter(entry.subentries))
        assert {entity.config_subentry_id for entity in entities} == {subentry_id}
        coordinator = next(iter(entry.runtime_data.dwellings.values())).coordinator
        assert set(coordinator.data.meters) == {"pds-1", "pds-2"}
        assert coordinator.data.meters["pds-2"].unit == "kWh"
        await coordinator.async_request_refresh()
        await hass.async_block_till_done()
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert {entity.unique_id for entity in entities} == {
            "ocea_smart_building_local_pds-1_fuite",
            "ocea_smart_building_local_pds-1_fuite_detectee",
        }
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_setup_stores_coordinator_in_entry_runtime_data(
    hass: HomeAssistant,
) -> None:
    """Test the coordinator is stored on the loaded config entry."""
    entry = _account_entry(local_id="local-123")
    entry.add_to_hass(hass)

    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}),
        patch(
            "custom_components.ocea_smart_building.OCEADataUpdateCoordinator"
        ) as coordinator_class,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager"),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            new_callable=AsyncMock,
        ) as forward_entry_setups,
    ):
        coordinator_class.return_value.async_config_entry_first_refresh = AsyncMock()
        assert await async_setup_entry(hass, entry)

    dwelling = next(iter(entry.runtime_data.dwellings.values()))
    assert dwelling.coordinator is coordinator_class.return_value
    assert dwelling.local_id == "local-123"
    assert coordinator_class.call_args.args[3] is dwelling.dwelling
    forward_entry_setups.assert_awaited_once_with(entry, PLATFORMS)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (OCEAAuthError("invalid"), ConfigEntryAuthFailed),
        (OCEAApiError("temporary", status=500), ConfigEntryNotReady),
        (TimeoutError(), ConfigEntryNotReady),
    ],
)
async def test_account_authentication_checked_without_dwellings(
    hass: HomeAssistant, failure: Exception, expected: type[Exception]
) -> None:
    """Authentication errors are account-level even with no configured dwellings."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="resident-id",
        data={CONF_EMAIL: "resident@example.com", CONF_PASSWORD: "synthetic"},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.ocea_smart_building.OCEAApiClient", autospec=True
    ) as client_class:
        client_class.return_value.validate_credentials.side_effect = failure
        with pytest.raises(expected):
            await async_setup_entry(hass, entry)
    assert client_class.call_args.kwargs["session"].closed


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_setup_closes_client_when_first_refresh_fails(
    hass: HomeAssistant,
) -> None:
    """Test a failed initial refresh does not leak the HTTP session."""
    entry = _account_entry(local_id="local-123")
    entry.add_to_hass(hass)

    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client_class,
        patch(
            "custom_components.ocea_smart_building.OCEADataUpdateCoordinator"
        ) as coordinator_class,
    ):
        coordinator_class.return_value.async_config_entry_first_refresh.side_effect = (
            RuntimeError("refresh failed")
        )

        with pytest.raises(RuntimeError, match="refresh failed"):
            await async_setup_entry(hass, entry)

    assert client_class.call_args.kwargs["session"].closed


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_setup_detaches_session_when_cancelled(hass: HomeAssistant) -> None:
    """Cancellation during first refresh releases the isolated session."""
    entry = _account_entry(local_id="local-123")
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client_class,
        patch("custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True) as coordinator_class,
    ):
        coordinator_class.return_value.async_config_entry_first_refresh.side_effect = asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await async_setup_entry(hass, entry)
    assert client_class.call_args.kwargs["session"].closed


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_setup_detaches_session_when_platform_setup_fails(
    hass: HomeAssistant,
) -> None:
    """A platform setup error also releases the session."""
    entry = _account_entry(local_id="local-123")
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client_class,
        patch("custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            new_callable=AsyncMock,
            side_effect=RuntimeError("platform setup failed"),
        ),
        pytest.raises(RuntimeError, match="platform setup failed"),
    ):
        await async_setup_entry(hass, entry)
    assert client_class.call_args.kwargs["session"].closed


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_session_is_detached_after_entry_unload(hass: HomeAssistant) -> None:
    """The isolated session is alive during setup and detached after unload."""
    entry = _account_entry(local_id="local-123")
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client_class,
        patch("custom_components.ocea_smart_building.OCEADataUpdateCoordinator", autospec=True),
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
        patch.object(hass.config_entries, "async_forward_entry_setups", new_callable=AsyncMock),
        patch.object(hass.config_entries, "async_unload_platforms", new_callable=AsyncMock, return_value=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        session = client_class.call_args.kwargs["session"]
        url = URL("https://login.example.test/")
        session.cookie_jar.update_cookies({"csrf": "test=="}, response_url=url)
        assert session.cookie_jar.filter_cookies(url)["csrf"].coded_value == "test=="
        assert not session.closed
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert session.closed


@pytest.mark.usefixtures("enable_custom_integrations", "real_recorder")
async def test_unload_removes_sensor_update_listener(hass: HomeAssistant) -> None:
    """The dynamic sensor listener is removed with the config entry."""
    entry = _account_entry(local_id="local-123")
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ocea_smart_building.OCEAApiClient", autospec=True, **{"return_value.get_resident.return_value": _resident_for(entry),
              "return_value.get_dwelling_details.side_effect": dwelling_details}) as client,
        patch("custom_components.ocea_smart_building.OCEAHistoryManager", autospec=True),
    ):
        client.return_value.get_pds.return_value = [
            OCEAPdsData.from_api({"id": "pds-1", "fluide": "EauFroide"})
        ]
        client.return_value.get_appareils.return_value = []
        client.return_value.get_consumptions.return_value = [
            OCEADashboardData.from_api({"fluide": "EauFroide", "valeur": "1"})
        ]
        client.return_value.get_pds_consumption.return_value = OCEAConsumptionSeries.from_api(
            {"consommations": []}
        )

        assert await hass.config_entries.async_setup(entry.entry_id)
        coordinator = next(iter(entry.runtime_data.dwellings.values())).coordinator
        registry = er.async_get(hass)
        assert not any(
            entity.unique_id.endswith("_fuite")
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        )
        data = coordinator.data
        reading = data.meters["pds-1"]
        coordinator.async_set_updated_data(
            replace(data, meters={"pds-1": replace(reading, estimated_leak=Decimal("0.1"))})
        )
        await hass.async_block_till_done()
        assert any(
            entity.unique_id.endswith("_fuite")
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        )
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not coordinator._listeners
