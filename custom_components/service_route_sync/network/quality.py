"""Read-only WAN samples and possible fault locations from current observations."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
import logging
import re

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..runtime import RuntimeData
from .network import finite_number

_LOGGER = logging.getLogger(__name__)
_ROLES = ("primary", "secondary")
_TARGETS = ("wan_cf", "wan_google")
_SOURCES = _ROLES + _TARGETS
_DAY = 86400
_BUCKET = 300
_LIMIT = 450  # Per series, including explicit breaks and link state changes.


def _fresh(stamp, now, limit):
    if isinstance(stamp, datetime):
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            return False
        stamp = stamp.timestamp()
    value = finite_number(stamp)
    return value is not None and 0 <= now - value <= limit


def _data(coordinator, now, limit):
    if coordinator is None or coordinator.last_update_success is not True:
        return None
    data = coordinator.data
    return data if data is not None and _fresh(data.observed_at, now, limit) else None


def _monitoring(runtime, now):
    if runtime.monitoring is not None:
        coordinator = runtime.monitoring.incidents
        snapshot = coordinator.metrics_snapshot
        if (
            coordinator.last_update_success is True
            and snapshot
            and _fresh(snapshot["observed_at"], now, 45)
        ):
            return snapshot
    return {}


def _source(snapshot, name, now):
    source = snapshot.get("sources", {}).get(name, {})
    age = 100 if name.startswith("dns_") else 45
    return source.get("ok") is True and _fresh(source.get("observed_at"), now, age)


def _point(source, stamp, latency=None, loss=None, link=None):
    return {
        "source": source,
        "time": stamp,
        "latency_ms": latency,
        "loss_pct": loss,
        "link_up": link,
    }


def network_age(runtime: RuntimeData) -> float | None:
    """Same freshness window as the WAN entities, or no active polling."""
    if runtime.network is None:
        return None
    return max(20, 2 * runtime.network.update_interval.total_seconds())


def _measurements(runtime, snapshot, now, prior_conflicts):
    """Keep the two ICMP paths distinct from controller RTT and rolling availability."""
    points = {}
    wan_probes = snapshot.get("wan", {})
    stamp = finite_number(wan_probes.get("observed_at"))
    if _fresh(stamp, now, 45):
        probes = wan_probes.get("probes", {})
        for target in _TARGETS:
            probe = probes.get(target, {})
            loss = finite_number(probe.get("loss"), maximum=100)
            avg = finite_number(probe.get("avg"), maximum=60000)
            if (
                loss is not None
                and probe.get("error") is None
                and type(probe.get("rc")) is int
                and probe.get("rc") == (1 if loss == 100 else 0)
                and (probe.get("avg") is None if loss == 100 else avg is not None)
            ):
                points[target] = _point(target, stamp, avg, loss)

    conflicts = {}
    age = network_age(runtime)
    network = _data(runtime.network, now, age)
    gateway = _data(runtime.gateway, now, 20)
    for role in _ROLES:
        wan = getattr(network, role, None)
        protocol = getattr(gateway, role, None)
        if protocol is not None and not _fresh(protocol.observed_at, now, 20):
            protocol = None
        if wan is None or not _fresh(wan.observed_at, now, age):
            continue
        link = wan.link_up if type(wan.link_up) is bool else None
        carrier = protocol.link_up if protocol else None
        replies = protocol and (protocol.ipv4_probe is True or protocol.ipv6_probe is True)
        stamp = wan.observed_at.timestamp()
        # A conflicting role-specific observer expiring cannot rehabilitate
        # the same sample. Monitoring ICMP uses its own host and interface.
        if (
            prior_conflicts.get(role) == stamp
            or (link is not None and carrier is not None and link != carrier)
            or ((link is False or carrier is False) and replies)
        ):
            conflicts[role] = stamp
            link = None
        latency = finite_number(wan.latency_ms)
        if wan.link_up is not None or latency is not None:
            points[role] = _point(role, stamp, latency, link=link)
    return points, conflicts


def _client_loss(runtime, snapshot, now) -> bool | None:
    """Return None if loss is real but client activity cannot be established."""
    row = snapshot.get("row", {})
    uncertain = False
    if (
        _source(snapshot, "api", now)
        and _source(snapshot, "probe", now)
        and row.get("port", {}).get("up") is True
        and not row.get("planned_link_test")
        and not snapshot["engine"].get("expected_power_off")
    ):
        loss = finite_number(row.get("probes", {}).get("lan", {}).get("loss"), maximum=100)
        if loss is not None and loss > 0:
            # Partial replies establish activity. With total loss, recheck
            # the heartbeat now, since it can expire between coordinator polls.
            agent = row.get("windows", {}).get("agent")
            heartbeat = agent.get("last_keepalive") if isinstance(agent, dict) else None
            if loss < 100 or _fresh(heartbeat, now, 90):
                return True
            uncertain = True

    probes = _data(runtime.client_probes, now, 20)
    clients = _data(runtime.clients, now, 75) if probes else None
    if probes and clients:
        for key, probe in probes.probes.items():
            client = clients.clients.get(key)
            if (
                probes.identity_verified.get(key) is True
                and client
                and client.online
                and not client.port_ambiguous
                and _fresh(client.observed_at, now, 75)
                and _fresh(probe.observed_at, now, 20)
                and probe.loss is not None
                and probe.loss > 0
            ):
                return True
    return None if uncertain else False


def _indication(runtime, snapshot, points, conflict, now):
    """Describe possible locations only. A single target cannot identify an ISP fault."""
    if conflict:
        return {"area": "unknown", "evidence": ["conflict"]}
    down = [role + "_down" for role in _ROLES if points.get(role, {}).get("link_up") is False]
    if down:
        return {"area": "router", "evidence": down}

    wan = [points[key] for key in _TARGETS if key in points]
    complete = len(wan) == 2
    loss = complete and all(p["loss_pct"] > 0 for p in wan)
    slow = complete and all(p["latency_ms"] is not None and p["latency_ms"] > 80 for p in wan)
    clear = complete and all(p["loss_pct"] == 0 and p["latency_ms"] <= 80 for p in wan)
    if loss or slow:
        if runtime.network is not None and not any(
            points.get(role, {}).get("link_up") is True for role in _ROLES
        ):
            return {"area": "unknown", "evidence": ["incomplete"]}
        return {"area": "upstream", "evidence": ["wan_loss" if loss else "wan_latency"]}

    dns = [
        result.get("ok")
        for name, result in zip(
            ("dns_primary", "dns_secondary"),
            snapshot.get("row", {}).get("dns", {}).values(),
            strict=False,
        )
        if _source(snapshot, name, now) and type(result.get("ok")) is bool
    ]
    client = _client_loss(runtime, snapshot, now)
    if client is None:
        return {"area": "unknown", "evidence": ["incomplete"]}
    if False in dns and (clear or True in dns) and not client:
        return {"area": "dns", "evidence": ["dns_failed"]}
    if clear and client and False not in dns:
        return {"area": "client", "evidence": ["client_loss"]}

    work = runtime.work_probes
    if (
        work
        and work.last_update_success
        and work.data
        and any(
            _fresh(row.observed_at, now, 150) and row.http_ok is False for row in work.data.values()
        )
    ):
        return {"area": "unknown", "evidence": ["endpoint_failure"]}
    if clear and False not in dns and not client:
        return {"area": "none", "evidence": []}
    return {"area": "unknown", "evidence": ["incomplete"]}


def quality_summary(runtime: RuntimeData, now: datetime, hours: int = 24) -> dict:
    """Admin view. Persisted observations are never evidence for a current diagnosis."""
    stamp = now.timestamp()
    snapshot = _monitoring(runtime, stamp)
    history = runtime.quality
    points, conflict = _measurements(runtime, snapshot, stamp, history.conflicts if history else {})
    return {
        "current": [p for p in points.values() if not _gap(p)],
        "history": history.rows(stamp, hours) if history else [],
        "indication": _indication(runtime, snapshot, points, conflict, stamp),
    }


def _empty_series():
    return {key: deque(maxlen=_LIMIT) for key in _SOURCES}


def _gap(row):
    return all(row[key] is None for key in ("latency_ms", "loss_pct", "link_up"))


def _restore(rows):
    """Reject unexpected fields, types and out-of-order data before any readback."""
    if not isinstance(rows, list) or len(rows) > _LIMIT * len(_SOURCES):
        raise ValueError
    series = _empty_series()
    fields = _point("", 0).keys()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != fields or row["source"] not in _SOURCES:
            raise ValueError
        source, stamp = row["source"], row["time"]
        latency, loss, link = row["latency_ms"], row["loss_pct"], row["link_up"]
        if (
            finite_number(stamp) is None
            or (latency is not None and finite_number(latency) is None)
            or (loss is not None and finite_number(loss, maximum=100) is None)
            or (link is not None and type(link) is not bool)
            or (source in _ROLES and loss is not None)
            or (
                source in _TARGETS
                and not _gap(row)
                and (link is not None or loss is None or (loss == 100) != (latency is None))
            )
        ):
            raise ValueError
        if len(series[source]) >= _LIMIT or (series[source] and series[source][-1]["time"] > stamp):
            raise ValueError
        series[source].append(row)
    return series


class QualityHistory:
    """Bounded private per-entry store. No independent polling or raw payloads."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        if not isinstance(entry_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", entry_id):
            raise ValueError("Invalid quality history identity")
        self._hass = hass
        self._store = Store(
            hass,
            1,
            f"{DOMAIN}.quality.{entry_id}",
            private=True,
            atomic_writes=True,
            serialize_in_event_loop=False,
        )
        self._series = _empty_series()
        self.conflicts: dict[str, float] = {}
        self._last_seen = {}
        self._remove = []
        self._writable = False
        self._save_at = 0.0

    async def async_start(self, runtime: RuntimeData) -> None:
        try:
            stored = await self._store.async_load()
            if stored is not None:
                self._series = await self._hass.async_add_executor_job(_restore, stored)
        except (HomeAssistantError, OSError, ValueError, TypeError, KeyError, NotImplementedError):
            # Keep a newer or unreadable store intact. Current observations still work.
            runtime.setup_issues["quality"] = "StorageUnavailable"
            _LOGGER.warning("WAN quality history is available in memory only")
        else:
            self._writable = True

        @callback
        def capture():
            now = dt_util.utcnow().timestamp()
            points, conflicts = _measurements(
                runtime, _monitoring(runtime, now), now, self.conflicts
            )
            self.conflicts.update(conflicts)
            changed = self._prune(now)
            for source in _SOURCES:
                age = network_age(runtime) if source in _ROLES else 45
                if self._record(source, points.get(source), now, age):
                    changed = True
            if changed:
                self._schedule_save(now)

        @callback
        def expire(instant):
            # Repeated coordinator failures can stop producing callbacks.
            if self._prune(instant.timestamp()):
                self._schedule_save(instant.timestamp())

        try:
            for coordinator in (
                runtime.network,
                runtime.gateway,
                runtime.monitoring.incidents if runtime.monitoring else None,
            ):
                if coordinator is not None:
                    self._remove.append(coordinator.async_add_listener(capture))
            self._remove.append(
                async_track_time_interval(self._hass, expire, timedelta(seconds=_BUCKET))
            )
            capture()
        except Exception:
            self._unsubscribe()
            self._writable = False
            raise

    def _schedule_save(self, now):
        if not self._writable:
            return
        # Coalesce updates without postponing saves indefinitely. The executor
        # sees a frozen snapshot and HA flushes any pending write at stop.
        frozen = self.rows(now)
        clock = self._hass.loop.time()
        delay = max(0, self._save_at - clock)
        if delay == 0:
            self._save_at = clock + _BUCKET
        self._store.async_delay_save(lambda: frozen, delay)

    def _prune(self, now):
        changed = False
        for source, series in self._series.items():
            while series and series[0]["time"] < now - _DAY:
                series.popleft()
                changed = True
            while series and series[-1]["time"] > now:
                series.pop()
                self._last_seen.pop(source, None)
                changed = True
        return changed

    def _record(self, source, point, now, age):
        series = self._series[source]
        previous = self._last_seen.get(source)
        if point is not None and series:
            last = series[-1]
            stamp = point["time"]
            if last["link_up"] is not None and point["link_up"] is None:
                # The gateway may contradict a controller sample after capture.
                # Replace that sample, or append its correction if only an
                # earlier peak survived downsampling in the same window.
                if last["time"] == stamp:
                    series[-1] = point
                    return True
                if previous == stamp and last["time"] < stamp:
                    series.append(point)
                    return True
            if last["time"] == stamp and not _gap(last):
                return False
        if point is None or _gap(point):
            self._last_seen.pop(source, None)
            if series and not _gap(series[-1]):
                series.append(_point(source, now))
                return True
            return False
        stamp = point["time"]
        if (series and stamp < series[-1]["time"]) or (previous is not None and stamp <= previous):
            return False
        if series and not _gap(series[-1]) and (previous is None or stamp - previous > age):
            # Never bridge a restart or missed observation window.
            series.append(_point(source, stamp))
        self._last_seen[source] = stamp
        if series:
            last = series[-1]
            if (
                stamp // _BUCKET == last["time"] // _BUCKET
                and last["link_up"] is point["link_up"]
                and (last["latency_ms"] is None) == (point["latency_ms"] is None)
                and not _gap(last)
            ):
                # Retain one real sample, prioritizing loss and then peak RTT.
                # Complete loss has no RTT and stays separate from a recovery.
                if (point["loss_pct"], point["latency_ms"]) <= (
                    last["loss_pct"],
                    last["latency_ms"],
                ):
                    return False
                series[-1] = point
                return True
        series.append(point)
        return True

    def rows(self, now, hours=24):
        start = now - min(24, hours) * 3600
        return sorted(
            (
                dict(row)
                for values in self._series.values()
                for row in values
                if start <= row["time"] <= now
            ),
            key=lambda row: row["time"],
        )

    def _unsubscribe(self):
        while self._remove:
            self._remove.pop()()

    async def async_shutdown(self) -> None:
        self._unsubscribe()
        if self._writable:
            try:
                await self._store.async_save(self.rows(dt_util.utcnow().timestamp()))
            except (HomeAssistantError, OSError):
                _LOGGER.warning("Unable to save WAN quality history")

    async def async_remove(self) -> None:
        await self._store.async_remove()
