"""Coordinate alerts for an OCEA dwelling."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import TypeVar

from aiohttp import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEFAULT_ALERT_SCAN_INTERVAL, DOMAIN
from .coordinator import OCEAConfigEntry
from .ocea import OCEAApiClient, OCEAApiError, OCEAAuthError, OCEADataError
from .ocea.models import OCEADwellingAlert

_LOGGER = logging.getLogger(__name__)
_AlertT = TypeVar("_AlertT")


async def _fetch_alert_feed(
    request: Callable[[], Awaitable[list[_AlertT]]],
) -> tuple[_AlertT, ...]:
    """Translate only this feed's API errors to coordinator errors."""
    try:
        return tuple(await request())
    except OCEAAuthError as err:
        raise ConfigEntryAuthFailed("OCEA account authentication failed") from err
    except OCEADataError as err:
        raise UpdateFailed("OCEA returned an invalid or incomplete alert response") from err
    except OCEAApiError as err:
        if err.status == 401:
            raise ConfigEntryAuthFailed("OCEA account authentication failed") from err
        raise UpdateFailed(f"OCEA alert request failed: HTTP {err.status}") from err
    except (ClientError, TimeoutError) as err:
        raise UpdateFailed("Error connecting to OCEA alerts") from err


class OCEADwellingAlertCoordinator(
    DataUpdateCoordinator[tuple[OCEADwellingAlert, ...]]
):
    """Fetch one dwelling's alerts independently of consumption data."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: OCEAConfigEntry,
        client: OCEAApiClient,
        local_id: str,
    ) -> None:
        """Create an independent dwelling alert coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} dwelling alerts",
            config_entry=entry,
            update_interval=timedelta(seconds=DEFAULT_ALERT_SCAN_INTERVAL),
        )
        self._client = client
        self._local_id = local_id

    async def _async_update_data(self) -> tuple[OCEADwellingAlert, ...]:
        """Fetch this dwelling's alert feed."""
        return await _fetch_alert_feed(
            lambda: self._client.get_current_dwelling_alerts(self._local_id)
        )
