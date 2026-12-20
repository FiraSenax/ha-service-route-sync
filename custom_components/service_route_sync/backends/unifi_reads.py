"""Short-lived observation reads shared only within one config entry."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

from .unifi import UniFiBackend, gateway_records, identity_records
from ..routing.core import SyncError

# Cover aligned polls and sequential first refreshes without stretching poll intervals.
_REUSE_SECONDS = 2


@dataclass(slots=True)
class _Pending:
    task: asyncio.Task
    waiters: int = 0


class _Read:
    """One endpoint. All state changes run on the entry's event loop."""

    def __init__(self):
        self._pending: _Pending | None = None
        self._snapshot: tuple[list[dict], datetime] | None = None
        self._expires = 0.0
        self._timer: asyncio.TimerHandle | None = None
        self.ok: bool | None = None
        self.last_success: float | None = None

    def _discard(self):
        self._snapshot = None
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    async def _poll(self, fetch):
        try:
            rows = await fetch()
        except asyncio.CancelledError:
            # A sibling request failing in a TaskGroup says nothing about
            # this endpoint. Keep its last completed result and timestamp.
            raise
        except Exception:
            self.ok = False
            raise
        observed_at = datetime.now(UTC)
        self.ok = True
        self.last_success = observed_at.timestamp()
        self._snapshot = rows, observed_at
        self._expires = monotonic() + _REUSE_SECONDS
        self._timer = asyncio.get_running_loop().call_later(_REUSE_SECONDS, self._discard)
        return self._snapshot

    async def get(self, fetch):
        if self._snapshot is not None and monotonic() < self._expires:
            return self._snapshot
        pending = self._pending
        if pending is None or pending.task.done():
            self._discard()
            pending = self._pending = _Pending(asyncio.create_task(self._poll(fetch)))
        pending.waiters += 1
        try:
            # One coordinator timing out must not cancel another's request.
            return await asyncio.shield(pending.task)
        finally:
            pending.waiters -= 1
            if not pending.waiters:
                if self._pending is pending:
                    self._pending = None
                if not pending.task.done():
                    pending.task.cancel()
                    await asyncio.gather(pending.task, return_exceptions=True)

    async def shutdown(self):
        if (pending := self._pending) is not None:
            pending.task.cancel()
            await asyncio.gather(pending.task, return_exceptions=True)
        self._discard()


class UniFiReads:
    """Own a single authenticated session and only two fixed observation GETs."""

    def __init__(self, hass, settings):
        self._hass = hass
        self._settings = {
            key: settings[key]
            for key in (
                "unifi_host",
                "unifi_port",
                "unifi_site",
                "unifi_api_key",
                "unifi_tls_pin_sha256",
            )
            if key in settings
        }
        self._backend: UniFiBackend | None = None
        self._devices = _Read()
        self._clients = _Read()
        self._closed = False

    @property
    def backend(self):
        """Validate when building an enabled consumer, independently of other features."""
        if self._closed:
            raise SyncError("UniFi observations have stopped")
        if self._backend is None:
            self._backend = UniFiBackend(self._hass, self._settings)
        return self._backend

    async def _read(self, endpoint, fetch, transform):
        rows, observed_at = await endpoint.get(fetch)
        result = await asyncio.to_thread(transform, rows)
        # The HTTP task may already have finished when shutdown cancels it.
        # Never pass a late private copy to an unloaded observer.
        if self._closed:
            raise asyncio.CancelledError
        return result, observed_at

    async def read_clients(self):
        return await self._read(self._clients, self.backend.read_client_rows, deepcopy)

    async def read_devices(self):
        return await self._read(self._devices, self.backend.read_device_rows, identity_records)

    async def read_gateways(self):
        return await self._read(self._devices, self.backend.read_device_rows, gateway_records)

    def status(self):
        """Expose only request health, keeping controller records and exceptions private."""
        return {
            name: {"ok": read.ok, "last_success": read.last_success}
            for name, read in (("devices", self._devices), ("clients", self._clients))
        }

    async def async_shutdown(self):
        self._closed = True
        try:
            await asyncio.gather(self._devices.shutdown(), self._clients.shutdown())
        finally:
            if self._backend is not None:
                await self._backend.async_close()
