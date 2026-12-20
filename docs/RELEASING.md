# Releases and repository protection

## Compatibility checks

The `Tests` workflow runs on pull requests, pushes, daily at 05:17 UTC, and on
manual dispatch. Each run reads the exact minimum HA release from `hacs.json`
and the latest stable `homeassistant` release from the official PyPI JSON API.
It derives the appropriate Python series from each release's `Requires-Python`
metadata and uses its latest patch. Beta, development and yanked releases are
rejected. An unavailable minimum or failed metadata lookup fails the workflow;
there is no fallback to an older cached latest version.

Both endpoints run the unit, gateway and real HA runtime suites. If minimum and
latest are the same release, one job is labelled `minimum/latest`. Intermediate
HA releases are not covered by this endpoint matrix. The versions and Python
series actually selected are visible in the metadata job and matrix job names.

Each HA environment is installed with HA's own dependency constraints. Its exact
installed package versions are audited with `pip-audit` from a separate virtual
environment. [The audit check](../scripts/audit_ha.py) runs in the HA interpreter
and compares the complete scanner report to the frozen package list. Missing
packages, scanner errors and unmitigated findings fail CI. Keep HA's pins intact.

The minimum is **2026.12.2**, the first release with [Home Assistant's JSON
security update](https://www.home-assistant.io/blog/2026/12/11/critical-security-update-in-home-assistant-2026-12-2/).
HA still installs orjson 3.13.0. Its [compatibility layer](https://github.com/home-assistant/core/pull/197772)
redirects both `orjson` and `orjson.orjson` to meteorjson. CI reports
PYSEC-2026-4403 through PYSEC-2026-4406 as mitigated only for orjson 3.13.0
with meteorjson 3.13.0 and meteorjson-orjson 0.1.0, after verifying the package
and native extension identities at runtime. Review any change to these pins or
findings. A future HA release that drops orjson can pass with a clean audit.

`requirements-test.txt` pins the local HA development environment. The latest
endpoint comes from PyPI. HA supplies its own PyYAML version for development
and Copilot setup. The standalone workflow checks install their PyYAML pin from
`requirements-workflows.txt` in a separate environment. Both environments use
Ruff from `requirements-tooling.txt`. Dependabot checks these files weekly.

The stable `CI` check requires every test job, HACS, Hassfest, frontend/browser
checks, workflow validation and both HA endpoints to pass. CodeQL runs separately
on pull requests and main, and is also required by the release workflow.
The CodeQL job directly examines its SARIF results and fails for security severity
7.0 or higher and error-level findings. Missing/malformed results also fail the
job, so the release gate does not rely on scanner execution status alone.

## Preparing a release

1. Create a release PR from current `main`.
2. Update `custom_components/service_route_sync/manifest.json` with a new stable
   version such as `0.6.0`. Add the same version as the first versioned section
   of `CHANGELOG.md`, with user-facing changes and any upgrade instructions.
3. Update README version references and dated validation evidence as needed.
   Change the HA minimum only deliberately; CI reads it directly from `hacs.json`.
4. Wait for `CI` and `CodeQL`, review changes and security alerts, then merge.

CI validates the manifest against the first versioned changelog section and rejects
empty notes or duplicate versions on every PR. Run `python scripts/release.py`
locally for the same read-only metadata check; `--version` can require an explicit
version. Higher HA minimums belong prominently in the upgrade notes and READMEs.

### Marketplace package

Starting with 0.7.1 the [Marketplace installs a release ZIP](https://contributors.home-assistant.io/marketplace/guides/releases/#ship-a-zip-file).
Keep `zip_release` enabled, `filename` set to `service_route_sync.zip` and
the display name in `hacs.json` aligned with `manifest.json`. The repository,
domain and installation directory are unchanged. Older tags retain their original
installation method.

Run `python scripts/release.py --zip /tmp/service_route_sync.zip` from a Git
checkout to inspect the package locally. It includes the tracked files inside
`custom_components/service_route_sync/`, with `manifest.json` directly at the
archive root. Add new integration files to Git before testing the package.
The two dashboard modules, translations and brand icon ship with the integration.
Gateway helpers still require separate provisioning.

GitHub counts downloads of this asset per release. Updates, retries and manual
downloads can all contribute. The count cannot measure active installations or
recover downloads of earlier source archives. Verify the digest through the
[asset metadata](https://docs.github.com/en/rest/releases/assets) to avoid adding
downloads for routine checks.

## Validating and publishing on GitHub

Open **Actions → Release → Run workflow**, select **main**, and enter the
manifest version. Leave **Publish the GitHub release after all checks pass**
unchecked for a validation-only run. This can also validate the already
published manifest version without modifying a release.

For a new version, check that option to publish after validation. The workflow
first checks publication prerequisites with a read-only token, so an existing
version or moved main fails before the compatibility suites start. It then
reruns the same reusable tests, dynamically resolving minimum/latest, and
CodeQL on its own exact commit. Only the final publishing job has repository
contents write permission. It checks all of the following before creating a tag:

- The requested version, manifest and first versioned changelog section match.
- All required test and security workflows succeeded.
- `main` still points at the tested commit and is the default branch.
- The tag does not already exist and the version is newer than the latest release.

It creates a new `v<version>` tag at the exact tested SHA and prepares a draft
GitHub release with that changelog section. The publisher uploads the ZIP and
checks the draft, asset name, upload state, size and SHA-256 digest. It rechecks
the tag and main branch before making the release public. The publisher then
reads back the asset metadata, tag commit, stable published state, release notes
and latest-release status before reporting success. Its
workflow summary links to the release and exact commit and records the HA minimum.
Workflow policy regression tests reject bypass conditions such as `always()` on
publication, missing explicit opt-in/main checks or substitute test/security jobs.

If main moved, rerun validation on the new main commit. If a network/API failure
occurs during publication, the remote outcome can be uncertain even when the
local request failed. The script stops without retrying writes or repairing tags.
Inspect the tag, draft, attached ZIP and published state on GitHub before recovery.
Never move or delete an existing tag or blindly retry publication. Keep any
incomplete draft unpublished until its asset matches the tested package.
From a clean checkout of the exact tested
commit, `python scripts/release.py --version <version> --verify` reads back the
release without modifying it. It needs `GITHUB_REPOSITORY`, `GITHUB_SHA` and a
read-capable `GH_TOKEN`. Verification checks publication metadata, not a fresh CI
run. A missing release after successful tag creation needs deliberate maintainer
recovery against that same tag and tested commit.

Publish a full GitHub release for the catalog to advertise a new version.
The [Marketplace](https://www.home-assistant.io/integrations/marketplace/)
checks the catalog periodically, so users may see the update later.

## Repository settings

Configured on 2026-11-06: an active main ruleset requires PRs, current `CI`
and `CodeQL` results from GitHub Actions, resolved conversations, and native
CodeQL results without high/critical security findings or errors. The CodeQL
job also checks its SARIF reports directly. It blocks deletion
and force pushes, with no bypass actors. Approvals are zero for this single-
maintainer repository. A separate active `v*` ruleset blocks tag updates,
deletion and force pushes while allowing fresh release tags to be created.
Private vulnerability reporting, dependency graph, Dependabot/malware alerts,
secret scanning and push protection are enabled.

Release calls check CodeQL reports locally without creating a second uploaded
scan configuration. This keeps the native CodeQL protection rule compatible with
PRs, which run the canonical security workflow. The empty extra configuration
created by the initial validation-only run was backed up and removed; all
canonical analysis history is retained.

Workflow checks and `CODEOWNERS` are committed configuration. GitHub branch/tag
rules and account security are separate server settings and must be configured
by a repository administrator:

- Protect `main`: require pull requests, current successful `CI` and `CodeQL`
  checks from GitHub Actions, resolved review conversations, and block force
  pushes and branch deletion. Require code-owner review when a second maintainer
  is available; a sole maintainer cannot approve their own PR.
- Protect `v*` tags from updates and deletion. Allow the release workflow to
  create new tags; do not block the GitHub Actions integration it relies on.
- Enable Dependabot alerts/security updates, secret scanning and push protection
  where available. Use read-only default workflow token permissions.
- Prefer immutable releases where available. Avoid personal access tokens for
  publishing; the workflow uses its short-lived `GITHUB_TOKEN`.

No workflow changes HA's package constraints, integration runtime privileges,
gateway permissions, or HACS download access.

## Copilot assistance

Automatic Copilot reviews are enabled for PRs targeting the default branch,
including each new push. Draft reviews are disabled; review starts when the PR
is ready. Review effort uses GitHub's Balanced default. Copilot cannot approve
PRs on behalf of the maintainer, and its reviews do not replace `CI`, `CodeQL`
or the release gates.

`.github/copilot-instructions.md` provides HA compatibility, authorization,
gateway, async lifecycle and validation guidance for reviews and coding work.
The `copilot-setup-steps.yml` workflow prepares Python 3.14, Node.js 26, the pinned
HA/tooling environment and Playwright's Chromium headless shell for Copilot
sessions running on GitHub Actions. GitHub code review reuses these setup steps.
Standalone cloud sandboxes do not use this Actions setup file; their tools must
be installed according to the repository instructions.

The setup workflow uses read-only contents permission and no repository secrets.
Copilot's existing workflow-approval policy and its CodeQL, code-review,
secret-scanning and dependency-validation tools remain enabled. No additional
MCP server, live HA/gateway access, autonomous merge or release publication is
configured. Security suggestions and fixes remain subject to maintainer review.

References: [HACS versions](https://www.hacs.xyz/docs/publish/start/#versions),
[reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows),
[GitHub Actions security](https://docs.github.com/en/actions/reference/security/secure-use),
[Copilot custom instructions](https://docs.github.com/en/copilot/how-tos/configure-custom-instructions/add-repository-instructions),
[Copilot setup steps](https://docs.github.com/en/copilot/how-tos/use-copilot-agents/coding-agent/customize-the-agent-environment).
