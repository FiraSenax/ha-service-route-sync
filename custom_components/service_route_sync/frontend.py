"""Serve bundled card code through HA without publishing private storage."""

import asyncio
from pathlib import Path

from homeassistant.components.http import StaticPathConfig

from .const import DOMAIN

WIFI_CARD_URL = "/service_route_sync/frontend/wifi-history-card.js"
OVERVIEW_CARD_URL = "/service_route_sync/frontend/network-overview-card.js"


async def register_frontend(hass):
    state = hass.data.setdefault(
        f"{DOMAIN}_frontend", {"lock": asyncio.Lock(), "registered": False}
    )
    async with state["lock"]:
        if state["registered"]:
            return
        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(
                    url,
                    str(Path(__file__).parent / "frontend" / Path(url).name),
                    cache_headers=False,
                )
                for url in (WIFI_CARD_URL, OVERVIEW_CARD_URL)
            ]
        )
        state["registered"] = True
