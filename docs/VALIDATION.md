# Validation and compatibility

## Release 0.7.1 preparation (2026-12-20)

On Python 3.14.11, **Home Assistant 2026.12.2 and 2026.12.3** each passed
226 unit, 52 gateway and 233 HA tests. The 15 frontend tests, 5 Chromium
scenarios, 37 CI helper tests and 5 workflow-policy tests also passed.

The local Marketplace installer in both HA versions installed the 110-file
ZIP into a new directory and updated a copy of the 0.7.0 tag in place.
Separate trials with missing and truncated packages restored all 110 original
files and retained the installed version. The tests used temporary HA config
directories and simulated catalog and download responses. They covered the
display name and download counter with synthetic data. They did not run a
live controller, restart a deployed HA instance or measure installations.

The release tests exercise a draft, asset upload, readback and publication
with simulated GitHub responses. The package was byte-identical on Python
3.14 and 3.15. See the [release checks](RELEASING.md#marketplace-package).

## Release 0.7.0 preparation (2026-12-20)

Local checks on Python 3.14.11 passed against **Home Assistant 2026.12.2**
and **2026.12.3**. Each environment passed 226 unit, 52 gateway and 231 HA
tests. The installed-package audits verified both JSON redirects for the
four known orjson findings in each environment. The 14 frontend, 5 Chromium,
26 CI helper and 5 workflow-policy tests also passed.

The [overview](NETWORK_OVERVIEW.md) was exercised with a local HA runtime,
its WebSocket command registry, a private HA Store, simulated peers and a
synthetic dashboard in Chromium. Tests include denied access, different
observation clocks, stale and contradictory evidence, restart gaps, pruning,
readback failure, label escaping, keyboard input and narrow dark layouts.
The tests did not contact a deployed HA instance, controller or gateway.

### Controller request counts

The [polling fixture](../tests_ha/test_unifi_polling.py) calls the real
coordinators against a simulated HTTP transport for seconds 0 through 59.
WAN polls every 10 seconds. Client profiles, Wi-Fi and the Monitoring client
each poll every 30 seconds. Sequential first refreshes are followed by
concurrent refreshes whenever timers coincide.

| Schedule | Device reads | Station reads | Total |
| --- | ---: | ---: | ---: |
| Independent requests, aligned | 10 | 6 | 16 |
| Shared requests, aligned | 6 | 2 | 8 |
| Shared requests, staggered by 3 seconds | 10 | 6 | 16 |

The two-second reuse window starts after a successful response. Real savings
depend on enabled features, response times and timer alignment. These counts
exclude route operations, feed requests, SSH and probes. Dashboard refreshes
read the integration's current snapshot without adding controller calls.

## Release 0.6.1 preparation (2026-12-19)

The Marketplace minimum is **2026.12.2**. The latest stable release resolved during
preparation was **2026.12.3**. Each passed 216 unit, 52 gateway and 190 HA
tests on Python 3.14.11 locally. The six frontend tests and the synthetic
Chromium scenario also passed. The options tests cover clearing routes while
retaining Wi-Fi, reloading the entry and rejecting the last feature's removal.

Both installations reported four orjson advisories. The [audit check](RELEASING.md#compatibility-checks)
verified the patched JSON imports in each environment. These results cover
automated tests with simulated peers. The last documented live deployment
remains 0.5.1 on HA 2026.10.3.

### Route planning benchmark

The local benchmark measured a single call to `build_plans` for one route with
disjoint IPv4 /24 prefixes, taking the median of three runs on Python 3.14.11.
For the changed route, one prefix was replaced. Times exclude network I/O,
executor scheduling and writes.

| Prefixes | Unchanged before | Unchanged after | One change before | One change after |
| ---: | ---: | ---: | ---: | ---: |
| 500 | 160 ms | 2 ms | 171 ms | 9 ms |
| 1,000 | 608 ms | 4 ms | 605 ms | 18 ms |
| 2,000 | 2,368 ms | 8 ms | 2,338 ms | 38 ms |

The updated planner also handled 10,000 prefixes in 40 ms unchanged and
214 ms with one replacement. In 1,200 synthetic comparisons involving IPv4 and
IPv6 prefixes, the old and new calculations agreed on both coverage percentages.
These measurements describe this test machine and dataset.

## Release 0.6.0 preparation (2026-11-15)

The [release and compatibility workflow](RELEASING.md) resolves the exact
minimum from `hacs.json` and the latest stable HA release on every run and daily.
Both run the unit, gateway and HA runtime suites plus installed-dependency audits.
The Python series follows each HA release's own requirement. The local development
pin and the earlier evidence below remain dated snapshots.

At the time, CI selected Home Assistant **2026.11.0** (minimum) and **2026.11.1** (latest),
with the latest Python **3.14** patch
(Home Assistant requires **3.14.2 or newer**), Node.js **26 LTS**,
Playwright **1.65.1** and Ruff **0.17.4** on `ubuntu-latest`.
CodeQL Action **4.39.3** runs the extended Python and JavaScript/TypeScript analysis.
Python package pins live in `requirements-test.txt` and
`requirements-browser.txt`; Dependabot checks these and the pinned Actions weekly.
Home Assistant's own runtime dependency pins are retained.

The [CI run on 9c354a8](https://github.com/FiraSenax/ha-service-route-sync/actions/runs/43680638236)
passed both HA endpoints, dependency audits, HACS/Hassfest, workflow checks and
frontend/browser tests. Its [CodeQL run](https://github.com/FiraSenax/ha-service-route-sync/actions/runs/43680638247)
also passed. This is the dependency-update baseline before the 0.6.0 version bump
and release-automation changes. The [release workflow](https://github.com/FiraSenax/ha-service-route-sync/actions/workflows/release.yml)
reruns all gates on the exact publishing commit and verifies the remote release.

Release 0.6.0 changes the declared support floor and release tooling, with no
integration-runtime changes beyond its manifest version. Configuration schema 2.1
is retained. Playwright runs only in development/CI; it is not installed into HA
as an integration dependency.

The integration was [added to the default HACS catalog](https://github.com/hacs/default/pull/11881)
on **2026-11-04**. Installation now starts by searching for **Service Route Sync**
in HACS.

The record below preserves the earlier release evidence. It does not describe a
new live deployment on Home Assistant 2026.11.0 or 2026.11.1.

## Release 0.5.1 validation (2026-10-25)

This record describes release **0.5.1**, commit
[`c8428c4`](https://github.com/FiraSenax/ha-service-route-sync/commit/c8428c47329fd7ce44482fa6777f0a56d721264e),
checked on **2026-10-25**. It separates tested behavior from supported API
contracts and environments that have not been independently exercised.

## Automated checks

All six jobs in the [release CI run](https://github.com/FiraSenax/ha-service-route-sync/actions/runs/40227490909)
passed. [Extended CodeQL analysis](https://github.com/FiraSenax/ha-service-route-sync/actions/runs/40227490827)
completed for the same commit with zero results.

| Check | Environment and scope |
| --- | --- |
| Unit tests | 211 tests; Python 3.14 in CI; route planning, observations, bounded parsing, history and protocol behavior |
| HA runtime tests | 182 tests; Python 3.14 with Home Assistant 2026.10.0; flows, entities, authorization, setup/unload and recovery behavior |
| Gateway tests | 52 tests; Python 3.14; restricted commands, input validation, rule ownership and injected write failures |
| Frontend tests | 6 tests; Node.js 22; Wi-Fi card behavior |
| Browser test | 1 Chromium scenario; Python 3.13 and Playwright 1.58.0; rendering, pagination, source selection, permissions and text safety |
| Static and packaging checks | Ruff 0.17.0, Python compilation, generated Windows-reader consistency, HACS and Hassfest |
| Security analysis | CodeQL for Python and JavaScript/TypeScript using `security-extended` |

The Python unit, HA and gateway suites total **445 tests**; the browser scenario
is additional. Test counts are not a coverage percentage. Most controller and
gateway failure cases use fixtures or simulated backends, not physical routers.
HACS and Hassfest success does not itself approve inclusion in the default HACS
catalog; that has a separate [maintainer review](https://github.com/hacs/default/pull/11881).

## Live evidence

One existing installation was checked after updating to 0.5.1 on Home Assistant
OS with Home Assistant **2026.10.3**:

- The integration loaded without feature setup issues. Installed component
  files matched the release source, with both obsolete migration adapters absent.
- Configuration schema 2.1, registry identities, the accepted Windows cursor and
  monitoring history remained intact. No old configuration namespace was needed.
- Controller, client, DNS and Windows monitoring sources returned observations.
  Client, work and monitoring metrics all returned HTTP 200.
- The separately enabled IPv6 writer reported a current primary-mode policy and
  no review latch. During the preceding 0.5.0 gateway update, outbound IPv6 from
  a LAN ULA reached both fixed test targets with 3/3 replies each. The 0.5.1
  cleanup did not change gateway code.

These are checks of one installation at a particular time. They are not a
multi-vendor, multi-firmware or long-duration reliability study. The 0.5.1 cleanup
check did not exercise new route writes or a forced WAN outage.

## Compatibility boundaries

| Area | Supported contract and limits |
| --- | --- |
| Home Assistant | HACS metadata declares 2026.12.2 as the minimum. CI tests the declared minimum and dynamically resolved latest stable release. The recorded live check used 2026.10.3. Intermediate releases are not covered by this endpoint matrix. |
| UniFi controller | Own local Network API key and the documented UniFi OS compatibility paths. `/integration/v1`-only controllers and other route schemas are not implemented. No firmware compatibility matrix has been established. |
| Gateway observations | Restricted OpenSSH command plus the reader's documented Python/Linux/UbiOS tools and configuration. An available SSH server alone is insufficient. |
| IPv6 writes | Exact managed chains/hooks and policy preference, matching ULA/delegated prefix lengths from /48 through /64, explicit interfaces/tables/marks and exclusive writer ownership. Other firewall layouts need a separate backend. |
| Public HTTPS probes | Standalone operation without UniFi; requires `/usr/bin/curl` and uses the shipped fixed destinations. |
| Windows events | Optional Wazuh reader with its documented schema and configured agent. Other event collectors are not implemented. |

See [configuration](CONFIGURATION.md), [architecture](ARCHITECTURE.md) and
[permissions](PERMISSIONS.md) before selecting features. Optional modules share
Home Assistant's process privileges; package boundaries are not sandboxes.

## Remaining quality work

- Measure line and branch coverage and establish meaningful CI thresholds.
  No coverage percentage is currently published or enforced.
- Add static type checking for module interfaces. Ruff checks and compilation
  currently run, but there is no mypy or Pyright CI job.
- Test clean installations and updates across additional HA/controller/gateway
  versions, plus longer operation and real network-failure scenarios.
- Obtain independent review of the privileged gateway paths and authorization
  boundaries. A clean CodeQL result is not proof that no vulnerability exists.

Removal of the private migration adapters means automatic upgrades from the old
experimental schemas are unsupported. Current-schema installations keep their
state; new users use the regular setup flow. Documentation should describe this
current behavior rather than private deployment history.

## Reproducing the checks

Run the current checks from the repository root with Python 3.14.2 or newer
within the 3.14 series:

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python scripts/sync_windows_reader.py --check
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest discover -s tests_gateway -v
.venv/bin/python -m unittest discover -s tests_ha -t . -v
.venv/bin/python -m compileall -q custom_components
```

With Node.js 26 LTS:

```sh
node --input-type=module --check < custom_components/service_route_sync/frontend/wifi-history-card.js
node --test tests_frontend/*.test.mjs
```

The browser job uses its own Python 3.14 environment on the current Ubuntu runner:

```sh
python3.14 -m venv .venv-browser
.venv-browser/bin/python -m pip install -r requirements-browser.txt
.venv-browser/bin/python -m playwright install --with-deps chromium
.venv-browser/bin/python -m unittest discover -s tests_browser -v
```

HACS, Hassfest and CodeQL run in GitHub Actions. The
[test workflow](../.github/workflows/tests.yml) and
[security workflow](../.github/workflows/security.yml) are the source of truth
for their commands and pinned actions. Update this dated record when a release
changes the tested environments or evidence.
