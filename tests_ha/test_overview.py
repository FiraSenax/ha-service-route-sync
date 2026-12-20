"""Authorization, freshness and data minimization for the network overview."""

from datetime import timedelta
import json
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import probatio

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.util import dt as dt_util

from tests_ha import CONNECTION
from custom_components.service_route_sync import async_setup_entry, async_unload_entry
from custom_components.service_route_sync.backends.unifi import UniFiBackend
from custom_components.service_route_sync.diagnostics import async_get_config_entry_diagnostics
from custom_components.service_route_sync.network.network import parse_gateway
from custom_components.service_route_sync.overview import register_overview_api
from custom_components.service_route_sync.runtime import RuntimeData


class OverviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hass = HomeAssistant(directory.name)
        self.addAsyncCleanup(self.hass.async_stop, force=True)
        self.now = dt_util.utcnow()
        self.enterContext(
            patch(
                "custom_components.service_route_sync.overview.dt_util.utcnow",
                return_value=self.now,
            )
        )
        self.runtime = RuntimeData()
        self.entry = SimpleNamespace(
            title="Home",
            entry_id="test",
            domain="service_route_sync",
            state=ConfigEntryState.LOADED,
            data={"unifi_api_key": "privatekey"},
            runtime_data=self.runtime,
        )
        self.hass.config_entries = SimpleNamespace(
            async_get_entry=Mock(return_value=self.entry),
            async_entries=Mock(return_value=[self.entry]),
        )
        register_overview_api(self.hass)
        self.message = {"id": 7, "type": "service_route_sync/network_overview"}
        self.handler, self.schema = self.hass.data["websocket_api"][self.message["type"]]
        self.connection = SimpleNamespace(
            user=SimpleNamespace(is_admin=True), send_result=Mock(), send_error=Mock()
        )

    def request(self, **fields):
        self.connection.send_result.reset_mock()
        self.handler(self.hass, self.connection, self.schema({**self.message, **fields}))
        if self.connection.send_result.called:
            return self.connection.send_result.call_args.args[1]
        return None

    def snapshot(self):
        return self.request(entry_id="test")

    async def test_real_coordinators_share_initial_reads_and_card_never_polls(self):
        entry = ConfigEntry(
            domain="service_route_sync",
            title="Fixture",
            unique_id="fixture",
            version=2,
            minor_version=1,
            source="user",
            discovery_keys={},
            subentries_data=[],
            state=ConfigEntryState.SETUP_IN_PROGRESS,
            options={},
            data={
                **CONNECTION,
                "network_enabled": True,
                "network_gateway_id": "example",
                "client_profiles": [{"id": "laptop", "macs": ["02:00:00:00:00:01"]}],
                "wifi_history_enabled": True,
            },
        )
        self.hass.config_entries.async_forward_entry_setups = AsyncMock()
        self.hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        self.hass.config_entries.async_get_entry.return_value = entry
        rows = {
            "/stat/device": [
                {
                    "_id": "example",
                    "mac": "02:00:00:00:00:02",
                    "state": 1,
                    "wan1": {"up": True, "latency": 11},
                }
            ],
            "/stat/sta": [
                {"mac": "02:00:00:00:00:01", "is_wired": False, "last_seen": self.now.timestamp()}
            ],
        }
        with patch.object(
            UniFiBackend, "_key_request", side_effect=lambda request: {"data": rows[request.path]}
        ) as read:
            # Use the same real clock for transport completion and the overview.
            with patch(
                "custom_components.service_route_sync.backends.unifi_reads.datetime"
            ) as clock:
                clock.now.return_value = self.now
                self.assertTrue(await async_setup_entry(self.hass, entry))
            try:
                object.__setattr__(entry, "state", ConfigEntryState.LOADED)
                self.assertEqual(read.await_count, 2)
                result = self.request(entry_id=entry.entry_id)
                self.assertEqual(result["network"]["primary"]["latency_ms"], 11)
                self.assertTrue(result["network"]["primary"]["link_up"])
                self.assertEqual(result["clients"]["online"], 1)
                self.assertEqual(result["wifi"]["total"], 1)
                self.assertEqual(result["history"][0]["latency_ms"], 11)
                self.assertEqual(result["api"]["devices"]["state"], "ok")
                self.assertNotIn("02:00:00", json.dumps(result))
                self.assertEqual(result, self.request(entry_id=entry.entry_id))
                self.assertEqual(read.await_count, 2)
            finally:
                self.assertTrue(await async_unload_entry(self.hass, entry))

    def test_only_admins_can_list_sources_or_read_data(self):
        for user in (None, SimpleNamespace(is_admin=False)):
            self.connection.user = user
            with self.assertRaises(Unauthorized):
                self.request()
            with self.assertRaises(Unauthorized):
                self.snapshot()
        self.hass.config_entries.async_entries.assert_not_called()
        self.hass.config_entries.async_get_entry.assert_not_called()

    def test_schema_rejects_bad_entry_ids_and_write_parameters(self):
        for extra in (
            {"entry_id": True},
            {"entry_id": ""},
            {"entry_id": "x" * 129},
            {"refresh": True},
        ):
            with self.assertRaises(probatio.Invalid):
                self.request(**extra)

    def test_discovery_only_returns_loaded_entries_without_observations(self):
        self.hass.config_entries.async_entries.return_value = [
            self.entry,
            SimpleNamespace(domain="other"),
            SimpleNamespace(domain=self.entry.domain, state=ConfigEntryState.NOT_LOADED),
        ]
        self.assertEqual(self.request(), {"entries": [{"entry_id": "test", "title": "Home"}]})
        self.hass.config_entries.async_entries.assert_called_once_with("service_route_sync")
        for entry in (None, *self.hass.config_entries.async_entries.return_value[1:]):
            self.hass.config_entries.async_get_entry.return_value = entry
            self.assertIsNone(self.snapshot())
            self.assertEqual(self.connection.send_error.call_args.args[1], "not_available")

    def test_disabled_failed_and_initial_sources_are_distinct(self):
        self.runtime.setup_issues["wifi"] = "OSError"
        self.runtime.clients = SimpleNamespace(data=None, last_update_success=True)
        result = self.snapshot()
        self.assertEqual(result["network"]["state"], "disabled")
        self.assertEqual(result["routes"]["state"], "disabled")
        self.assertEqual(result["wifi"]["state"], "error")
        self.assertEqual(result["clients"]["state"], "pending")
        self.assertEqual(result["api"]["devices"]["state"], "pending")
        self.runtime.clients = None
        self.assertEqual(self.snapshot()["api"]["clients"]["state"], "disabled")

    async def test_health_is_per_endpoint_and_omits_controller_data(self):
        stamp = self.now.timestamp()
        self.runtime.unifi_reads = SimpleNamespace(
            status=Mock(
                return_value={
                    "devices": {"ok": True, "last_success": stamp - 5},
                    "clients": {"ok": False, "last_success": stamp - 31},
                }
            )
        )
        self.runtime.network = SimpleNamespace(
            settings={"network_primary_label": "Cable"},
            data=parse_gateway({"wan1": {"latency": 0, "availability": 99}}, self.now),
            last_update_success=True,
            update_interval=timedelta(seconds=10),
        )
        self.runtime.clients = SimpleNamespace(
            data=SimpleNamespace(
                observed_at=self.now,
                clients={
                    "privateuser": SimpleNamespace(online=True),
                    "other": SimpleNamespace(online=False),
                },
            ),
            last_update_success=True,
            profiles=["privateuser", "other"],
        )
        self.runtime.wifi = SimpleNamespace(
            data=SimpleNamespace(
                observed_at=self.now, clients=[SimpleNamespace(ap_mac="privatemac")] * 3
            ),
            last_update_success=True,
            history=None,
        )
        result = self.snapshot()
        self.assertIsNone(result["network"]["secondary"])
        self.assertEqual(result["network"]["primary"]["label"], "Cable")
        self.assertIsNone(result["network"]["primary"]["link_up"])
        self.assertEqual(result["network"]["primary"]["latency_ms"], 0)
        self.assertEqual(result["api"]["devices"]["state"], "ok")
        self.assertEqual(result["api"]["clients"], {"state": "error", "last_success": stamp - 31})
        self.assertEqual((result["clients"]["online"], result["clients"]["total"]), (1, 2))
        self.assertEqual((result["wifi"]["total"], result["wifi"]["access_points"]), (3, 1))
        diagnostics = await async_get_config_entry_diagnostics(self.hass, self.entry)
        self.assertEqual(diagnostics["unifi_reads"], result["api"])
        self.assertNotIn("private", json.dumps([result, diagnostics]))
        self.runtime.unifi_reads.status.return_value["clients"].update(ok=True, last_success=stamp)
        self.assertEqual(self.snapshot()["api"]["clients"]["state"], "ok")
        self.runtime.wifi.data.clients.append(SimpleNamespace(ap_mac=None))
        self.assertIsNone(self.snapshot()["wifi"]["access_points"])

    def test_failed_or_stale_refreshes_cannot_look_like_empty_observations(self):
        self.runtime.wifi = SimpleNamespace(
            data=SimpleNamespace(observed_at=self.now, clients=[]), last_update_success=True
        )
        self.assertEqual(self.snapshot()["wifi"]["total"], 0)
        self.runtime.wifi.last_update_success = False
        self.assertEqual(self.snapshot()["wifi"]["state"], "error")
        self.assertNotIn("total", self.snapshot()["wifi"])
        self.runtime.wifi.last_update_success = True
        for offset in (-76, 1):
            stamp = self.now + timedelta(seconds=offset)
            self.runtime.wifi.data.observed_at = stamp
            self.runtime.unifi_reads = SimpleNamespace(
                status=Mock(
                    return_value={
                        "clients": {"ok": True, "last_success": stamp.timestamp()},
                    }
                )
            )
            result = self.snapshot()
            self.assertEqual(result["wifi"]["state"], "stale")
            self.assertEqual(result["api"]["clients"]["state"], "stale")
            self.assertNotIn("total", result["wifi"])
