"""Regression checks for compatibility resolution and publication boundaries."""

import copy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from zipfile import ZipFile

from scripts.ha_matrix import matrix_entry, resolve_matrix
from scripts.release import (
    build_zip,
    github_api,
    manifest_version,
    publication_checks,
    publish_release,
    release_notes,
    release_zip,
    verify_release,
    version_tuple,
)


class GitHubApiTests(unittest.TestCase):
    def test_asset_upload_uses_the_github_upload_host_and_raw_zip_bytes(self):
        path = "releases/42/assets?name=service_route_sync.zip"
        with patch("scripts.release.urlopen", return_value=BytesIO(b"{}")) as open_url:
            github_api("example/repo", path, "test-token", payload=b"PK\x03\x04")
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, f"https://uploads.github.com/repos/example/repo/{path}")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/zip")
        self.assertEqual(request.data, b"PK\x03\x04")
        self.assertEqual(request.unredirected_hdrs.get("Authorization"), "Bearer test-token")

    def test_publishing_the_draft_uses_a_json_patch_to_the_api(self):
        payload = {"draft": False, "make_latest": "true"}
        with patch("scripts.release.urlopen", return_value=BytesIO(b"{}")) as open_url:
            github_api("example/repo", "releases/42", "test-token", payload=payload, method="PATCH")
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/example/repo/releases/42")
        self.assertEqual(request.get_method(), "PATCH")
        self.assertEqual(json.loads(request.data), payload)

    def test_repository_root_has_no_trailing_slash_and_subresources_keep_the_separator(self):
        for path, expected in (
            ("", "https://api.github.com/repos/example/repo"),
            ("git/ref/heads/main", "https://api.github.com/repos/example/repo/git/ref/heads/main"),
        ):
            with self.subTest(path=path), patch("scripts.release.urlopen") as open_url:
                response = MagicMock()
                response.read.return_value = b'{"default_branch": "main"}'
                open_url.return_value.__enter__.return_value = response
                self.assertEqual(
                    github_api("example/repo", path, "test-token"), {"default_branch": "main"}
                )
                request = open_url.call_args.args[0]
                self.assertEqual(request.full_url, expected)
                self.assertEqual(request.get_method(), "GET")
                self.assertEqual(open_url.call_args.kwargs["timeout"], 30)

    def test_only_optional_not_found_is_treated_as_absent(self):
        for status, optional in ((404, True), (404, False), (401, True), (403, True), (500, True)):
            with (
                self.subTest(status=status, optional=optional),
                patch("scripts.release.urlopen") as open_url,
            ):
                open_url.side_effect = HTTPError(
                    "https://api.github.com/test", status, "Failure", {}, None
                )
                self.addCleanup(open_url.side_effect.close)
                if status == 404 and optional:
                    self.assertIsNone(
                        github_api(
                            "example/repo", "git/ref/tags/v0.6.0", "test-token", optional=True
                        )
                    )
                else:
                    with self.assertRaises(HTTPError):
                        github_api(
                            "example/repo", "git/ref/tags/v0.6.0", "test-token", optional=optional
                        )


def package(version, python=">=3.14.2"):
    return {
        "info": {"name": "homeassistant", "version": version, "requires_python": python},
        "urls": [{"yanked": False}],
    }


