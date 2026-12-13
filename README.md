# ps5-payloads

Custom payload source for [PS5 Payload Manager](https://github.com/itsPLK/ps5-payload-manager) v0.3.0 and newer.

## Add this source

1. Open Payload Manager.
2. Go to **Settings → Manage Sources → Add Source**.
3. Paste this URL and press **Add**:

```
https://raw.githubusercontent.com/wilesy7404/ps5-payloads/main/payloads.json
```

The catalog is [Colton's PS5 Payloads](payloads.json). It currently publishes [Elf Arsenal](https://github.com/aloksaurabh/elf-arsenal).

A GitHub Actions workflow checks Elf Arsenal every 3 hours. When the latest release tag changes, it downloads `elf-arsenal.elf`, records that file's SHA-256, and commits the new version, URL, and checksum to `payloads.json`.

## Adding another payload

Append an entry to [`sources.json`](sources.json). Each entry maps a GitHub repository to an exact asset name and a fallback `asset_pattern` (`fnmatch`). The next workflow run adds it to `payloads.json` after the release asset downloads successfully.
