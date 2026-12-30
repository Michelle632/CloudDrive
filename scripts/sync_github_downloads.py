#!/usr/bin/env python3
"""
Snapshot NS Cloud Drive GitHub Release download counts into isolated VPS Supabase
schema `clouddrive` (binary-only downloads excluding .sha256 sidecars).

Zero external dependencies (Python 3 stdlib only).
Never prints or logs secret keys.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Tuple

GITHUB_RELEASES_URL = "https://api.github.com/repos/naborajs/CloudDrive/releases?per_page=100"
DEFAULT_ENV_PATH = "/home/ubuntu/supabase-project/.env"
DEFAULT_SUPABASE_URL = "http://127.0.0.1:8001"
LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


def load_env_file(path: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not os.path.isfile(path):
        return values
    with open(path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            values[key] = val
    return values


def classify_asset(asset_name: str) -> str:
    lower = asset_name.lower()
    if lower.endswith(".sha256") or lower.endswith(".sha512") or lower.endswith(".sig"):
        return "checksum"
    if lower.endswith(".apk"):
        return "android_apk"
    if "linux" in lower and (lower.endswith(".tar.gz") or lower.endswith(".tgz") or lower.endswith(".appimage")):
        return "linux_tar"
    if "windows" in lower and lower.endswith(".zip"):
        return "win_zip"
    if lower == "nsclouddrive.exe" or (lower.endswith(".exe") and "bridge" not in lower):
        return "win_exe"
    return "other"


def fetch_all_releases(token: Optional[str] = None) -> List[dict]:
    releases: List[dict] = []
    next_url: Optional[str] = GITHUB_RELEASES_URL
    pages = 0
    while next_url and pages < 20:
        pages += 1
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "NSCloudDrive-DownloadSnapshot/1.0",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(next_url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            if isinstance(payload, list):
                releases.extend(payload)
            link_header = resp.headers.get("Link", "")
            m = LINK_NEXT_RE.search(link_header)
            next_url = m.group(1) if m else None
    return releases


def build_snapshot(releases: List[dict], captured_at: str) -> Tuple[List[dict], dict]:
    rows: List[dict] = []
    totals = {
        "id": 1,
        "updated_at": captured_at,
        "releases_count": len(releases),
        "raw_downloads_total": 0,
        "binary_downloads_total": 0,
        "checksum_downloads_total": 0,
        "win_zip_downloads": 0,
        "win_exe_downloads": 0,
        "linux_downloads": 0,
        "android_downloads": 0,
        "other_downloads": 0,
    }

    for rel in releases:
        tag = str(rel.get("tag_name") or "").strip()
        if not tag:
            continue
        for asset in rel.get("assets") or []:
            name = str(asset.get("name") or "").strip()
            if not name:
                continue
            count = max(0, int(asset.get("download_count") or 0))
            kind = classify_asset(name)
            rows.append(
                {
                    "captured_at": captured_at,
                    "tag_name": tag,
                    "asset_name": name,
                    "asset_kind": kind,
                    "download_count": count,
                }
            )
            totals["raw_downloads_total"] += count
            if kind == "checksum":
                totals["checksum_downloads_total"] += count
            else:
                totals["binary_downloads_total"] += count
                if kind == "win_zip":
                    totals["win_zip_downloads"] += count
                elif kind == "win_exe":
                    totals["win_exe_downloads"] += count
                elif kind == "linux_tar":
                    totals["linux_downloads"] += count
                elif kind == "android_apk":
                    totals["android_downloads"] += count
                else:
                    totals["other_downloads"] += count

    return rows, totals


def postgrest_request(
    base_url: str,
    service_key: str,
    method: str,
    path: str,
    body: object,
    prefer: str = "return=minimal",
) -> bytes:
    url = f"{base_url.rstrip('/')}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else b""
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Accept-Profile": "clouddrive",
        "Content-Profile": "clouddrive",
        "Prefer": prefer,
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync NS Cloud Drive GitHub release downloads to VPS Supabase.")
    parser.add_argument("--env-file", default=DEFAULT_ENV_PATH)
    parser.add_argument("--supabase-url", default=os.environ.get("SUPABASE_INTERNAL_URL", DEFAULT_SUPABASE_URL))
    parser.add_argument("--prune", action="store_true", help="Also run daily rollup + prune_telemetry_tables()")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    env_map = load_env_file(args.env_file)
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or env_map.get("SERVICE_ROLE_KEY", "")
    gh_token = os.environ.get("GITHUB_TOKEN") or None

    captured_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    releases = fetch_all_releases(token=gh_token)
    rows, totals = build_snapshot(releases, captured_at)

    summary = (
        f"[{captured_at}] releases={totals['releases_count']} "
        f"binary={totals['binary_downloads_total']} "
        f"(zip={totals['win_zip_downloads']} exe={totals['win_exe_downloads']} "
        f"linux={totals['linux_downloads']} apk={totals['android_downloads']} other={totals['other_downloads']}) "
        f"checksum={totals['checksum_downloads_total']} raw={totals['raw_downloads_total']} "
        f"asset_rows={len(rows)}"
    )

    if args.dry_run:
        print("DRY-RUN " + summary)
        return 0

    if not service_key:
        print("ERROR: SERVICE_ROLE_KEY not found in env or env-file.", file=sys.stderr)
        return 2

    # Insert snapshot rows in batches to keep payload bounded.
    batch_size = 200
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        postgrest_request(
            args.supabase_url,
            service_key,
            "POST",
            "/rest/v1/release_download_snapshots",
            batch,
            prefer="resolution=merge-duplicates,return=minimal",
        )

    postgrest_request(
        args.supabase_url,
        service_key,
        "POST",
        "/rest/v1/release_downloads_latest?on_conflict=id",
        totals,
        prefer="resolution=merge-duplicates,return=minimal",
    )

    # Refresh today's rollup so binary download total/delta stays current.
    postgrest_request(
        args.supabase_url,
        service_key,
        "POST",
        "/rest/v1/rpc/refresh_daily_rollup",
        {},
        prefer="return=minimal",
    )

    prune_msg = ""
    if args.prune:
        raw = postgrest_request(
            args.supabase_url,
            service_key,
            "POST",
            "/rest/v1/rpc/prune_telemetry_tables",
            {},
            prefer="return=representation",
        )
        prune_msg = f" prune={raw.decode('utf-8', errors='replace').strip()}"

    print(summary + prune_msg)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"HTTP_ERROR {exc.code}: {body}", file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
