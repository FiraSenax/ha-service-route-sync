"""Audit every frozen HA package and verify Core's patched JSON imports in HA itself."""

import argparse
from importlib import import_module
from importlib.metadata import version
import json
from pathlib import Path
import re
import subprocess


# https://github.com/home-assistant/core/pull/197772
JSON_PINS = {"orjson": "3.13.0", "meteorjson": "3.13.0", "meteorjson-orjson": "0.1.0"}
MITIGATED = {"PYSEC-2026-4403", "PYSEC-2026-4404", "PYSEC-2026-4405", "PYSEC-2026-4406"}


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def verify_redirect(packages):
    for name, pin in JSON_PINS.items():
        if packages.get(name) != pin or version(name) != pin:
            raise ValueError(f"Unverified JSON dependency: expected {name}=={pin}")
    for original, replacement in (
        ("orjson", "meteorjson"),
        ("orjson.orjson", "meteorjson.meteorjson"),
    ):
        module = import_module(original)
        if module is not import_module(replacement) or module.__name__ != replacement:
            raise ValueError(f"Home Assistant did not redirect {original} to {replacement}")
        print(f"Verified {original} resolves to {replacement}")


def check_audit(frozen, ha_version, status, report):
    if not re.fullmatch(r"[0-9]{4}\.[0-9]+\.[0-9]+", ha_version) or tuple(
        map(int, ha_version.split("."))
    ) < (2026, 12, 2):
        raise ValueError("Expected stable Home Assistant 2026.12.2 or newer")
    expected = {}
    for line in frozen.splitlines():
        name, pin = line.split("==")
        name = canonical(name)
        if not name or not pin or name in expected:
            raise ValueError(f"Invalid or duplicate frozen dependency: {name}")
        expected[name] = pin
    if expected.get("homeassistant") != ha_version or version("homeassistant") != ha_version:
        raise ValueError("Home Assistant runtime does not match the test matrix")

    packages = {}
    findings = []
    for row in report["dependencies"]:
        name = canonical(row["name"])
        if name in packages or "skip_reason" in row or not isinstance(row["vulns"], list):
            raise ValueError(f"Invalid or incomplete audit for {name}")
        packages[name] = row["version"]
        for vuln in row["vulns"]:
            findings.append((name, vuln["id"]))
            print(f"{name} {row['version']} {vuln['id']}")
    if packages != expected:
        raise ValueError("Audit does not cover the exact frozen HA environment")
    if status != int(bool(findings)):
        raise ValueError(f"Unexpected pip-audit exit code {status} for {len(findings)} findings")
    if any(name != "orjson" or advisory not in MITIGATED for name, advisory in findings):
        raise ValueError("Unmitigated dependency findings, see audit above")
    if findings or packages.get("orjson") == JSON_PINS["orjson"]:
        verify_redirect(packages)
    print(
        f"Audited {len(packages)} packages in HA {ha_version}, {len(findings)} mitigated findings"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scanner", type=Path)
    parser.add_argument("requirements", type=Path)
    parser.add_argument("ha_version")
    args = parser.parse_args()
    result = subprocess.run(
        [
            args.scanner,
            "--strict",
            "--no-deps",
            "--disable-pip",
            "--progress-spinner=off",
            "--format=json",
            "-r",
            args.requirements,
        ],
        stdout=subprocess.PIPE,
        check=False,
    )
    check_audit(
        args.requirements.read_text(), args.ha_version, result.returncode, json.loads(result.stdout)
    )


if __name__ == "__main__":
    main()
