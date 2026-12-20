"""Fixture-only WAN evidence, private HA storage and coordinator lifecycle."""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant

from custom_components.service_route_sync.clients.client_metrics import ProbeObservation
from custom_components.service_route_sync.monitoring.monitoring_engine import pc_monitoring_status
from custom_components.service_route_sync.network.network import parse_gateway
from custom_components.service_route_sync.network.quality import QualityHistory, quality_summary
from custom_components.service_route_sync.probes.work_probes import WorkProbe
from custom_components.service_route_sync.runtime import RuntimeData

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


class Coordinator:
    def __init__(self, data):
        self.data = data
        self.last_update_success = True
        self.update_interval = timedelta(seconds=10)
        self.listeners = []

    def async_add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def publish(self, data):
        self.data = data
        for listener in self.listeners:
            listener()


def network(**values):
    return Coordinator(parse_gateway({"wan1": values}, NOW))


def monitoring(losses=(0, 0), latency=12):
    probes = {
        target: {
            "loss": loss,
            "rc": 1 if loss == 100 else 0,
            "avg": None if loss == 100 else latency,
            "error": None,
        }
        for target, loss in zip(("wan_cf", "wan_google"), losses, strict=True)
    }
    coordinator = Coordinator({"pc_monitoring": "active"})
    coordinator.metrics_snapshot = {
        "observed_at": NOW.timestamp(),
        "wan": {"observed_at": NOW.timestamp(), "probes": probes},
        "sources": {
            key: {"ok": True, "observed_at": NOW.timestamp()}
            for key in ("probe", "dns_primary", "dns_secondary", "api")
        },
        "row": {
            "probes": probes,
            "port": {"up": True},
            "dns": {"private-resolver": {"ok": True}, "other": {"ok": True}},
        },
        "engine": {},
        "history": {"recent": [{"message": "private-event"}]},
    }
    return SimpleNamespace(incidents=coordinator)


def gateway(up, reply):
    sample = SimpleNamespace(observed_at=NOW, link_up=up, ipv4_probe=reply, ipv6_probe=None)
    return Coordinator(SimpleNamespace(observed_at=NOW, primary=sample, secondary=None))


