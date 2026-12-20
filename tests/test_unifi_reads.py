"""Fixture-only tests for entry-owned UniFi observations."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import bootstrap  # noqa: F401
from service_route_sync.backends.unifi_reads import UniFiReads
from service_route_sync.routing.core import SyncError


CONNECTION = {
    "unifi_host": "192.0.2.1",
    "unifi_api_key": "x" * 32,
    "unifi_route_api_key": "y" * 32,
    "unifi_tls_pin_sha256": "a" * 64,
}
MAC = "02:00:00:00:00:01"


class SharedReadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.reads = UniFiReads(None, CONNECTION)
        self.addAsyncCleanup(self.reads.async_shutdown)
        self.transport = self.reads.backend._key_request = AsyncMock()
        self.clock = self.enterContext(
            patch("service_route_sync.backends.unifi_reads.monotonic", return_value=0)
        )

    async def test_copies_are_private_and_reuse_does_not_extend_freshness(self):
        self.transport.return_value = {"data": [{"mac": MAC, "nested": [{"speed": 1000}]}]}
        first, stamp = await self.reads.read_clients()
        first[0]["nested"][0]["speed"] = 0
        self.clock.return_value = 1.99
        second, reused = await self.reads.read_clients()
        self.assertEqual(stamp, reused)
        self.assertEqual(second[0]["nested"][0]["speed"], 1000)
        self.transport.assert_awaited_once()
        self.clock.return_value = 2
        self.transport.return_value = {"data": []}
        self.assertEqual((await self.reads.read_clients())[0], [])
        self.assertEqual(self.transport.await_count, 2)

    async def test_concurrent_gateway_and_switch_views_are_independent(self):
        self.transport.return_value = {
            "data": [{"mac": MAC, "_id": "router", "wan1": {"up": True}}]
        }
        (gateways, first), (devices, second) = await asyncio.gather(
            self.reads.read_gateways(), self.reads.read_devices()
        )
        self.transport.assert_awaited_once()
        self.assertEqual(first, second)
        gateways["router"]["wan1"]["up"] = False
        self.assertTrue(devices[0]["wan1"]["up"])
        devices[0]["wan1"].clear()
        self.assertTrue((await self.reads.read_gateways())[0]["router"]["wan1"]["up"])

    async def test_feature_specific_identity_checks_are_independent(self):
        self.transport.return_value = {"data": [{"_id": "router", "wan1": {}}]}
        with self.assertRaises(SyncError):
            await self.reads.read_devices()
        self.assertIn("router", (await self.reads.read_gateways())[0])
        self.clock.return_value = 10
        self.transport.return_value = {"data": [{"mac": MAC, "wan1": {}}]}
        with self.assertRaises(SyncError):
            await self.reads.read_gateways()
        self.assertEqual((await self.reads.read_devices())[0][0]["mac"], MAC)
        self.assertEqual(self.transport.await_count, 2)

    async def test_invalid_or_failed_responses_never_serve_a_previous_success(self):
        self.transport.return_value = {"data": [{"mac": MAC}]}
        _, stamp = await self.reads.read_clients()
        self.clock.return_value = 10
        self.transport.side_effect = [
            SyncError("private response"),
            {"meta": {"rc": "error", "msg": "private error"}, "data": []},
            {"data": [None]},
            {"data": [{"mac": MAC}, {"mac": MAC}]},
            {"meta": {"rc": "ok"}, "data": []},
        ]
        for _ in range(4):
            with self.assertRaises(SyncError):
                await self.reads.read_clients()
            self.assertEqual(
                self.reads.status(),
                {
                    "clients": {"ok": False, "last_success": stamp.timestamp()},
                    "devices": {"ok": None, "last_success": None},
                },
            )
        self.assertEqual((await self.reads.read_clients())[0], [])
        self.assertTrue(self.reads.status()["clients"]["ok"])
        self.assertEqual(self.transport.await_count, 6)

    async def test_same_credentials_still_have_distinct_entry_sessions_and_snapshots(self):
        other = UniFiReads(None, CONNECTION)
        self.addAsyncCleanup(other.async_shutdown)
        other.backend._key_request = AsyncMock(return_value={"data": []})
        self.transport.return_value = {"data": [{"mac": MAC}]}
        self.assertEqual(len((await self.reads.read_clients())[0]), 1)
        self.assertEqual((await other.read_clients())[0], [])
        self.assertIsNone(self.reads.backend.route_api_key)
        self.assertEqual(self.reads.backend.tls_pin_sha256, CONNECTION["unifi_tls_pin_sha256"])
        with self.assertRaises(SyncError):
            await self.reads.backend.write_route({})
        self.transport.assert_awaited_once()

    def blocked_transport(self):
        started = asyncio.Event()
        release = asyncio.Event()
        finished = asyncio.Event()

        async def fetch(request):
            started.set()
            try:
                await release.wait()
                return {"data": []}
            finally:
                finished.set()

        self.transport.side_effect = fetch
        return started, release, finished

    async def test_cancelling_one_waiter_leaves_the_other_running(self):
        started, release, finished = self.blocked_transport()
        first = asyncio.create_task(self.reads.read_devices())
        second = asyncio.create_task(self.reads.read_gateways())
        await started.wait()
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertFalse(finished.is_set())
        release.set()
        self.assertEqual((await second)[0], {})
        self.transport.assert_awaited_once()
        self.assertTrue(self.reads.status()["devices"]["ok"])

    async def test_last_waiter_cancels_the_request_and_permits_immediate_retry(self):
        started, _, finished = self.blocked_transport()
        waiter = asyncio.create_task(self.reads.read_clients())
        await started.wait()
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertTrue(finished.is_set())
        self.assertIsNone(self.reads.status()["clients"]["ok"])
        self.transport.side_effect = None
        self.transport.return_value = {"data": []}
        await self.reads.read_clients()
        self.assertEqual(self.transport.await_count, 2)

    async def test_shutdown_drains_work_discards_results_and_cannot_reopen_session(self):
        session = self.reads.backend._pinned_session = SimpleNamespace(close=AsyncMock())
        self.transport.return_value = {"data": []}
        await self.reads.read_devices()
        started, _, finished = self.blocked_transport()
        waiter = asyncio.create_task(self.reads.read_clients())
        await started.wait()
        await self.reads.async_shutdown()
        self.assertTrue(finished.is_set())
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        with self.assertRaises(SyncError):
            await self.reads.read_devices()
        await self.reads.async_shutdown()
        session.close.assert_awaited_once()

    async def test_shutdown_discards_copies_still_in_progress_after_the_http_request(self):
        for method in ("read_clients", "read_devices", "read_gateways"):
            with self.subTest(method=method):
                reads = UniFiReads(None, CONNECTION)
                self.addAsyncCleanup(reads.async_shutdown)
                reads.backend._key_request = AsyncMock(return_value={"data": []})
                read = getattr(reads, method)
                await read()  # Cache hit on the next call, only the private copy is pending.

                async def finish_during_shutdown(transform, rows):
                    await reads.async_shutdown()
                    return transform(rows)

                with (
                    patch.object(asyncio, "to_thread", side_effect=finish_during_shutdown),
                    self.assertRaises(asyncio.CancelledError),
                ):
                    await read()
