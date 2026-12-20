"""Compare independent and shared polling with real HA coordinators and fixture I/O."""

import asyncio
from collections import Counter
from datetime import timedelta
import tempfile
import unittest
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from tests_ha import CONNECTION
from custom_components.service_route_sync.backends.gateway_ssh import GatewaySSHConfig
from custom_components.service_route_sync.backends.unifi import UniFiBackend
from custom_components.service_route_sync.backends.unifi_reads import UniFiReads
from custom_components.service_route_sync.clients.client_coordinator import ClientCoordinator
from custom_components.service_route_sync.monitoring import monitoring_runtime
from custom_components.service_route_sync.network.network_coordinator import NetworkCoordinator
from custom_components.service_route_sync.runtime import RuntimeData
from custom_components.service_route_sync.wifi.wifi_coordinator import (
    observe_wireless,
    prepare_wifi,
)


class SharedPollingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.hass = HomeAssistant(directory)
        self.addAsyncCleanup(self.hass.async_stop, force=True)
        self.settings = {
            **CONNECTION,
            "network_gateway_id": "gateway",
            "client_profiles": [{"id": "laptop", "macs": ["02:00:00:00:00:01"]}],
            "monitoring_profile": {"id": "monitor", "macs": ["02:00:00:00:00:02"]},
            "monitoring_gateway_host": "192.0.2.2",
            "monitoring_dsl_key_id": "a" * 32,
            "monitoring_pc_key_id": "b" * 32,
            "monitoring_dns_servers": ["192.168.1.1", "192.168.1.2"],
        }
        self.entry = ConfigEntry(
            data=self.settings,
            options={},
            domain="service_route_sync",
            title="Fixture",
            unique_id="fixture",
            version=2,
            minor_version=1,
            source="user",
            discovery_keys={},
            subentries_data=[],
            state=ConfigEntryState.SETUP_IN_PROGRESS,
        )
        self.rows = {
            "/stat/device": [
                {"_id": "gateway", "mac": "02:00:00:00:00:03", "state": 1, "wan1": {"up": True}}
            ],
            "/stat/sta": [
                {
                    "mac": "02:00:00:00:00:01",
                    "is_wired": False,
                    "last_seen": dt_util.utcnow().timestamp(),
                }
            ],
        }
        self.clock = self.enterContext(
            patch(
                "custom_components.service_route_sync.backends.unifi_reads.monotonic",
                return_value=0,
            )
        )
        self.api = self.enterContext(patch.object(UniFiBackend, "_key_request"))
        self.api.side_effect = lambda request: {"data": self.rows[request.path]}

    async def runtime(self, shared):
        hass, entry, settings = self.hass, self.entry, self.settings
        reads = UniFiReads(hass, settings) if shared else None
        runtime = RuntimeData(unifi_reads=reads)
        self.addAsyncCleanup(runtime.shutdown)
        runtime.network = NetworkCoordinator(hass, entry, reads=reads)
        runtime.clients = ClientCoordinator(hass, entry, settings["client_profiles"], reads=reads)
        runtime.wifi = prepare_wifi(hass, entry, settings, reads=reads)
        with (
            patch.object(GatewaySSHConfig, "validate_files"),
            patch.object(monitoring_runtime, "same_pinned_gateway", return_value=True),
        ):
            runtime.monitoring = await monitoring_runtime.prepare_monitoring(
                hass, entry, settings, reads=reads
            )
        return runtime

    async def minute(self, shared, offsets=(0, 0, 0, 0)):
        runtime = await self.runtime(shared)
        self.api.reset_mock()
        coordinators = (runtime.network, runtime.clients, runtime.wifi, runtime.monitoring.clients)
        intervals = [int(c.update_interval.total_seconds()) for c in coordinators]
        self.assertEqual(intervals, [10, 30, 30, 30])
        for second in range(60):
            self.clock.return_value = second
            due = []
            for coordinator, interval, start in zip(coordinators, intervals, offsets, strict=True):
                if second == start:
                    # Entry startup refreshes its features in sequence.
                    await coordinator.async_config_entry_first_refresh()
                elif second > start and not (second - start) % interval:
                    due.append(coordinator)
            if due:
                await asyncio.gather(*(coordinator.async_refresh() for coordinator in due))
        self.assertTrue(all(c.last_update_success for c in coordinators))
        self.assertTrue(runtime.network.data.primary.link_up)
        self.assertEqual(len(runtime.wifi.data.clients), 1)
        self.assertEqual(set(runtime.clients.data.clients), {"laptop"})
        self.assertTrue(runtime.clients.data.clients["laptop"].online)
        self.assertEqual(set(runtime.monitoring.clients.data.clients), {"monitor"})
        self.assertFalse(runtime.monitoring.clients.data.clients["monitor"].online)
        return Counter(
            (call.args[0].method, call.args[0].path) for call in self.api.await_args_list
        )

    async def test_one_aligned_minute_reduces_sixteen_api_calls_to_eight(self):
        self.assertEqual(
            await self.minute(False), {("get", "/stat/device"): 10, ("get", "/stat/sta"): 6}
        )
        self.assertEqual(
            await self.minute(True), {("get", "/stat/device"): 6, ("get", "/stat/sta"): 2}
        )

    async def test_staggered_polls_never_reuse_a_three_second_old_read(self):
        # WAN at 0, clients at 3, Monitoring at 6 and Wi-Fi at 9 seconds.
        self.assertEqual(
            await self.minute(True, offsets=(0, 3, 9, 6)),
            {("get", "/stat/device"): 10, ("get", "/stat/sta"): 6},
        )

    async def test_reuse_keeps_observation_time_and_device_failure_isolated(self):
        runtime = await self.runtime(True)
        network, clients, wifi = runtime.network, runtime.clients, runtime.wifi
        for coordinator in (network, clients, wifi):
            await coordinator.async_config_entry_first_refresh()
            original = coordinator.data.observed_at
            await coordinator.async_refresh()
            self.assertEqual(coordinator.data.observed_at, original)
        self.assertEqual(self.api.await_count, 2)
        last_good = clients.data
        self.clock.return_value = 30
        self.rows["/stat/device"] = None
        await asyncio.gather(network.async_refresh(), clients.async_refresh(), wifi.async_refresh())
        self.assertFalse(network.last_update_success)
        self.assertFalse(clients.last_update_success)
        self.assertIs(clients.data, last_good)
        self.assertTrue(wifi.last_update_success)
        self.assertTrue(runtime.unifi_reads.status()["clients"]["ok"])
        self.assertFalse(runtime.unifi_reads.status()["devices"]["ok"])
        self.rows["/stat/device"] = []
        await clients.async_refresh()
        self.assertTrue(clients.last_update_success)
        self.assertTrue(runtime.unifi_reads.status()["devices"]["ok"])

    async def test_each_table_uses_its_own_clock_near_last_seen_boundary(self):
        runtime = await self.runtime(True)
        start = dt_util.utcnow()
        mac = self.rows["/stat/sta"][0]["mac"]
        for skew in (-1.5, 1.5):
            devices_at = start + timedelta(seconds=skew)
            device_stamp = devices_at.timestamp()
            device = {
                "mac": "02:00:00:00:00:03",
                "last_seen": device_stamp,
                "port_table": [
                    {"port_idx": 1, "last_connection": {"mac": mac, "last_seen": device_stamp}}
                ],
            }
            for delta, expected in ((-119, True), (1, False)):
                rows = [{"mac": mac, "is_wired": False, "last_seen": start.timestamp() + delta}]
                with (
                    patch.object(runtime.unifi_reads, "read_clients", return_value=(rows, start)),
                    patch.object(
                        runtime.unifi_reads, "read_devices", return_value=([device], devices_at)
                    ),
                ):
                    snapshot = await runtime.clients._async_update_data()
                    wifi = await runtime.wifi._async_update_data()
                client = snapshot.clients["laptop"]
                self.assertEqual(client.online, expected)
                self.assertEqual(bool(wifi.clients), expected)
                self.assertIsNotNone(client.port)
                self.assertEqual(client.observed_at, min(start, devices_at))
                self.assertEqual(snapshot.observed_at, client.observed_at)

    async def test_sibling_cancellation_does_not_report_two_api_failures(self):
        runtime = await self.runtime(True)
        await runtime.clients.async_refresh()
        status = runtime.unifi_reads.status()
        self.clock.return_value = 30
        started = asyncio.Event()

        async def fail_station_request(request):
            if request.path == "/stat/sta":
                await started.wait()
                return {"meta": {"rc": "error"}, "data": []}
            started.set()
            await asyncio.Future()

        self.api.side_effect = fail_station_request
        await asyncio.wait_for(runtime.clients.async_refresh(), timeout=2)
        self.assertFalse(runtime.clients.last_update_success)
        self.assertFalse(runtime.unifi_reads.status()["clients"]["ok"])
        self.assertEqual(runtime.unifi_reads.status()["devices"], status["devices"])

    async def test_shutdown_during_wifi_processing_does_not_queue_a_history_write(self):
        runtime = await self.runtime(True)
        submit = self.hass.async_add_executor_job

        async def shutdown_during_scan(function, *args):
            result = await submit(function, *args)
            if function is observe_wireless:
                await runtime.shutdown()
            return result

        with (
            patch.object(self.hass, "async_add_executor_job", side_effect=shutdown_during_scan),
            patch.object(runtime.wifi.history, "record") as record,
        ):
            await runtime.wifi.async_refresh()
            record.assert_not_called()
        self.assertIsInstance(runtime.wifi.last_exception, asyncio.CancelledError)
        self.assertIsNone(runtime.wifi.data)
