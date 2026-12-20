"""Read-only, administrator-scoped snapshot of one loaded integration entry."""

import probatio

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .network.quality import network_age, quality_summary
from .runtime import RuntimeData


def _state(ok, stamp, now, max_age):
    if ok is False:
        return "error"
    if ok is None or stamp is None:
        return "pending"
    return "ok" if 0 <= now - stamp <= max_age else "stale"


def read_health(runtime: RuntimeData, now: float):
    """Report transport freshness separately from each observer's validation."""
    status = runtime.unifi_reads.status() if runtime.unifi_reads else {}
    clients = runtime.clients is not None or runtime.monitoring is not None
    device_age = network_age(runtime)
    if clients:
        device_age = min(device_age or 75, 75)
    limits = {
        "devices": device_age,
        "clients": 75 if clients or runtime.wifi is not None else None,
    }
    if routes := runtime.routes:
        limits["routes"] = 2 * routes.normal_interval.total_seconds()
        status["routes"] = {
            "ok": routes.backend.route_read_ok,
            "last_success": routes.backend.last_route_read,
        }
    result = {}
    for key, limit in limits.items():
        read = status.get(key, {})
        stamp = read.get("last_success")
        result[key] = {
            "state": _state(read.get("ok"), stamp, now, limit) if limit else "disabled",
            "last_success": stamp if stamp is not None and 0 <= stamp <= now else None,
        }
    return result


def _feature(runtime, key, now, max_age=75):
    coordinator = getattr(runtime, key)
    if coordinator is None:
        state = "error" if key in runtime.setup_issues else "disabled"
        return {"state": state, "observed_at": None}
    data = coordinator.data
    stamp = data.observed_at.timestamp() if data is not None else None
    return {
        "state": _state(coordinator.last_update_success, stamp, now, max_age),
        "observed_at": stamp,
    }


def _wan(network, role, links):
    wan = getattr(network.data, role)
    if wan is None:
        return None
    return {
        "label": network.settings.get(f"network_{role}_label"),
        "link_up": links.get(role),
        "availability_pct": wan.availability_pct,
        "latency_ms": wan.latency_ms,
        "download_mbit_s": wan.download_mbit_s,
        "upload_mbit_s": wan.upload_mbit_s,
    }


def _routes(runtime, now):
    routes = runtime.routes
    if routes is None:
        return _feature(runtime, "routes", now)
    plan = routes.overview or {}
    stamp = plan.get("observed_at")
    state = _state(
        routes.last_update_success, stamp, now, 2 * routes.normal_interval.total_seconds()
    )
    if routes.lock.locked():
        state = "pending"
    if state == "ok":
        return {"state": state, **plan}
    result = {"state": state, "observed_at": stamp}
    if routes.write_blocked:
        result["mode"] = "review_required"
    return result


def overview(entry):
    """Read in-memory observations only. Never refresh a coordinator from the UI."""
    runtime = entry.runtime_data
    instant = dt_util.utcnow()
    now = instant.timestamp()
    quality = quality_summary(runtime, now=instant)
    network = _feature(runtime, "network", now, network_age(runtime))
    if network["state"] == "ok":
        links = {row["source"]: row["link_up"] for row in quality["current"]}
        for role in ("primary", "secondary"):
            network[role] = _wan(runtime.network, role, links)
    clients = _feature(runtime, "clients", now)
    if clients["state"] == "ok":
        watched = runtime.clients.data.clients.values()
        clients.update(total=len(watched), online=sum(row.online for row in watched))
    wifi = _feature(runtime, "wifi", now)
    if wifi["state"] == "ok":
        stations = runtime.wifi.data.clients
        aps = {row.ap_mac for row in stations}
        wifi.update(total=len(stations), access_points=None if None in aps else len(aps))
    return {
        "title": entry.title,
        "time": now,
        "api": read_health(runtime, now),
        "network": network,
        "clients": clients,
        "wifi": wifi,
        "routes": _routes(runtime, now),
        **quality,
    }


def _loaded(entry):
    return (
        entry is not None
        and entry.domain == DOMAIN
        and entry.state is ConfigEntryState.LOADED
        and getattr(entry, "runtime_data", None) is not None
    )


def register_overview_api(hass):
    @websocket_api.require_admin
    @websocket_api.websocket_command(
        {
            "type": f"{DOMAIN}/network_overview",
            probatio.Optional("entry_id"): probatio.All(str, probatio.Length(min=1, max=128)),
        }
    )
    @callback
    def network_overview(hass, connection, msg):
        if "entry_id" not in msg:
            entries = [
                {"entry_id": entry.entry_id, "title": entry.title}
                for entry in hass.config_entries.async_entries(DOMAIN)
                if _loaded(entry)
            ]
            connection.send_result(msg["id"], {"entries": entries})
            return
        entry = hass.config_entries.async_get_entry(msg["entry_id"])
        if not _loaded(entry):
            connection.send_error(msg["id"], "not_available", "Network overview is not loaded")
            return
        connection.send_result(msg["id"], overview(entry))

    websocket_api.async_register_command(hass, network_overview)
