#!/usr/bin/env python3
"""Unit tests for the payload catalog updater."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import update_payloads  # noqa: E402

SHA = "cec800889364e4e8a4586989f27a1e31717b3b384683386b88deef9c78bc50dd"
OTHER_SHA = "ab" * 32

CATALOG = {
    "name": "Colton's PS5 Payloads",
    "payloads": [
        {
            "name": "Elf Arsenal",
            "filename": "elf-arsenal.elf",
            "url": "https://github.com/aloksaurabh/elf-arsenal/releases/download/v1.6.21/elf-arsenal.elf",
            "description": "All-in-one PS5 homebrew utility. One ELF for cheats, saves, FTP, and a web UI.",
            "version": "v1.6.21",
            "checksum": SHA,
        }
    ],
}

SOURCE = {
    "repo": "aloksaurabh/elf-arsenal",
    "name": "Elf Arsenal",
    "filename": "elf-arsenal.elf",
    "asset": "elf-arsenal.elf",
    "asset_pattern": "elf-arsenal*.elf",
    "description": "All-in-one PS5 homebrew utility. One ELF for cheats, saves, FTP, and a web UI.",
}


def release(tag: str, assets: list[dict]) -> dict:
    return {"tag_name": tag, "assets": assets}


def asset(name: str, url: str | None = None, digest: str | None = None) -> dict:
    item = {
        "name": name,
        "browser_download_url": url
        or f"https://github.com/aloksaurabh/elf-arsenal/releases/download/v9.9.9/{name}",
    }
    if digest is not None:
        item["digest"] = digest
    return item


class FindAssetTests(unittest.TestCase):
    def test_exact_name_wins_over_other_pattern_matches(self):
        assets = [
            asset("elf-arsenal-v1.6.21.tar.gz"),
            asset("elf-arsenal-extra.elf"),
            asset("elf-arsenal.elf"),
        ]
        found = update_payloads.find_asset(assets, "elf-arsenal.elf", "elf-arsenal*.elf")
        self.assertEqual(found["name"], "elf-arsenal.elf")

    def test_pattern_fallback_when_exact_name_is_absent(self):
        assets = [asset("elf-arsenal_1.6.6.elf"), asset("notes.txt")]
        found = update_payloads.find_asset(assets, "elf-arsenal.elf", "elf-arsenal*.elf")
        self.assertEqual(found["name"], "elf-arsenal_1.6.6.elf")

    def test_ambiguous_pattern_is_an_error(self):
        assets = [asset("elf-arsenal_1.elf"), asset("elf-arsenal_2.elf")]
        with self.assertRaises(update_payloads.SourceError):
            update_payloads.find_asset(assets, "elf-arsenal.elf", "elf-arsenal*.elf")

    def test_missing_asset_is_an_error(self):
        with self.assertRaises(update_payloads.SourceError):
            update_payloads.find_asset([asset("readme.txt")], "elf-arsenal.elf", "elf-arsenal*.elf")


class UpdateCatalogTests(unittest.TestCase):
    def test_same_tag_does_not_download(self):
        def fetch(_repo):
            return release(
                "v1.6.21",
                [asset("elf-arsenal.elf", CATALOG["payloads"][0]["url"])],
            )

        def download(_url):
            raise AssertionError("download should not run when the tag is unchanged")

        updated, changed, errors = update_payloads.update_catalog(
            CATALOG, [SOURCE], fetch, download
        )
        self.assertFalse(changed)
        self.assertEqual(errors, [])
        self.assertEqual(updated["payloads"][0]["checksum"], SHA)
        self.assertEqual(list(updated.keys()), ["name", "payloads"])

    def test_new_tag_updates_version_url_and_checksum(self):
        new_url = "https://github.com/aloksaurabh/elf-arsenal/releases/download/v1.6.22/elf-arsenal.elf"

        def fetch(_repo):
            return release(
                "v1.6.22",
                [asset("elf-arsenal.elf", new_url, digest=f"sha256:{OTHER_SHA}")],
            )

        updated, changed, errors = update_payloads.update_catalog(
            CATALOG, [SOURCE], fetch, lambda _url: OTHER_SHA
        )
        self.assertTrue(changed)
        self.assertEqual(errors, [])
        entry = updated["payloads"][0]
        self.assertEqual(entry["version"], "v1.6.22")
        self.assertEqual(entry["url"], new_url)
        self.assertEqual(entry["checksum"], OTHER_SHA)
        self.assertEqual(entry["name"], "Elf Arsenal")
        self.assertEqual(entry["filename"], "elf-arsenal.elf")

    def test_pattern_fallback_is_used_for_a_new_tag(self):
        new_url = "https://github.com/aloksaurabh/elf-arsenal/releases/download/v1.7.0/elf-arsenal-v1.7.0.elf"

        def fetch(_repo):
            return release("v1.7.0", [asset("elf-arsenal-v1.7.0.elf", new_url)])

        updated, changed, errors = update_payloads.update_catalog(
            CATALOG, [SOURCE], fetch, lambda _url: OTHER_SHA
        )
        self.assertTrue(changed)
        self.assertEqual(errors, [])
        self.assertEqual(updated["payloads"][0]["url"], new_url)
        self.assertEqual(updated["payloads"][0]["filename"], "elf-arsenal.elf")

    def test_api_failure_keeps_the_existing_entry(self):
        def fetch(_repo):
            raise update_payloads.SourceError("HTTP 503")

        updated, changed, errors = update_payloads.update_catalog(
            CATALOG, [SOURCE], fetch, lambda _url: OTHER_SHA
        )
        self.assertFalse(changed)
        self.assertEqual(len(errors), 1)
        self.assertEqual(updated["payloads"], [update_payloads.normalize_entry(CATALOG["payloads"][0])])

    def test_missing_asset_keeps_the_existing_entry(self):
        def fetch(_repo):
            return release("v1.6.22", [asset("elf-arsenal-v1.6.22.tar.gz")])

        updated, changed, errors = update_payloads.update_catalog(
            CATALOG, [SOURCE], fetch, lambda _url: OTHER_SHA
        )
        self.assertFalse(changed)
        self.assertIn("no asset", errors[0])
        self.assertEqual(updated["payloads"][0]["version"], "v1.6.21")
        self.assertEqual(updated["payloads"][0]["checksum"], SHA)

    def test_digest_mismatch_does_not_publish(self):
        def fetch(_repo):
            return release(
                "v1.6.22",
                [asset("elf-arsenal.elf", digest="sha256:" + ("cd" * 32))],
            )

        updated, changed, errors = update_payloads.update_catalog(
            CATALOG, [SOURCE], fetch, lambda _url: OTHER_SHA
        )
        self.assertFalse(changed)
        self.assertIn("does not match", errors[0])
        self.assertEqual(updated["payloads"][0]["version"], "v1.6.21")

    def test_unmanaged_entry_is_preserved_when_another_source_fails(self):
        extra = {
            "name": "Other",
            "filename": "other.elf",
            "url": "https://example.com/other.elf",
            "version": "v1",
            "checksum": SHA,
        }
        catalog = {
            "name": CATALOG["name"],
            "payloads": [CATALOG["payloads"][0], extra],
        }

        def fetch(_repo):
            raise update_payloads.SourceError("down")

        updated, changed, errors = update_payloads.update_catalog(
            catalog, [SOURCE], fetch, lambda _url: OTHER_SHA
        )
        self.assertFalse(changed)
        self.assertEqual(errors[0].split(":")[0], "aloksaurabh/elf-arsenal (elf-arsenal.elf)")
        self.assertEqual([item["filename"] for item in updated["payloads"]], ["elf-arsenal.elf", "other.elf"])

    def test_new_source_is_appended(self):
        newbie = {
            "repo": "example/widget",
            "name": "Widget",
            "filename": "widget.elf",
            "asset": "widget.elf",
            "asset_pattern": "widget*.elf",
            "description": "A widget",
        }
        url = "https://github.com/example/widget/releases/download/v0.1.0/widget.elf"

        def fetch(repo):
            if repo == "aloksaurabh/elf-arsenal":
                return release("v1.6.21", [asset("elf-arsenal.elf", CATALOG["payloads"][0]["url"])])
            return release("v0.1.0", [asset("widget.elf", url)])

        updated, changed, errors = update_payloads.update_catalog(
            CATALOG, [SOURCE, newbie], fetch, lambda _url: OTHER_SHA
        )
        self.assertTrue(changed)
        self.assertEqual(errors, [])
        self.assertEqual(updated["payloads"][1]["filename"], "widget.elf")
        self.assertEqual(updated["payloads"][1]["version"], "v0.1.0")
        self.assertEqual(updated["payloads"][0]["version"], "v1.6.21")


class ValidateTests(unittest.TestCase):
    def test_name_must_precede_payloads(self):
        raw = '{"payloads": [], "name": "X"}\n'
        with self.assertRaises(ValueError):
            update_payloads.validate_catalog(json.loads(raw), raw)

    def test_render_puts_name_first(self):
        text = update_payloads.render_catalog(CATALOG["name"], CATALOG["payloads"])
        self.assertLess(text.find('"name"'), text.find('"payloads"'))
        parsed = json.loads(text)
        self.assertEqual(list(parsed.keys())[:2], ["name", "payloads"])

    def test_rejects_bad_checksum(self):
        bad = json.loads(json.dumps(CATALOG))
        bad["payloads"][0]["checksum"] = "abc"
        with self.assertRaises(ValueError):
            update_payloads.validate_catalog(bad)


class MainTests(unittest.TestCase):
    def _write(self, directory: Path, catalog: dict, sources: list) -> tuple[Path, Path]:
        catalog_path = directory / "payloads.json"
        sources_path = directory / "sources.json"
        catalog_path.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
        sources_path.write_text(json.dumps({"sources": sources}, indent=2) + "\n", encoding="utf-8")
        return catalog_path, sources_path

    def test_api_failure_does_not_modify_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path, sources_path = self._write(root, CATALOG, [SOURCE])
            original = catalog_path.read_bytes()

            def fetch(_repo):
                raise update_payloads.SourceError("HTTP 500")

            with mock.patch.object(update_payloads, "fetch_latest_release", fetch):
                code = update_payloads.main(
                    ["--catalog", str(catalog_path), "--sources", str(sources_path)]
                )
            self.assertEqual(code, 1)
            self.assertEqual(catalog_path.read_bytes(), original)
            self.assertFalse((root / "payloads.json.tmp").exists())

    def test_successful_update_writes_valid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale = json.loads(json.dumps(CATALOG))
            stale["payloads"][0]["version"] = "v0.0.1"
            catalog_path, sources_path = self._write(root, stale, [SOURCE])
            new_url = "https://github.com/aloksaurabh/elf-arsenal/releases/download/v1.6.21/elf-arsenal.elf"

            def fetch(_repo):
                return release("v1.6.21", [asset("elf-arsenal.elf", new_url, digest=f"sha256:{SHA}")])

            with mock.patch.object(update_payloads, "fetch_latest_release", fetch), mock.patch.object(
                update_payloads, "sha256_url", return_value=SHA
            ):
                code = update_payloads.main(
                    ["--catalog", str(catalog_path), "--sources", str(sources_path)]
                )
            self.assertEqual(code, 0)
            written = catalog_path.read_text(encoding="utf-8")
            update_payloads.validate_catalog(json.loads(written), written)
            self.assertLess(written.find('"name"'), written.find('"payloads"'))
            self.assertIn('"version": "v1.6.21"', written)
            self.assertIn(SHA, written)

    def test_invalid_render_does_not_replace_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale = json.loads(json.dumps(CATALOG))
            stale["payloads"][0]["version"] = "v0.0.1"
            catalog_path, sources_path = self._write(root, stale, [SOURCE])
            original = catalog_path.read_bytes()

            def fetch(_repo):
                return release(
                    "v1.6.21",
                    [asset("elf-arsenal.elf", CATALOG["payloads"][0]["url"])],
                )

            with mock.patch.object(update_payloads, "fetch_latest_release", fetch), mock.patch.object(
                update_payloads, "sha256_url", return_value=SHA
            ), mock.patch.object(
                update_payloads, "render_catalog", side_effect=ValueError("name must appear before payloads")
            ):
                code = update_payloads.main(
                    ["--catalog", str(catalog_path), "--sources", str(sources_path)]
                )
            self.assertEqual(code, 1)
            self.assertEqual(catalog_path.read_bytes(), original)

    def test_validate_only_accepts_the_repo_catalog(self):
        repo_catalog = Path(__file__).resolve().parents[1] / "payloads.json"
        code = update_payloads.main(["--validate-only", "--catalog", str(repo_catalog)])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
