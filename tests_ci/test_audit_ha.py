"""HA must actually use the patched JSON implementation before accepting findings."""

from contextlib import redirect_stdout
from io import StringIO
from types import ModuleType
import unittest
from unittest.mock import patch

from scripts.audit_ha import check_audit


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.pins = {
            "homeassistant": "2026.12.2",
            "orjson": "3.13.0",
            "meteorjson": "3.13.0",
            "meteorjson-orjson": "0.1.0",
            "async-interrupt": "1.2.2",
        }
        self.rows = {
            name: {"name": name, "version": pin, "vulns": []} for name, pin in self.pins.items()
        }
        self.rows["orjson"]["vulns"] = [
            {"id": f"PYSEC-2026-{number}"} for number in range(4403, 4407)
        ]
        package = ModuleType("meteorjson")
        extension = ModuleType("meteorjson.meteorjson")
        self.modules = {
            "orjson": package,
            "meteorjson": package,
            "orjson.orjson": extension,
            "meteorjson.meteorjson": extension,
        }
        self.enterContext(patch("scripts.audit_ha.version", side_effect=self.pins.__getitem__))
        self.enterContext(
            patch("scripts.audit_ha.import_module", side_effect=self.modules.__getitem__)
        )
        self.output = self.enterContext(redirect_stdout(StringIO()))

    def check(self, status=1):
        frozen = "\n".join(f"{key.replace('-', '_')}=={pin}" for key, pin in self.pins.items())
        report = {"dependencies": list(self.rows.values())}
        check_audit(frozen, self.pins["homeassistant"], status, report)

    def test_exact_mitigated_findings_are_reported(self):
        self.check()
        for finding in self.rows["orjson"]["vulns"]:
            self.assertIn(finding["id"], self.output.getvalue())

    def test_clean_future_ha_without_orjson_needs_no_shim(self):
        for name in ("orjson", "meteorjson", "meteorjson-orjson"):
            del self.rows[name], self.pins[name]
        self.modules.clear()
        self.check(status=0)

    def test_each_import_must_be_redirected(self):
        for name in ("orjson", "orjson.orjson"):
            with self.subTest(name=name), patch.dict(self.modules, {name: ModuleType(name)}):
                with self.assertRaisesRegex(ValueError, "did not redirect"):
                    self.check()

    def test_known_version_still_requires_redirect_on_clean_report(self):
        self.rows["orjson"]["vulns"] = []
        self.modules["orjson"] = ModuleType("orjson")
        with self.assertRaisesRegex(ValueError, "did not redirect"):
            self.check(status=0)

    def test_duplicate_frozen_dependency_fails(self):
        self.pins["async_interrupt"] = "1.2.2"
        with self.assertRaisesRegex(ValueError, "duplicate frozen"):
            self.check()

    def test_old_ha_and_changed_json_pins_fail(self):
        for name in ("homeassistant", "orjson", "meteorjson", "meteorjson-orjson"):
            pin = "2026.12.1" if name == "homeassistant" else "0.0.1"
            with (
                self.subTest(name=name),
                patch.dict(self.pins, {name: pin}),
                patch.dict(self.rows[name], version=pin),
                self.assertRaises(ValueError),
            ):
                self.check()

    def test_unrelated_package_or_new_advisory_blocks(self):
        for name, advisory in (("meteorjson", "PYSEC-2026-4403"), ("orjson", "PYSEC-2026-9999")):
            with (
                self.subTest(name=name),
                patch.dict(self.rows[name], vulns=[{"id": advisory}]),
                self.assertRaisesRegex(ValueError, "Unmitigated"),
            ):
                self.check()

    def test_scanner_errors_and_inconsistent_exit_status_block(self):
        for status in (0, 2, -1):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "exit code"):
                self.check(status)
        self.rows["orjson"]["vulns"] = []
        with self.assertRaisesRegex(ValueError, "exit code"):
            self.check(status=1)

    def test_skipped_missing_and_mismatched_packages_block(self):
        row = self.rows["async-interrupt"]
        for change in ({"skip_reason": "failed"}, {"version": "0.0.1"}, {"vulns": None}):
            with patch.dict(row, change), self.assertRaises(ValueError):
                self.check()
        del self.rows["async-interrupt"]
        with self.assertRaisesRegex(ValueError, "exact frozen"):
            self.check()
