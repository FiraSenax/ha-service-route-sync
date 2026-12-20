"""All-client wireless observations through this integration’s own UniFi connection."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import hashlib
from pathlib import Path

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from ..const import DISPLAY_NAME
from ..backends.unifi import UniFiBackend
from ..routing.core import SyncError
from .wifi_observation import WirelessObservation, WifiDataError, observe_wireless
from .wifi_history import WifiHistory, WifiHistoryError

_LOGGER = logging.getLogger(__name__)


def prepare_wifi(hass, entry, settings, *, reads=None):
    """Build an entry-owned journal; opening and writes remain off the event loop."""
    identity = hashlib.sha256(entry.entry_id.encode()).hexdigest()
    history = WifiHistory(
        Path(hass.config.path(".storage", "service_route_sync_wifi", identity + ".sqlite"))
    )
    return WifiCoordinator(hass, entry, settings, history, reads=reads)


@dataclass(frozen=True, slots=True)
class WirelessSnapshot:
    observed_at: datetime
    clients: tuple[WirelessObservation, ...]


class WifiCoordinator(DataUpdateCoordinator[WirelessSnapshot]):
    def __init__(self, hass, entry, settings, history=None, *, reads=None):
        self._reads = reads
        self.backend = reads.backend if reads is not None else UniFiBackend(hass, settings)
        self.history = history
        self._stopped = False
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DISPLAY_NAME} wireless clients",
            config_entry=entry,
            update_interval=timedelta(seconds=30),
        )

    async def async_shutdown(self):
        self._stopped = True
        await super().async_shutdown()
        if self._reads is None:
            await self.backend.async_close()

    async def _async_update_data(self):
        try:
            async with asyncio.timeout(8):
                if self._reads is None:
                    rows, now = await self.backend.read_clients(), dt_util.utcnow()
                else:
                    rows, now = await self._reads.read_clients()
            clients = await self.hass.async_add_executor_job(observe_wireless, rows, now)
            if self._stopped:
                raise asyncio.CancelledError
            if self.history is not None:
                await self.hass.async_add_executor_job(
                    self.history.record, now.timestamp(), clients
                )
                if self._stopped:
                    raise asyncio.CancelledError
            return WirelessSnapshot(now, clients)
        except (SyncError, WifiDataError, WifiHistoryError, OSError, TimeoutError):
            raise UpdateFailed("Unable to obtain complete wireless observations") from None
