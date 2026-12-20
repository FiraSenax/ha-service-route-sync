"""Synthetic Lovelace card in Chromium. No connection to HA or a controller."""

from math import sin
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "custom_components/service_route_sync/frontend/network-overview-card.js"
)
NOW = 1797606000


def snapshot():
    wan = {
        "link_up": True,
        "latency_ms": 14,
        "availability_pct": 99.95,
        "download_mbit_s": 83.4,
        "upload_mbit_s": 12.6,
    }
    history = []
    for i in range(289):
        for source in ("primary", "secondary", "wan_cf", "wan_google"):
            probe = source.startswith("wan_")
            loss = 10 if i in (38, 126) else 0
            latency = 16 + 4 * sin(i / 14) + 2 * sin(i * 3) + abs(3 * sin(i * 0.3))
            gap = 70 <= i <= 82
            down = i in (113, 114, 198) and not probe
            history.append(
                {
                    "source": source,
                    "time": NOW - (288 - i) * 300,
                    "link_up": None if probe or gap else not down,
                    "latency_ms": None if gap or down else round(latency + loss * 3, 1),
                    "loss_pct": loss if probe and not gap else None,
                }
            )
    current = [dict(p) for p in history[-4:]]
    current[0]["latency_ms"] = 14
    current[1]["latency_ms"] = 31
    return {
        "title": "Studio",
        "time": NOW,
        "api": {
            "devices": {"state": "ok", "last_success": NOW - 4},
            "clients": {"state": "ok", "last_success": NOW - 12},
            "routes": {"state": "ok", "last_success": NOW - 1800},
        },
        "network": {
            "state": "ok",
            "primary": {**wan, "label": "Fiber"},
            "secondary": {
                **wan,
                "label": "Mobile",
                "download_mbit_s": 0,
                "latency_ms": 31,
                "availability_pct": 99.3,
                "upload_mbit_s": 0,
            },
        },
        "clients": {"state": "ok", "online": 3, "total": 4},
        "wifi": {"state": "ok", "total": 22, "access_points": 3},
        "routes": {
            "state": "ok",
            "observed_at": NOW - 1800,
            "mode": "preview",
            "services": [
                {
                    "service": "Microsoft Teams / Skype + Common",
                    "added": ["192.0.2.0/25", "192.0.2.128/25"],
                    "removed": ["198.51.100.0/24"],
                    "added_count": 2,
                    "removed_count": 1,
                },
            ],
        },
        "history": history,
        "current": current,
        "indication": {"area": "none", "evidence": []},
    }


def mount(browser, data):
    page = browser.new_page(viewport={"width": 460, "height": 900}, timezone_id="UTC")
    page.set_default_timeout(5000)
    page.set_content("""<style>
        body {font:14px Arial,sans-serif; background:#edf0f3; margin:12px}
        body.dark {background:#111;--card-background-color:#202124;--primary-text-color:#eee;
          --secondary-text-color:#b9c0c6;--divider-color:#444;--primary-color:#5ac8fa}
        service-route-sync-network-overview {border-radius:14px;overflow:hidden}
        </style>""")
    page.add_script_tag(content=SOURCE.read_text(), type="module")
    page.wait_for_function(
        "customElements.get('service-route-sync-network-overview') !== undefined"
    )
    page.evaluate(
        """data => {
            window.sample = data;
            window.calls = [];
            const card = window.card = document.createElement('service-route-sync-network-overview');
            card.setConfig({});
            card.hass = {language: 'en', user: {is_admin: true}, callWS: async req => {
                calls.push(req);
                if (req.entry_id) return sample;
                return {entries: [{entry_id: 'a', title: 'Studio'}, {entry_id: 'b', title: 'Home'}]};
            }};
            document.body.append(card);
        }""",
        data,
    )
    return page


class OverviewBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runner = sync_playwright().start()
        cls.addClassCleanup(runner.stop)
        cls.browser = runner.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = mount(self.browser, snapshot())
        self.addCleanup(self.page.close)
        self.assertEqual(self.page.evaluate("calls.length"), 1)
        self.page.get_by_label("Configuration entry").select_option("a")
        self.page.get_by_role("slider").wait_for()
        self.assertEqual(self.page.evaluate("calls[1].entry_id"), "a")

    def test_graph_keyboard_gaps_source_routes_language_and_permission(self):
        page = self.page
        page.get_by_text("Fiber", exact=False).first.wait_for()
        self.assertEqual(page.get_by_role("cell", name="0 Mbit/s").count(), 2)
        page.get_by_text("Routes", exact=True).wait_for()
        page.get_by_text("Link-down samples 3").wait_for()
        chart = page.get_by_role("slider")
        path = chart.locator("path").first.get_attribute("d")
        self.assertEqual(path.count("M"), 4)
        chart.press("Home")
        self.assertEqual(chart.get_attribute("aria-valuenow"), "0")
        chart.press("ArrowRight")
        self.assertEqual(chart.get_attribute("aria-valuenow"), "1")
        chart.press("Escape")
        page.get_by_label("Measurement source").select_option("wan_cf")
        page.get_by_text("Packet loss 0 %").wait_for()
        page.locator("summary").click()
        page.get_by_text("192.0.2.0/25").wait_for()
        page.get_by_text("198.51.100.0/24").wait_for()
        page.get_by_role("button", name="Refresh overview").click()
        page.wait_for_function("calls.length === 3 && !card.loading")
        page.evaluate("card.hass = {...card._hass, language:'de-DE'}")
        page.get_by_role("heading", name="Netzwerkübersicht").wait_for()
        page.get_by_text("Paketverlust 0 %").wait_for()
        page.get_by_text("192.0.2.0/25").wait_for()
        page.get_by_label("Konfigurationseintrag").select_option("b")
        page.wait_for_function("calls.length === 4 && !card.loading")
        self.assertEqual(page.evaluate("calls[3].entry_id"), "b")
        self.assertEqual(page.locator("details[open]").count(), 0)
        page.evaluate("card.hass = {language:'de', user:{is_admin:false}}")
        page.get_by_text("Nur Administratoren können Netzwerkdetails sehen.").wait_for()
        self.assertEqual(page.locator("select,code,table,svg").count(), 0)
        self.assertEqual(page.evaluate("calls.length"), 4)

    def test_narrow_dark_layout_bounded_routes_and_escaped_labels(self):
        page = self.page
        page.set_viewport_size({"width": 320, "height": 740})
        page.evaluate("""async () => {
            document.body.className = 'dark';
            const unsafe = '<img src=x onerror="window.injected=true">';
            sample.network.primary.label = unsafe;
            sample.indication = {area:'upstream', evidence:['wan_loss']};
            sample.wifi.access_points = null;
            const route = sample.routes.services[0];
            route.service = unsafe;
            route.added_count = 57;
            route.added = Array(50).fill('203.0.113.1/32');
            card.hass = {...card._hass, language:'de'};
            await card.load();
        }""")
        page.get_by_text("Paketverlust zu beiden Ping-Zielen").wait_for()
        page.get_by_text("22 Clients · — APs").wait_for()
        page.locator("summary").click()
        page.get_by_text("+7 weitere").wait_for()
        self.assertEqual(page.locator("code").count(), 51)
        self.assertEqual(page.locator("img").count(), 0)
        self.assertFalse(page.evaluate("Boolean(window.injected)"))
        self.assertEqual(
            page.locator("table").evaluate("c => getComputedStyle(c).color"), "rgb(238, 238, 238)"
        )
        self.assertTrue(page.locator("ha-card").evaluate("c => c.scrollWidth <= c.clientWidth"))

    def test_failed_or_stale_sections_cannot_claim_current_readings(self):
        page = self.page
        page.evaluate("""async () => {
            sample.network = {state:'stale'};
            sample.clients = {state:'pending'};
            sample.wifi = {state:'disabled'};
            sample.routes = {state:'error', mode:'review_required'};
            sample.history = [];
            sample.current = [];
            sample.indication = {area:'unknown', evidence:['conflict']};
            await card.load();
        }""")
        for value in ("Stale", "Pending", "Disabled", "Review required", "Conflicting readings"):
            page.get_by_text(value, exact=True).wait_for()
        self.assertEqual(page.locator("table,code,[role=slider]").count(), 0)
        page.evaluate("""async () => {
            card._hass.callWS = async () => { throw new Error('private data'); };
            await card.load();
        }""")
        page.get_by_role("status").filter(has_text="Unable to load").wait_for()
        self.assertEqual(page.get_by_text("private data").count(), 0)

    def test_numeric_boundaries_unknowns_and_configured_link_names(self):
        page = self.page
        page.evaluate("""async () => {
            sample.network.primary.download_mbit_s = 0.003;
            sample.network.primary.availability_pct = 99.999;
            sample.network.secondary.link_up = false;
            sample.network.secondary.latency_ms = null;
            sample.current[1].link_up = false;
            sample.current[1].latency_ms = null;
            sample.wifi = {state:'ok', total:1, access_points:1};
            sample.indication = {area:'router', evidence:['secondary_down']};
            await card.load();
        }""")
        for value in ("<0.01 Mbit/s", ">99.99 %", "—"):
            page.get_by_role("cell", name=value, exact=True).wait_for()
        page.get_by_text("1 client · 1 AP", exact=True).wait_for()
        page.get_by_text("Mobile link down", exact=True).wait_for()
        page.get_by_label("Measurement source").select_option("secondary")
        page.get_by_text("Latency —", exact=True).wait_for()
