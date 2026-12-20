"""Validate and publish an immutable-version HACS release from a tested commit."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile, ZipInfo

VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
DOMAIN = "service_route_sync"
COMPONENT = f"custom_components/{DOMAIN}"
ASSET_NAME = f"{DOMAIN}.zip"
ZIP_SINCE = (0, 7, 1)
REQUIRED_FILES = {
    "__init__.py",
    "manifest.json",
    "brand/icon.png",
    "frontend/network-overview-card.js",
    "frontend/wifi-history-card.js",
    "translations/de.json",
    "translations/en.json",
}


def version_tuple(version):
    if not VERSION.fullmatch(version):
        raise ValueError("Use a stable version such as 0.5.2, without a v prefix")
    return tuple(map(int, version.split(".")))


def manifest_version(root):
    manifest = json.loads((root / COMPONENT / "manifest.json").read_text())
    version_tuple(manifest["version"])
    return manifest["version"]


def release_notes(root, version):
    version_tuple(version)
    if manifest_version(root) != version:
        raise ValueError("Requested version must equal manifest.json version")
    changelog = (root / "CHANGELOG.md").read_text()
    sections = list(re.finditer(r"^## ([0-9]+\.[0-9]+\.[0-9]+)(?:\s.*)?$", changelog, re.M))
    versions = [section.group(1) for section in sections]
    if len(versions) != len(set(versions)):
        raise ValueError("Changelog versions must be unique")
    if not sections or sections[0].group(1) != version:
        raise ValueError("The first versioned changelog section must match the manifest")
    end = sections[1].start() if len(sections) > 1 else len(changelog)
    notes = changelog[sections[0].end() : end].strip()
    if not notes or not re.search(r"^[-*] \S", notes, re.M):
        raise ValueError("The release needs substantive changelog entries")
    return notes + "\n"


def _git(root, *args):
    """Read the checkout without forwarding workflow credentials to Git."""
    env = {key: os.environ[key] for key in ("PATH", "HOME", "SYSTEMROOT") if key in os.environ}
    return subprocess.check_output(["git", *args], cwd=root, env=env)


def _tracked_files(root):
    """Include the integration alone, ignoring local caches and untracked files."""
    root = root.resolve()
    listing = _git(root, "ls-files", "--stage", "-z", "--", COMPONENT)
    files = {}
    for record in listing.split(b"\0"):
        if not record:
            continue
        metadata, path = record.decode("utf-8").split("\t", 1)
        mode, _, stage = metadata.split()
        name = path.removeprefix(COMPONENT + "/")
        source = root / path
        if (
            name == path
            or mode not in ("100644", "100755")
            or stage != "0"
            or name in files
            or any(
                not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", part) or part == "__pycache__"
                for part in name.split("/")
            )
            or name.endswith((".pyc", ".pyo"))
            or source.resolve() != source
            or not source.is_file()
        ):
            raise ValueError(f"Unexpected integration file: {path!r}")
        files[name] = source.read_bytes()
    if missing := REQUIRED_FILES.difference(files):
        raise ValueError(f"Missing integration files: {sorted(missing)}")
    return files


def build_zip(root, version):
    """Make a byte-reproducible, flat-root Marketplace archive from tracked files."""
    version_tuple(version)
    files = _tracked_files(root)
    manifest = json.loads(files["manifest.json"])
    if manifest.get("domain") != DOMAIN or manifest.get("version") != version:
        raise ValueError("ZIP manifest must match the integration domain and release version")
    buffer = BytesIO()
    # ZipInfo defaults to 1980-01-01 and ZIP_STORED. Store the bytes without
    # compression so a different zlib on a maintainer's machine gives the same SHA.
    with ZipFile(buffer, "w") as archive:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    with ZipFile(buffer) as archive:
        if archive.namelist() != sorted(files) or any(
            archive.read(name) != data for name, data in files.items()
        ):
            raise ValueError("ZIP contents differ from the tracked integration files")
    return buffer.getvalue()


def release_zip(root, version):
    """Validate Marketplace packaging on every run, including ordinary PR checks."""
    config = json.loads((root / "hacs.json").read_text())
    if version_tuple(version) < ZIP_SINCE and config.get("zip_release", False) is False:
        return None
    manifest = json.loads((root / COMPONENT / "manifest.json").read_text())
    if (
        config.get("zip_release") is not True
        or config.get("filename") != ASSET_NAME
        or config.get("content_in_root", False) is not False
        or not isinstance(config.get("name"), str)
        or not config["name"].strip()
        or config["name"] != manifest.get("name")
    ):
        raise ValueError(f"hacs.json must select {ASSET_NAME} and match the manifest name")
    return build_zip(root, version)


def _check_checkout(root, sha):
    head = _git(root, "rev-parse", "HEAD").decode("ascii").strip()
    paths = (COMPONENT, "hacs.json", "CHANGELOG.md", "scripts/release.py")
    if head != sha or _git(root, "diff", "--name-only", "--no-ext-diff", "HEAD", "--", *paths):
        raise ValueError("Release files must match the exact tested commit")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


urlopen = build_opener(_NoRedirect()).open


def github_api(repository, path, token, payload=None, optional=False, *, method=None):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Invalid GitHub repository")
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    data = None
    host = "api.github.com"
    if isinstance(payload, bytes):
        if not re.fullmatch(r"releases/[1-9][0-9]*/assets\?name=" + re.escape(ASSET_NAME), path):
            raise ValueError("Unexpected release asset upload path")
        host = "uploads.github.com"
        headers["Content-Type"] = "application/zip"
        data = payload
    elif payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    url = f"https://{host}/repos/{repository}" + (f"/{path}" if path else "")
    request = Request(url, data, headers, method=method)
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        if optional and error.code == 404:
            return None
        raise


def publication_checks(repository, sha, version, token, api=github_api):
    version_tuple(version)
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected a complete tested commit SHA")
    repo = api(repository, "", token)
    if repo["default_branch"] != "main":
        raise ValueError("This release workflow requires main as the default branch")
    head = api(repository, "git/ref/heads/main", token)["object"]["sha"]
    if head != sha:
        raise ValueError("main moved during validation; rerun the release on the new commit")
    if api(repository, f"git/ref/tags/v{version}", token, optional=True) is not None:
        raise ValueError("The release tag already exists; existing versions are never overwritten")
    if api(repository, f"releases/tags/v{version}", token, optional=True) is not None:
        raise ValueError("The GitHub release already exists; inspect it before any recovery")
    latest = api(repository, "releases/latest", token, optional=True)
    if latest and version_tuple(latest["tag_name"].removeprefix("v")) >= version_tuple(version):
        raise ValueError("The new release must be newer than the latest published version")


def _check_tag(repository, sha, version, token, api):
    tag = api(repository, f"git/ref/tags/v{version}", token)
    if tag["object"].get("type") != "commit" or tag["object"].get("sha") != sha:
        raise ValueError("The release tag does not point directly at the exact tested commit")


def _check_asset(asset, archive):
    if (
        not isinstance(asset, dict)
        or asset.get("name") != ASSET_NAME
        or asset.get("state") != "uploaded"
        or asset.get("size") != len(archive)
        or asset.get("digest") != "sha256:" + sha256(archive).hexdigest()
    ):
        raise ValueError(f"GitHub asset does not match the tested {ASSET_NAME}")


def _check_release(release, version, notes, archive, *, draft):
    if (
        release.get("tag_name") != f"v{version}"
        or release.get("draft") is not draft
        or release.get("prerelease") is not False
        or (not draft and not release.get("published_at"))
        or (release.get("body") or "").strip() != notes.strip()
    ):
        raise ValueError("GitHub release state or notes differ from the expected release")
    if archive is not None:
        assets = release.get("assets")
        if not isinstance(assets, list) or len(assets) != 1:
            raise ValueError(f"Expected exactly one GitHub release asset, {ASSET_NAME}")
        _check_asset(assets[0], archive)


def verify_release(repository, sha, version, token, notes, api=github_api, *, archive=None):
    """Read back the Marketplace release without modifying remote state."""
    if version_tuple(version) >= ZIP_SINCE and not archive:
        raise ValueError("Verification requires the tested Marketplace ZIP")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected a complete tested commit SHA")
    _check_tag(repository, sha, version, token, api)
    release = api(repository, f"releases/tags/v{version}", token)
    _check_release(release, version, notes, archive, draft=False)
    if api(repository, "releases/latest", token)["tag_name"] != f"v{version}":
        raise ValueError("The new release is not GitHub's latest stable release")
    return release


def _publish_draft(repository, sha, version, token, notes, api, draft, archive):
    release_id = draft.get("id")
    if draft.get("draft") is not True or type(release_id) is not int or release_id <= 0:
        raise ValueError("Expected a new GitHub release draft with a numeric ID")
    path = f"releases/{release_id}"
    asset = api(repository, f"{path}/assets?name={ASSET_NAME}", token, payload=archive)
    _check_asset(asset, archive)

    # Read the draft back independently. A failed or partial upload must never
    # make a version visible to Marketplace users who need the ZIP to install it.
    saved = api(repository, path, token)
    if saved.get("id") != release_id:
        raise ValueError("GitHub returned a different release draft")
    _check_release(saved, version, notes, archive, draft=True)
    if api(repository, "git/ref/heads/main", token)["object"]["sha"] != sha:
        raise ValueError("main moved during release preparation")
    _check_tag(repository, sha, version, token, api)
    api(repository, path, token, payload={"draft": False, "make_latest": "true"}, method="PATCH")


def publish_release(repository, sha, version, token, notes, api=github_api, *, archive=None):
    if version_tuple(version) >= ZIP_SINCE and not archive:
        raise ValueError("Publication requires the tested Marketplace ZIP")
    publication_checks(repository, sha, version, token, api=api)
    try:
        # Atomically create a fresh tag. Never retry writes after an uncertain response.
        api(repository, "git/refs", token, payload={"ref": f"refs/tags/v{version}", "sha": sha})
        payload = {
            "tag_name": f"v{version}",
            "target_commitish": sha,
            "name": f"v{version}",
            "body": notes,
            "draft": archive is not None,
            "prerelease": False,
        }
        if archive is None:
            payload["make_latest"] = "true"
        created = api(repository, "releases", token, payload=payload)
        if archive is not None:
            _publish_draft(repository, sha, version, token, notes, api, created, archive)
        return verify_release(repository, sha, version, token, notes, api=api, archive=archive)
    except Exception as error:
        raise RuntimeError(
            f"Publication of v{version} may be incomplete. Inspect the tag and release at "
            f"https://github.com/{repository}/releases/tag/v{version} and run --verify "
            f"from commit {sha}. Do not move/delete the tag or blindly retry --publish."
        ) from error


def write_summary(root, repository, sha, version, release):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    minimum = json.loads((root / "hacs.json").read_text())["homeassistant"]
    with Path(summary_path).open("a") as summary:
        summary.write(
            f"## Verified release v{version}\n\n"
            f"- [Published stable release]({release['html_url']})\n"
            f"- Release commit: [`{sha}`](https://github.com/{repository}/commit/{sha})\n"
            f"- Minimum Home Assistant: **{minimum}**\n"
            "- Remote tag, published notes and latest-release status verified.\n"
        )
        if version_tuple(version) >= ZIP_SINCE:
            asset = release["assets"][0]
            summary.write(
                f"- Verified `{ASSET_NAME}` ({asset['size']} bytes), `{asset['digest']}`\n"
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", help="Defaults to the manifest version for local validation")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--zip", type=Path, help="Save a copy of the validated Marketplace ZIP")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="Read-only publication checks")
    mode.add_argument("--publish", action="store_true")
    mode.add_argument(
        "--verify", action="store_true", help="Read-only check of a published release"
    )
    options = parser.parse_args()
    version = options.version or manifest_version(options.root)
    notes = release_notes(options.root, version)
    archive = release_zip(options.root, version)
    if archive is not None:
        print(
            f"Validated {ASSET_NAME} ({len(archive)} bytes), sha256:{sha256(archive).hexdigest()}"
        )
    if options.zip:
        if archive is None:
            parser.error("This release has no Marketplace ZIP")
        if options.notes and options.notes.resolve() == options.zip.resolve():
            parser.error("Use separate paths for the release notes and ZIP")
        with options.zip.open("xb") as target:
            target.write(archive)
    if options.notes:
        options.notes.write_text(notes)
    if not (options.preflight or options.publish or options.verify):
        print(f"Validated manifest and changelog for v{version}; no release published.")
        return
    if not options.verify and os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise ValueError("Publishing is permitted only from main")
    repository = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["GITHUB_SHA"]
    _check_checkout(options.root, sha)
    token = os.environ["GH_TOKEN"]
    if options.preflight:
        publication_checks(repository, sha, version, token)
        print(f"Publication preflight passed for v{version} at {sha}; no writes performed.")
        return
    operation = verify_release if options.verify else publish_release
    result = operation(repository, sha, version, token, notes, archive=archive)
    write_summary(options.root, repository, sha, version, result)
    print(result["html_url"])


if __name__ == "__main__":
    main()
