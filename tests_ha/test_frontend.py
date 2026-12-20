import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.service_route_sync.frontend import (
    register_frontend,
    WIFI_CARD_URL,
    OVERVIEW_CARD_URL,
)


class FrontendTests(unittest.IsolatedAsyncioTestCase):
    async def test_parallel_registration_serves_only_exact_bundled_files(self):
        hass = SimpleNamespace(
            data={}, http=SimpleNamespace(async_register_static_paths=AsyncMock())
        )
        await asyncio.gather(register_frontend(hass), register_frontend(hass))
        hass.http.async_register_static_paths.assert_awaited_once()
        configs = hass.http.async_register_static_paths.call_args.args[0]
        self.assertEqual(
            [config.url_path for config in configs], [WIFI_CARD_URL, OVERVIEW_CARD_URL]
        )
        for config, name in zip(
            configs, ("wifi-history-card.js", "network-overview-card.js"), strict=True
        ):
            self.assertEqual(Path(config.path).name, name)
            self.assertTrue(Path(config.path).is_file())
            self.assertFalse(config.cache_headers)

    async def test_failed_registration_can_retry(self):
        hass = SimpleNamespace(
            data={},
            http=SimpleNamespace(
                async_register_static_paths=AsyncMock(side_effect=OSError("synthetic"))
            ),
        )
        with self.assertRaises(OSError):
            await register_frontend(hass)
        hass.http.async_register_static_paths.side_effect = None
        await register_frontend(hass)
        self.assertEqual(hass.http.async_register_static_paths.await_count, 2)