class MatrixTests(unittest.TestCase):
    def test_new_release_is_discovered_without_changing_the_repository_pin(self):
        def fetch(url):
            return (
                package("2026.12.0", ">=3.15.1")
                if url.endswith("homeassistant/json")
                else package("2026.9.0")
            )

        result = resolve_matrix("2026.9.0", fetch)["include"]
        self.assertEqual(result[0], {"channel": "minimum", "version": "2026.9.0", "python": "3.14"})
        self.assertEqual(result[1], {"channel": "latest", "version": "2026.12.0", "python": "3.15"})

    def test_equal_endpoints_are_tested_once_and_marked_as_both(self):
        result = resolve_matrix("2026.9.0", lambda url: package("2026.9.0"))
        self.assertEqual(len(result["include"]), 1)
        self.assertEqual(result["include"][0]["channel"], "minimum/latest")

    def test_beta_development_and_yanked_releases_are_rejected(self):
        for version in ("2026.12.0b1", "2026.12.0.dev0", "latest", "2026.12.0\nmatrix=evil"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                matrix_entry("latest", package(version))
        metadata = package("2026.11.0")
        metadata["urls"][0]["yanked"] = True
        with self.assertRaises(ValueError):
            matrix_entry("latest", metadata)

    def test_unavailable_or_substituted_minimum_cannot_silently_pass(self):
        with self.assertRaises(ValueError):
            resolve_matrix("2027.1.0", lambda url: package("2026.11.0"))
        with self.assertRaises(ValueError):
            resolve_matrix("2026.9.0", lambda url: package("2026.11.0"))

    def test_unknown_python_constraints_require_an_explicit_update(self):
        for value in (None, "", ">=3.14,<3.15", ">=4.0.0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                matrix_entry("latest", package("2026.11.0", value))


class MarketplaceZipTests(unittest.TestCase):
    def test_zip_contains_exactly_the_tracked_integration_files_at_its_root(self):
        root = Path(__file__).resolve().parents[1]
        component = Path("custom_components/service_route_sync")
        version = manifest_version(root)
        archive = release_zip(root, version)
        self.assertEqual(archive, build_zip(root, version))
        tracked = subprocess.check_output(
            ["git", "ls-files", "-z", "--", str(component)], cwd=root
        ).decode()
        expected = [Path(p).relative_to(component).as_posix() for p in tracked.split("\0") if p]
        with ZipFile(BytesIO(archive)) as package:
            self.assertEqual(package.namelist(), sorted(expected))
            self.assertEqual({i.date_time for i in package.infolist()}, {(1980, 1, 1, 0, 0, 0)})
            for name in expected:
                self.assertEqual(package.read(name), (root / component / name).read_bytes())
            manifest = json.loads(package.read("manifest.json"))
            self.assertEqual(manifest["domain"], "service_route_sync")
            self.assertEqual(manifest["version"], version)
            for name in (
                "__init__.py",
                "brand/icon.png",
                "frontend/network-overview-card.js",
                "frontend/wifi-history-card.js",
                "translations/de.json",
                "translations/en.json",
            ):
                self.assertIn(name, package.namelist())

    def test_legacy_releases_need_no_asset_and_misnamed_packages_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "hacs.json"
            metadata = {"name": "Service Route Sync", "homeassistant": "2026.12.2"}
            manifest = root / "custom_components/service_route_sync/manifest.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({"name": metadata["name"], "version": "0.7.0"}))
            config.write_text(json.dumps(metadata))
            self.assertIsNone(release_zip(root, "0.7.0"))
            manifest.write_text(json.dumps({"name": metadata["name"], "version": "0.7.1"}))
            with self.assertRaises(ValueError):
                release_zip(root, "0.7.1")
            for filename in (None, "other.zip", "../service_route_sync.zip"):
                with self.subTest(filename=filename), self.assertRaises(ValueError):
                    config.write_text(
                        json.dumps(dict(metadata, zip_release=True, filename=filename))
                    )
                    release_zip(root, "0.7.1")

    def test_tracked_symlinks_and_unsafe_members_block_packaging(self):
        root = Path(__file__).resolve().parents[1]
        component = "custom_components/service_route_sync"
        tracked = subprocess.check_output(
            ["git", "ls-files", "--stage", "-z", "--", component], cwd=root
        )
        for issue, listing in (
            ("symlink", b"120000" + tracked[6:]),
            ("outside", tracked + f"100644 {'a' * 40} 0\t{component}/../../README.md\0".encode()),
        ):
            with (
                self.subTest(issue=issue),
                patch("scripts.release.subprocess.check_output", return_value=listing),
                self.assertRaises(ValueError),
            ):
                build_zip(root, manifest_version(root))


class ZipPublicationTests(unittest.TestCase):
    sha = "a" * 40
    upload = "releases/42/assets?name=service_route_sync.zip"
    archive = b"PK\x03\x04test-archive"
    args = ("example/repo", sha, "0.7.1", "test-token", "- Changes\n")

    def setUp(self):
        self.calls = []
        self.fail_write = None
        self.asset = {
            "id": 21,
            "name": "service_route_sync.zip",
            "state": "uploaded",
            "size": len(self.archive),
            "digest": "sha256:" + sha256(self.archive).hexdigest(),
        }
        self.draft = {
            "id": 42,
            "draft": True,
            "tag_name": "v0.7.1",
            "prerelease": False,
            "body": "- Changes\n",
            "assets": [self.asset],
        }
        self.published = dict(self.draft, draft=False, published_at="2026-12-20T12:00:00Z")
        self.responses = {
            "": {"default_branch": "main"},
            "git/ref/heads/main": {"object": {"sha": self.sha}},
            "git/ref/tags/v0.7.1": {"object": {"type": "commit", "sha": self.sha}},
            "releases": dict(self.draft, assets=[]),
            self.upload: self.asset,
            "releases/42": self.draft,
            "releases/tags/v0.7.1": self.published,
            "releases/latest": self.published,
        }

    def api(self, repository, path, token, payload=None, optional=False, method=None):
        self.calls.append((path, payload))
        if optional:
            return {"tag_name": "v0.7.0"} if path == "releases/latest" else None
        if payload is not None and path == self.fail_write:
            raise TimeoutError("Response lost")
        if path == "git/refs":
            return self.responses["git/ref/tags/v0.7.1"]
        if path == "releases/42" and payload is not None:
            self.assertEqual(method, "PATCH")
            return copy.deepcopy(self.published)
        return copy.deepcopy(self.responses[path])

    def publish(self):
        return publish_release(*self.args, api=self.api, archive=self.archive)

    def writes(self):
        return [(path, payload) for path, payload in self.calls if payload is not None]

    def test_publishing_and_verifying_require_the_package_before_calling_github(self):
        for operation in (publish_release, verify_release):
            with self.subTest(operation=operation.__name__), self.assertRaises(ValueError):
                operation(*self.args, api=self.api)
        self.assertEqual(self.calls, [])

    def test_draft_is_uploaded_and_read_back_before_publication(self):
        self.assertEqual(self.publish(), self.published)
        tag, draft, upload, publish = self.writes()
        self.assertEqual(tag, ("git/refs", {"ref": "refs/tags/v0.7.1", "sha": self.sha}))
        self.assertEqual(draft[0], "releases")
        self.assertIs(draft[1]["draft"], True)
        self.assertEqual(draft[1]["target_commitish"], self.sha)
        self.assertEqual(upload, (self.upload, self.archive))
        self.assertEqual(publish, ("releases/42", {"draft": False, "make_latest": "true"}))
        self.assertEqual(
            self.calls[self.calls.index(upload) + 1 : self.calls.index(publish)],
            [("releases/42", None), ("git/ref/heads/main", None), ("git/ref/tags/v0.7.1", None)],
        )
        self.assertEqual(
            self.calls[self.calls.index(publish) + 1 :],
            [
                ("git/ref/tags/v0.7.1", None),
                ("releases/tags/v0.7.1", None),
                ("releases/latest", None),
            ],
        )

    def test_failed_upload_or_publication_is_never_retried(self):
        for path in (self.upload, "releases/42"):
            with self.subTest(path=path):
                self.calls.clear()
                self.fail_write = path
                with self.assertRaisesRegex(RuntimeError, "blindly retry"):
                    self.publish()
                expected = ["git/refs", "releases", self.upload]
                if path == "releases/42":
                    expected.append(path)
                self.assertEqual([name for name, _ in self.writes()], expected)

    def test_corrupt_upload_or_missing_asset_on_the_draft_blocks_publication(self):
        for path, value in (
            (self.upload, dict(self.asset, digest="sha256:" + "0" * 64)),
            ("releases/42", dict(self.draft, assets=[])),
            ("releases/42", dict(self.draft, assets=[dict(self.asset, state="starter")])),
            ("releases/42", dict(self.draft, tag_name="v0.7.0")),
        ):
            with self.subTest(path=path, value=value), patch.dict(self.responses, {path: value}):
                self.calls.clear()
                with self.assertRaises(RuntimeError):
                    self.publish()
                self.assertEqual(
                    [name for name, _ in self.writes()], ["git/refs", "releases", self.upload]
                )

    def test_main_moving_while_the_package_uploads_leaves_the_release_in_draft(self):
        def move_main(repository, path, token, **kwargs):
            response = self.api(repository, path, token, **kwargs)
            if path == self.upload:
                self.responses["git/ref/heads/main"]["object"]["sha"] = "b" * 40
            return response

        with self.assertRaises(RuntimeError):
            publish_release(*self.args, api=move_main, archive=self.archive)
        self.assertEqual([name for name, _ in self.writes()], ["git/refs", "releases", self.upload])

    def test_remote_verification_rejects_missing_ambiguous_or_mismatched_assets(self):
        for assets in (
            [],
            [self.asset, self.asset],
            [dict(self.asset, name="other.zip")],
            [dict(self.asset, state="starter")],
            [dict(self.asset, size=1)],
            [dict(self.asset, digest=None)],
            [dict(self.asset, digest="sha256:" + "0" * 64)],
        ):
            with self.subTest(assets=assets), self.assertRaises(ValueError):
                self.published["assets"] = assets
                verify_release(*self.args, api=self.api, archive=self.archive)
        self.assertEqual(self.writes(), [])


class ReleaseTests(unittest.TestCase):
    sha = "a" * 40

    def api(self, repository, path, token, payload=None, optional=False):
        self.calls.append((path, payload))
        if payload is not None:
            if path == self.fail_write:
                raise TimeoutError("Response lost; remote outcome is unknown")
            if path == "git/refs":
                self.responses["git/ref/tags/v0.5.2"] = {
                    "object": {"type": "commit", "sha": payload["sha"]}
                }
            elif path == "releases":
                self.responses["releases/tags/v0.5.2"] = copy.deepcopy(self.published)
                self.responses["releases/latest"] = copy.deepcopy(self.published)
                if self.corrupt_published_tag:
                    self.responses["git/ref/tags/v0.5.2"]["object"]["sha"] = "b" * 40
        return copy.deepcopy(self.responses[path])

    def setUp(self):
        self.calls = []
        self.fail_write = None
        self.corrupt_published_tag = False
        self.published = {
            "tag_name": "v0.5.2",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-11-15T12:00:00Z",
            "body": "- Changes\n",
            "html_url": "https://github.com/example/repo/releases/tag/v0.5.2",
        }
        self.responses = {
            "": {"default_branch": "main"},
            "git/ref/heads/main": {"object": {"sha": self.sha}},
            "git/ref/tags/v0.5.2": None,
            "releases/tags/v0.5.2": None,
            "releases/latest": {"tag_name": "v0.5.1"},
            "git/refs": {"object": {"sha": self.sha}},
            "releases": {"html_url": "https://github.com/example/repo/releases/tag/v0.5.2"},
        }

    def test_publication_creates_a_new_tag_at_the_exact_tested_commit(self):
        result = publish_release(
            "example/repo", self.sha, "0.5.2", "test-token", "- Changes\n", self.api
        )
        writes = [(path, payload) for path, payload in self.calls if payload is not None]
        self.assertEqual(writes[0], ("git/refs", {"ref": "refs/tags/v0.5.2", "sha": self.sha}))
        self.assertEqual(writes[1][0], "releases")
        self.assertEqual(writes[1][1]["target_commitish"], self.sha)
        self.assertFalse(writes[1][1]["prerelease"])
        self.assertEqual(len(writes), 2)
        self.assertEqual(result, self.published)
        self.assertEqual(
            self.calls[-3:],
            [
                ("git/ref/tags/v0.5.2", None),
                ("releases/tags/v0.5.2", None),
                ("releases/latest", None),
            ],
        )

    def test_moved_main_existing_tag_or_non_increasing_version_blocks_all_writes(self):
        changes = (
            ("git/ref/heads/main", {"object": {"sha": "b" * 40}}),
            ("git/ref/tags/v0.5.2", {"object": {"sha": self.sha}}),
            ("releases/tags/v0.5.2", self.published),
            ("releases/latest", {"tag_name": "v0.5.2"}),
            ("", {"default_branch": "development"}),
        )
        for path, value in changes:
            with self.subTest(path=path):
                original = self.responses[path]
                self.responses[path] = value
                self.calls = []
                with self.assertRaises(ValueError):
                    publish_release(
                        "example/repo", self.sha, "0.5.2", "test-token", "- Changes\n", self.api
                    )
                self.assertTrue(all(payload is None for _, payload in self.calls))
                self.responses[path] = original

    def test_uncertain_writes_are_not_retried_or_repaired(self):
        for path in ("git/refs", "releases"):
            with self.subTest(path=path):
                self.setUp()
                self.fail_write = path
                with self.assertRaisesRegex(RuntimeError, "Do not move/delete.*blindly retry"):
                    publish_release(
                        "example/repo", self.sha, "0.5.2", "test-token", "- Changes\n", self.api
                    )
                writes = [name for name, payload in self.calls if payload is not None]
                self.assertEqual(
                    writes, ["git/refs"] if path == "git/refs" else ["git/refs", "releases"]
                )

    def test_successful_write_responses_do_not_hide_an_incorrect_published_tag(self):
        self.corrupt_published_tag = True
        with self.assertRaisesRegex(RuntimeError, "Publication.*may be incomplete"):
            publish_release(
                "example/repo", self.sha, "0.5.2", "test-token", "- Changes\n", self.api
            )
        self.assertEqual(sum(payload is not None for _, payload in self.calls), 2)

    def test_read_only_verification_rejects_wrong_tag_draft_notes_and_latest(self):
        valid = {
            "git/ref/tags/v0.5.2": {"object": {"type": "commit", "sha": self.sha}},
            "releases/tags/v0.5.2": self.published,
            "releases/latest": self.published,
        }
        changes = (
            ("git/ref/tags/v0.5.2", {"object": {"type": "commit", "sha": "b" * 40}}),
            ("git/ref/tags/v0.5.2", {"object": {"type": "tag", "sha": self.sha}}),
            ("releases/tags/v0.5.2", {**self.published, "tag_name": "v0.5.1"}),
            ("releases/tags/v0.5.2", {**self.published, "draft": True}),
            ("releases/tags/v0.5.2", {**self.published, "prerelease": True}),
            ("releases/tags/v0.5.2", {**self.published, "published_at": None}),
            ("releases/tags/v0.5.2", {**self.published, "body": "- Different notes"}),
            ("releases/latest", {"tag_name": "v0.5.1"}),
        )
        for path, response in changes:
            with self.subTest(path=path, response=response):
                self.responses.update(copy.deepcopy(valid))
                self.responses[path] = response
                self.calls = []
                with self.assertRaises(ValueError):
                    verify_release(
                        "example/repo", self.sha, "0.5.2", "test-token", "- Changes\n", self.api
                    )
                self.assertTrue(all(payload is None for _, payload in self.calls))

    def test_invalid_versions_and_short_commits_are_rejected(self):
        for value in ("v0.5.2", "0.5.2b1", "0.5.2\n", "01.5.2", "$(whoami)"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                version_tuple(value)
        with self.assertRaises(ValueError):
            publication_checks("example/repo", "abc123", "0.5.2", "test-token", self.api)
        self.assertEqual(self.calls, [])

    def test_notes_must_match_manifest_and_first_versioned_changelog_section(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "custom_components/service_route_sync/manifest.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({"version": "0.5.2"}))
            changelog = root / "CHANGELOG.md"
            changelog.write_text(
                "# Changelog\n\n## 0.5.2 — Update\n\n- New changes.\n\n## 0.5.1\n\n- Old.\n"
            )
            self.assertEqual(release_notes(root, "0.5.2"), "- New changes.\n")
            with self.assertRaises(ValueError):
                release_notes(root, "0.5.3")
            changelog.write_text("## 0.5.3\n- Next.\n## 0.5.2\n- Current.\n")
            with self.assertRaises(ValueError):
                release_notes(root, "0.5.2")
            changelog.write_text("## 0.5.2\n\n")
            with self.assertRaises(ValueError):
                release_notes(root, "0.5.2")
            changelog.write_text("## 0.5.2\n- Changes.\n## 0.5.2\n- Duplicate.\n")
            with self.assertRaisesRegex(ValueError, "unique"):
                release_notes(root, "0.5.2")
