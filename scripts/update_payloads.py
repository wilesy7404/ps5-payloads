#!/usr/bin/env python3
"""Refresh payloads.json from the GitHub releases listed in sources.json.

sources.json maps each upstream repository to the release asset to publish:

    {
      "sources": [
        {
          "repo": "owner/name",
          "name": "Display Name",
          "filename": "payload.elf",
          "asset": "payload.elf",
          "asset_pattern": "payload*.elf",
          "description": "Short description"
        }
      ]
    }

`asset` is matched first. `asset_pattern` is a fallback fnmatch used only when
no asset has that exact name. A source is published only when the latest
release tag differs from the catalog version. The file is then downloaded and
its SHA-256 is computed locally.

API failures, missing assets, and ambiguous matches leave the existing catalog
entry unchanged. The file is replaced only after the new document validates.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG = ROOT / "payloads.json"
DEFAULT_SOURCES = ROOT / "sources.json"

REQUIRED_ITEM_FIELDS = ("name", "filename", "url")
HEX_DIGITS = set("0123456789abcdef")


class SourceError(Exception):
    """A single upstream source could not be refreshed."""


def github_json(url: str) -> dict:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ps5-payloads-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise SourceError(f"GitHub API HTTP {exc.code} for {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise SourceError(f"GitHub API request failed for {url}: {exc.reason}") from exc
    try:
        data = json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise SourceError(f"GitHub API returned invalid JSON for {url}") from exc
    if not isinstance(data, dict):
        raise SourceError(f"GitHub API returned unexpected data for {url}")
    return data


def fetch_latest_release(repo: str) -> dict:
    return github_json(f"https://api.github.com/repos/{repo}/releases/latest")


def sha256_url(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "ps5-payloads-updater"})
    digest = hashlib.sha256()
    size = 0
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
    except urllib.error.HTTPError as exc:
        raise SourceError(f"download failed (HTTP {exc.code}) for {url}") from exc
    except urllib.error.URLError as exc:
        raise SourceError(f"download failed for {url}: {exc.reason}") from exc
    if size == 0:
        raise SourceError(f"download was empty for {url}")
    return digest.hexdigest()


def find_asset(assets: object, exact: str, pattern: str) -> dict:
    if not isinstance(assets, list):
        raise SourceError("release assets list is missing")
    exact_matches = [
        asset
        for asset in assets
        if isinstance(asset, dict) and asset.get("name") == exact
    ]
    if len(exact_matches) == 1:
        return exact_matches[0]
    if len(exact_matches) > 1:
        raise SourceError(f"multiple assets named {exact}")
    matches = [
        asset
        for asset in assets
        if isinstance(asset, dict)
        and isinstance(asset.get("name"), str)
        and fnmatch.fnmatch(asset["name"], pattern)
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(str(asset.get("name")) for asset in matches)
        raise SourceError(f"multiple assets match {pattern}: {names}")
    raise SourceError(f"no asset named {exact} or matching {pattern}")


def is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in HEX_DIGITS for char in value)
    )


def validate_catalog(data: object, raw_text: str | None = None) -> None:
    if not isinstance(data, dict):
        raise ValueError("catalog must be a JSON object")
    keys = list(data.keys())
    if "name" not in keys or "payloads" not in keys:
        raise ValueError("catalog requires name and payloads")
    if keys.index("name") > keys.index("payloads"):
        raise ValueError("name must appear before payloads")
    if not isinstance(data["name"], str) or not data["name"].strip():
        raise ValueError("catalog name must be a non-empty string")
    payloads = data["payloads"]
    if not isinstance(payloads, list) or not payloads:
        raise ValueError("payloads must be a non-empty array")
    seen: set[str] = set()
    for index, item in enumerate(payloads):
        if not isinstance(item, dict):
            raise ValueError(f"payloads[{index}] must be an object")
        for field in REQUIRED_ITEM_FIELDS:
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"payloads[{index}].{field} must be a non-empty string")
        if not item["url"].startswith("https://"):
            raise ValueError(f"payloads[{index}].url must use https")
        filename = item["filename"]
        if filename in seen:
            raise ValueError(f"duplicate filename {filename}")
        seen.add(filename)
        if "version" in item and (
            not isinstance(item["version"], str) or not item["version"].strip()
        ):
            raise ValueError(f"payloads[{index}].version must be a non-empty string")
        if "checksum" in item and not is_sha256(item["checksum"]):
            raise ValueError(
                f"payloads[{index}].checksum must be 64 lowercase hex characters"
            )
        if "description" in item and not isinstance(item["description"], str):
            raise ValueError(f"payloads[{index}].description must be a string")
    if raw_text is not None:
        name_at = raw_text.find('"name"')
        payloads_at = raw_text.find('"payloads"')
        if name_at < 0 or payloads_at < 0 or name_at > payloads_at:
            raise ValueError("serialized catalog must contain name before payloads")


def normalize_entry(item: dict) -> dict:
    ordered = {
        "name": item["name"],
        "filename": item["filename"],
        "url": item["url"],
    }
    if "description" in item:
        ordered["description"] = item["description"]
    if "version" in item:
        ordered["version"] = item["version"]
    if "checksum" in item:
        ordered["checksum"] = item["checksum"]
    for key, value in item.items():
        if key not in ordered:
            ordered[key] = value
    return ordered


def render_catalog(name: str, payloads: list) -> str:
    # Payload Manager requires top-level "name" to appear before "payloads".
    document = {"name": name, "payloads": payloads}
    text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    validate_catalog(json.loads(text), text)
    return text


def _source_label(source: dict) -> str:
    repo = source.get("repo", "?")
    filename = source.get("filename", "?")
    return f"{repo} ({filename})"


def _blank_entry(source: dict) -> dict:
    description = source.get("description", "")
    entry = {
        "name": source["name"],
        "filename": source["filename"],
        "url": "",
        "description": description if isinstance(description, str) else "",
        "version": "",
        "checksum": "",
    }
    return entry


def update_catalog(
    catalog: dict,
    sources: list,
    fetch_release,
    download_sha256,
) -> tuple[dict, bool, list[str]]:
    """Return (catalog, changed, errors) without touching the filesystem."""
    if not isinstance(catalog, dict):
        raise ValueError("catalog must be an object")
    name = catalog.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("catalog name is missing; refusing to rewrite")
    existing = catalog.get("payloads")
    if not isinstance(existing, list):
        raise ValueError("catalog payloads is missing; refusing to rewrite")

    by_filename: dict[str, dict] = {}
    for item in existing:
        if isinstance(item, dict) and isinstance(item.get("filename"), str):
            by_filename[item["filename"]] = item

    errors: list[str] = []
    changed = False
    replacements: dict[str, dict] = {}
    new_entries: list[dict] = []
    seen_filenames: set[str] = set()

    for source in sources:
        if not isinstance(source, dict):
            errors.append("skipping a source that is not an object")
            continue
        label = _source_label(source)
        filename = source.get("filename")
        repo = source.get("repo")
        if not isinstance(filename, str) or not filename.strip():
            errors.append(f"{label}: filename is required")
            continue
        if filename in seen_filenames:
            errors.append(f"{label}: duplicate filename in sources")
            continue
        seen_filenames.add(filename)
        current = by_filename.get(filename)
        try:
            if not isinstance(repo, str) or repo.count("/") != 1 or repo.startswith("/"):
                raise SourceError(f"invalid repo {repo!r}")
            exact = source.get("asset") or filename
            pattern = source.get("asset_pattern") or source.get("pattern")
            if not isinstance(exact, str) or not exact.strip():
                raise SourceError("asset name is required")
            if not isinstance(pattern, str) or not pattern.strip():
                raise SourceError("asset_pattern is required")
            release = fetch_release(repo)
            if not isinstance(release, dict):
                raise SourceError("latest release response was not an object")
            tag = release.get("tag_name")
            if not isinstance(tag, str) or not tag.strip():
                raise SourceError("latest release has no tag_name")
            if current is not None and current.get("version") == tag:
                replacements[filename] = normalize_entry(current)
                continue
            asset = find_asset(release.get("assets"), exact, pattern)
            url = asset.get("browser_download_url")
            if not isinstance(url, str) or not url.startswith("https://github.com/"):
                raise SourceError("asset is missing an https://github.com browser_download_url")
            checksum = download_sha256(url)
            if not is_sha256(checksum):
                raise SourceError("computed checksum is not lowercase SHA-256 hex")
            digest = asset.get("digest")
            if isinstance(digest, str) and digest.startswith("sha256:"):
                published = digest.split(":", 1)[1].strip().lower()
                if published and published != checksum:
                    raise SourceError("downloaded SHA-256 does not match the release asset digest")
            if current is not None:
                entry = normalize_entry(current)
            else:
                if not isinstance(source.get("name"), str) or not source["name"].strip():
                    raise SourceError("name is required for a new catalog entry")
                entry = _blank_entry(source)
            if isinstance(source.get("name"), str) and source["name"].strip():
                entry["name"] = source["name"]
            entry["filename"] = filename
            if isinstance(source.get("description"), str) and source["description"].strip():
                entry["description"] = source["description"]
            entry["url"] = url
            entry["version"] = tag
            entry["checksum"] = checksum
            entry = normalize_entry(entry)
            replacements[filename] = entry
            if current is None:
                new_entries.append(entry)
            changed = True
        except SourceError as exc:
            errors.append(f"{label}: {exc}")
            if current is not None:
                replacements[filename] = normalize_entry(current)

    payloads: list = []
    emitted: set[str] = set()
    for item in existing:
        if not isinstance(item, dict):
            errors.append("skipping a catalog entry that is not an object")
            continue
        filename = item.get("filename")
        if isinstance(filename, str) and filename in replacements:
            if filename not in emitted:
                payloads.append(replacements[filename])
                emitted.add(filename)
            continue
        if isinstance(filename, str) and all(
            isinstance(item.get(field), str) and item[field].strip()
            for field in REQUIRED_ITEM_FIELDS
        ):
            payloads.append(normalize_entry(item))
            emitted.add(filename)
        else:
            errors.append(f"keeping an unreadable catalog entry out of the rewrite ({filename!r})")
    for entry in new_entries:
        filename = entry["filename"]
        if filename not in emitted:
            payloads.append(entry)
            emitted.add(filename)

    return {"name": name, "payloads": payloads}, changed, errors


def set_output(key: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{key}={value}\n")


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="validate the catalog file and exit without contacting GitHub",
    )
    args = parser.parse_args(argv)

    if args.validate_only:
        try:
            raw = args.catalog.read_text(encoding="utf-8")
            validate_catalog(json.loads(raw), raw)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(f"invalid catalog: {exc}", file=sys.stderr)
            return 1
        print(f"valid: {args.catalog}")
        return 0

    try:
        original = args.catalog.read_text(encoding="utf-8")
        catalog = json.loads(original)
        sources_doc = _read_json(args.sources)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"refusing to update: {exc}", file=sys.stderr)
        set_output("changed", "false")
        return 1

    if not isinstance(catalog, dict):
        print("refusing to update: catalog must be a JSON object", file=sys.stderr)
        set_output("changed", "false")
        return 1
    sources = sources_doc.get("sources") if isinstance(sources_doc, dict) else None
    if not isinstance(sources, list) or not sources:
        print("refusing to update: sources.json must contain a non-empty sources array", file=sys.stderr)
        set_output("changed", "false")
        return 1

    try:
        updated, changed, errors = update_catalog(
            catalog,
            sources,
            fetch_latest_release,
            sha256_url,
        )
    except ValueError as exc:
        print(f"refusing to update: {exc}", file=sys.stderr)
        set_output("changed", "false")
        return 1

    for error in errors:
        print(f"warning: {error}", file=sys.stderr)

    if not changed:
        print("catalog unchanged")
        set_output("changed", "false")
        return 1 if errors else 0

    try:
        rendered = render_catalog(updated["name"], updated["payloads"])
    except ValueError as exc:
        print(f"refusing to write invalid catalog: {exc}", file=sys.stderr)
        set_output("changed", "false")
        return 1

    if rendered == original:
        print("catalog unchanged")
        set_output("changed", "false")
        return 1 if errors else 0

    temporary = args.catalog.with_suffix(".json.tmp")
    try:
        temporary.write_text(rendered, encoding="utf-8")
        written = temporary.read_text(encoding="utf-8")
        validate_catalog(json.loads(written), written)
        temporary.replace(args.catalog)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"refusing to replace catalog: {exc}", file=sys.stderr)
        set_output("changed", "false")
        return 1
    finally:
        if temporary.exists():
            temporary.unlink()

    versions = ", ".join(
        f"{item.get('filename')}@{item.get('version')}"
        for item in updated["payloads"]
        if isinstance(item, dict)
    )
    print(f"catalog updated: {versions}")
    set_output("changed", "true")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