class IndicationTests(unittest.TestCase):
    def test_controller_only_no_inferred_loss_or_outage(self):
        runtime = RuntimeData(network=network(latency=0, availability=0, up=0))
        summary = quality_summary(runtime, NOW)
        self.assertEqual(len(summary["current"]), 1)
        point = summary["current"][0]
        self.assertEqual(point["latency_ms"], 0)
        self.assertIsNone(point["loss_pct"])
        self.assertIsNone(point["link_up"])
        self.assertEqual(summary["indication"]["area"], "unknown")
        runtime.network = network(up=False)
        self.assertEqual(
            quality_summary(runtime, NOW)["indication"],
            {
                "area": "router",
                "evidence": ["primary_down"],
            },
        )
        runtime.network.last_update_success = False
        self.assertEqual(quality_summary(runtime, NOW)["current"], [])
        runtime.network.last_update_success = True
        for seconds in (-1, 21):
            stale = quality_summary(runtime, NOW + timedelta(seconds=seconds))
            self.assertEqual(stale["current"], [])
            self.assertEqual(stale["indication"]["area"], "unknown")

    def test_role_specific_conflicts_but_independently_configured_ping_path(self):
        runtime = RuntimeData(network=network(up=False, latency=3), monitoring=monitoring())
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "router")
        for up, reply in ((True, None), (None, True), (False, True)):
            runtime.gateway = gateway(up, reply)
            summary = quality_summary(runtime, NOW)
            self.assertEqual(summary["indication"], {"area": "unknown", "evidence": ["conflict"]})
            self.assertTrue(all(p["link_up"] is None for p in summary["current"]))

    def test_upstream_requires_two_valid_targets_and_no_unknown_carrier(self):
        runtime = RuntimeData(network=network(up=True), monitoring=monitoring((100, 33)))
        summary = quality_summary(runtime, NOW)
        self.assertEqual(summary["indication"], {"area": "upstream", "evidence": ["wan_loss"]})
        self.assertIsNone(summary["current"][0]["latency_ms"])
        self.assertEqual(summary["current"][0]["loss_pct"], 100)
        runtime.network = network(availability=100)
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "unknown")
        runtime.network = None
        runtime.monitoring = monitoring(latency=81)
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["evidence"], ["wan_latency"])
        runtime.monitoring = monitoring((100, 0))
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "unknown")
        for invalid in (
            {"rc": 2, "error": "probe_unavailable"},
            {"loss": False},
            {"loss": float("nan")},
            {"loss": 100, "avg": 0},
            {"rc": True},
            {"loss": 101},
        ):
            runtime.monitoring = monitoring((100, 100))
            runtime.monitoring.incidents.metrics_snapshot["row"]["probes"]["wan_cf"].update(invalid)
            summary = quality_summary(runtime, NOW)
            self.assertEqual(summary["indication"]["area"], "unknown")
            self.assertEqual([p["source"] for p in summary["current"]], ["wan_google"])

    def test_no_diagnosis_from_retained_stale_or_failed_sources(self):
        runtime = RuntimeData(monitoring=monitoring((100, 100)))
        coordinator = runtime.monitoring.incidents
        snapshot = coordinator.metrics_snapshot
        for field in (snapshot, snapshot["wan"]):
            for offset in (-46, 1):
                field["observed_at"] = NOW.timestamp() + offset
                self.assertEqual(quality_summary(runtime, NOW)["current"], [])
            field["observed_at"] = NOW.timestamp()
        coordinator.last_update_success = False
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "unknown")

    def test_wan_probe_time_is_independent_of_combined_lan_timestamp(self):
        runtime = RuntimeData(monitoring=monitoring((100, 100)))
        snapshot = runtime.monitoring.incidents.metrics_snapshot
        snapshot["sources"]["probe"]["observed_at"] -= 50
        snapshot["wan"]["observed_at"] -= 3
        result = quality_summary(runtime, NOW)
        self.assertEqual(result["indication"]["area"], "upstream")
        self.assertEqual([p["time"] for p in result["current"]], [NOW.timestamp() - 3] * 2)
        snapshot["wan"] = {}
        self.assertEqual(quality_summary(runtime, NOW)["current"], [])

    def test_dns_and_client_evidence_never_returns_private_payloads(self):
        runtime = RuntimeData(monitoring=monitoring())
        snapshot = runtime.monitoring.incidents.metrics_snapshot
        snapshot["row"]["dns"]["private-resolver"]["ok"] = False
        summary = quality_summary(runtime, NOW)
        self.assertEqual(summary["indication"], {"area": "dns", "evidence": ["dns_failed"]})
        self.assertNotIn("private", json.dumps(summary))
        snapshot["sources"]["dns_primary"]["ok"] = False
        snapshot["row"]["probes"]["lan"] = {"loss": 33}
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "client")
        snapshot["engine"]["expected_power_off"] = True
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "none")
        snapshot["engine"].clear()
        snapshot["row"]["planned_link_test"] = True
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "none")

    def test_partial_lan_replies_establish_activity_without_windows(self):
        runtime = RuntimeData(monitoring=monitoring())
        incidents = runtime.monitoring.incidents
        snapshot = incidents.metrics_snapshot
        row = snapshot["row"]
        row.update(api_ok=True, probe_ok=True)
        row["probes"]["lan"] = {"loss": 33, "avg": 4, "max": 7, "rc": 0}

        def indication():
            incidents.data["pc_monitoring"] = pc_monitoring_status(
                row, snapshot["engine"], NOW.timestamp()
            )
            return quality_summary(runtime, NOW)["indication"]

        self.assertEqual(indication(), {"area": "client", "evidence": ["client_loss"]})
        self.assertEqual(incidents.data["pc_monitoring"], "no_pc_evidence")
        for key in ("api", "probe"):
            snapshot["sources"][key]["observed_at"] -= 46
            self.assertNotEqual(indication()["area"], "client")
            snapshot["sources"][key]["observed_at"] = NOW.timestamp()
        row["planned_link_test"] = True
        self.assertNotEqual(indication()["area"], "client")
        row["planned_link_test"] = False
        snapshot["engine"]["expected_power_off"] = True
        self.assertNotEqual(indication()["area"], "client")
        snapshot["engine"].clear()
        row["port"]["up"] = False
        self.assertNotEqual(indication()["area"], "client")
        row["port"]["up"] = True
        row["probes"]["lan"] = {"loss": 100, "avg": None, "max": None, "rc": 1}
        self.assertEqual(indication()["area"], "unknown")
        row["windows"] = {"agent": {"last_keepalive": NOW.timestamp() - 3}}
        self.assertEqual(indication()["area"], "client")

    def test_total_lan_loss_needs_activity_at_the_time_of_the_overview(self):
        runtime = RuntimeData(monitoring=monitoring())
        incidents = runtime.monitoring.incidents
        snapshot = incidents.metrics_snapshot
        row = snapshot["row"]
        row.update(api_ok=True, probe_ok=True)
        row["probes"]["lan"] = {"loss": 100, "avg": None, "max": None, "rc": 1}
        row["windows"] = {"agent": {"last_keepalive": NOW.timestamp() - 89}}
        incidents.data["pc_monitoring"] = pc_monitoring_status(
            row, snapshot["engine"], NOW.timestamp()
        )
        self.assertEqual(incidents.data["pc_monitoring"], "active")
        for offset, area in ((0, "client"), (1, "client"), (2, "unknown")):
            now = NOW + timedelta(seconds=offset)
            self.assertEqual(quality_summary(runtime, now)["indication"]["area"], area)
        row["windows"]["agent"] = None
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "unknown")

    def test_verified_online_client_and_https_failure_are_separate_evidence(self):
        runtime = RuntimeData(monitoring=monitoring())
        client = SimpleNamespace(online=True, observed_at=NOW, port_ambiguous=False)
        runtime.clients = Coordinator(SimpleNamespace(observed_at=NOW, clients={"private": client}))
        runtime.client_probes = Coordinator(
            SimpleNamespace(
                observed_at=NOW,
                identity_verified={"private": True},
                probes={"private": ProbeObservation(NOW, 33, 5, 6)},
            )
        )
        result = quality_summary(runtime, NOW)
        self.assertEqual(result["indication"]["area"], "client")
        self.assertNotIn("private", json.dumps(result))
        runtime.client_probes.data.identity_verified["private"] = False
        self.assertEqual(quality_summary(runtime, NOW)["indication"]["area"], "none")
        runtime.work_probes = Coordinator({"m365-login": WorkProbe(NOW, False, 0, False)})
        self.assertEqual(
            quality_summary(runtime, NOW)["indication"],
            {"area": "unknown", "evidence": ["endpoint_failure"]},
        )


class QualityHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hass = HomeAssistant(directory.name)
        self.addAsyncCleanup(self.hass.async_stop, force=True)
        self.clock = self.enterContext(
            patch("custom_components.service_route_sync.network.quality.dt_util")
        )
        self.clock.utcnow.return_value = NOW
        self.runtime = RuntimeData(network=network(up=True, latency=0))
        self.history = QualityHistory(self.hass, "test")
        self.runtime.quality = self.history

    def sample(self, offset, **values):
        now = NOW + timedelta(seconds=offset)
        self.clock.utcnow.return_value = now
        self.runtime.network.publish(parse_gateway({"wan1": values}, now))
        return now

    async def test_real_store_roundtrip_restart_gap_privacy_and_removal(self):
        self.runtime.monitoring = monitoring((0, 100))
        await self.history.async_start(self.runtime)
        await self.history.async_shutdown()
        self.assertFalse(self.runtime.network.listeners)
        self.assertFalse(self.runtime.monitoring.incidents.listeners)
        stored = await QualityHistory(self.hass, "test")._store.async_load()
        self.assertEqual(len(stored), 3)
        self.assertNotIn("private", json.dumps(stored))
        self.assertIsNone(await QualityHistory(self.hass, "other")._store.async_load())
        self.runtime.monitoring = None
        now = self.sample(5, up=True, latency=1)
        restarted = self.runtime.quality = QualityHistory(self.hass, "test")
        await restarted.async_start(self.runtime)
        summary = quality_summary(self.runtime, now)
        links = [p["link_up"] for p in summary["history"] if p["source"] == "primary"]
        self.assertEqual(links, [True, None, True])
        self.assertEqual(summary["indication"]["area"], "unknown")
        await restarted.async_shutdown()
        await QualityHistory(self.hass, "test").async_remove()
        self.assertIsNone(await QualityHistory(self.hass, "test")._store.async_load())

    async def test_peak_real_samples_and_link_changes_survive_downsampling(self):
        await self.history.async_start(self.runtime)
        self.sample(5, up=True, latency=17)
        now = self.sample(10, up=True, latency=5)
        summary = quality_summary(self.runtime, now)
        self.assertEqual([row["latency_ms"] for row in summary["history"]], [17])
        self.assertEqual(summary["current"][0]["latency_ms"], 5)
        self.sample(15, up=False)
        self.sample(20, up=True)
        self.runtime.network.last_update_success = False
        self.sample(25, up=False)
        self.runtime.network.last_update_success = True
        self.sample(30, up=True)
        now = self.sample(65, up=True)
        rows = quality_summary(self.runtime, now)["history"]
        self.assertEqual([p["link_up"] for p in rows], [True, False, True, None, True, None, True])
        self.assertEqual([p["time"] for p in rows], sorted(p["time"] for p in rows))
        await self.history.async_shutdown()

    async def test_later_contradictory_observer_cancels_same_carrier_sample(self):
        self.runtime.network = network(up=False)
        self.runtime.network.update_interval = timedelta(seconds=60)
        self.runtime.gateway = gateway(False, None)
        await self.history.async_start(self.runtime)
        self.runtime.gateway.publish(gateway(False, True).data)
        summary = quality_summary(self.runtime, NOW)
        self.assertEqual(summary["indication"]["area"], "unknown")
        self.assertNotIn(False, [p["link_up"] for p in summary["history"]])
        later = NOW + timedelta(seconds=21)
        self.assertEqual(quality_summary(self.runtime, later)["indication"]["area"], "unknown")
        self.runtime.gateway.last_update_success = False
        self.runtime.gateway.publish(None)
        self.assertEqual(quality_summary(self.runtime, NOW)["current"], [])
        now = self.sample(60, up=False)
        self.assertEqual(quality_summary(self.runtime, now)["indication"]["area"], "router")
        await self.history.async_shutdown()

    async def test_late_conflict_preserves_earlier_peak_and_marks_downsampled_reading(self):
        self.runtime.network = network(up=True, latency=17)
        self.runtime.gateway = gateway(True, True)
        await self.history.async_start(self.runtime)
        self.addAsyncCleanup(self.history.async_shutdown)
        later = self.sample(5, up=True, latency=3)
        self.assertEqual(len(self.history.rows(later.timestamp())), 1)
        for _ in range(2):
            self.runtime.gateway.publish(gateway(False, None).data)
            summary = quality_summary(self.runtime, later)
            self.assertEqual(summary["indication"]["evidence"], ["conflict"])
            self.assertEqual(
                [(p["time"], p["link_up"], p["latency_ms"]) for p in summary["history"]],
                [(NOW.timestamp(), True, 17), (later.timestamp(), None, 3)],
            )
        self.runtime.gateway.last_update_success = False
        recovered = self.sample(10, up=True, latency=6)
        self.assertEqual(
            [p["link_up"] for p in self.history.rows(recovered.timestamp())], [True, None, True]
        )

    async def test_probe_buckets_preserve_actual_peak_loss_and_full_loss_transitions(self):
        self.runtime.network = None
        self.runtime.monitoring = monitoring((33, 0), latency=4)
        coordinator = self.runtime.monitoring.incidents
        await self.history.async_start(self.runtime)
        for i, loss in enumerate((0, 100, 0), start=1):
            now = NOW + timedelta(seconds=i * 10)
            self.clock.utcnow.return_value = now
            snapshot = monitoring((loss, 0), latency=15).incidents.metrics_snapshot
            snapshot["wan"]["observed_at"] = now.timestamp()
            coordinator.metrics_snapshot = snapshot
            coordinator.publish(coordinator.data)
        rows = quality_summary(self.runtime, now)["history"]
        probes = [(p["loss_pct"], p["latency_ms"]) for p in rows if p["source"] == "wan_cf"]
        self.assertEqual(probes, [(33, 4), (100, None), (0, 15)])
        self.assertTrue(all(p["link_up"] is None for p in rows))
        await self.history.async_shutdown()

    async def test_pruning_writes_even_with_no_new_successful_samples(self):
        await self.history.async_start(self.runtime)
        await self.history.async_shutdown()
        self.runtime.network.last_update_success = False
        self.clock.utcnow.return_value = NOW + timedelta(days=2)
        reloaded = QualityHistory(self.hass, "test")
        with patch.object(reloaded._store, "async_delay_save") as schedule:
            await reloaded.async_start(self.runtime)
            self.assertEqual(schedule.call_args.args[0](), [])
        await reloaded.async_shutdown()

    async def test_expiry_runs_during_total_silence_and_unsubscribes(self):
        with (
            patch(
                "custom_components.service_route_sync.network.quality.async_track_time_interval"
            ) as timer,
            patch.object(self.history._store, "async_delay_save") as schedule,
        ):
            await self.history.async_start(self.runtime)
            expire = timer.call_args.args[1]
            expire(NOW + timedelta(days=2))
            self.assertEqual(schedule.call_args.args[0](), [])
        await self.history.async_shutdown()
        timer.return_value.assert_called_once_with()

    async def test_age_count_and_query_limits(self):
        self.runtime.network.update_interval = timedelta(seconds=60)
        with patch.object(self.history, "_schedule_save", lambda *_: None):
            await self.history.async_start(self.runtime)
            for i in range(1, 800):
                now = self.sample(i * 120, up=True, latency=i)
            recent = quality_summary(self.runtime, now, hours=1)["history"]
            self.assertTrue(all(0 <= now.timestamp() - p["time"] <= 3600 for p in recent))
            full = quality_summary(self.runtime, now, hours=96)["history"]
            self.assertTrue(287 <= len(full) <= 289)
            self.assertTrue(all(0 <= now.timestamp() - p["time"] <= 86400 for p in full))
            for i in range(500):
                now = self.sample(96000 + i * 5, up=bool(i % 2))
            self.assertEqual(len(quality_summary(self.runtime, now)["history"]), 450)
        await self.history.async_shutdown()
        self.assertEqual(len(await self.history._store.async_load()), 450)

    async def test_untrusted_or_unreadable_store_is_never_passed_through_or_replaced(self):
        row = {
            "source": "primary",
            "link_up": False,
            "time": NOW.timestamp(),
            "latency_ms": None,
            "loss_pct": None,
            "unexpected": "private",
        }
        await self.history._store.async_save([row])
        with self.assertLogs(
            "custom_components.service_route_sync.network.quality", level="WARNING"
        ):
            await self.history.async_start(self.runtime)
        self.assertIn("quality", self.runtime.setup_issues)
        summary = quality_summary(self.runtime, NOW)
        self.assertNotIn("private", json.dumps(summary))
        self.assertEqual(len(summary["history"]), 1)
        await self.history.async_shutdown()
        self.assertEqual(await self.history._store.async_load(), [row])

    async def test_cancelled_load_does_not_overwrite_existing_store(self):
        with (
            patch.object(
                self.history._store, "async_load", AsyncMock(side_effect=asyncio.CancelledError)
            ),
            patch.object(self.history._store, "async_save", AsyncMock()) as save,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await self.history.async_start(self.runtime)
            await self.history.async_shutdown()
            save.assert_not_awaited()
