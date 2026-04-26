#!/usr/bin/env python3
"""Scrape participants from a RaceResult public event page.

RaceResult exposes participant lists through the `RRPublish` JSON endpoint that
backs the HTML page at `my.raceresult.com/<event_id>/participants`. The page
itself is rendered client-side, so a plain GET on the HTML returns no data.

This script:
  1. Looks up the event metadata (the `noname` token used for the public API).
  2. Asks RaceResult which lists are exposed for the public "participants" page.
  3. Downloads every list and merges the rows into a normalized JSON file.

Usage:
    python scrape.py 351313                 # writes participants_351313.json
    python scrape.py 351313 -o out.json     # custom output path
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from typing import Any

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
BASE = "https://my.raceresult.com"


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json,*/*"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # RaceResult sometimes wraps responses in `;` or other noise.
        return json.loads(raw.strip().lstrip(")]}',\n").rstrip(";"))


def _get_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_event_token(event_id: str) -> str:
    """Pull the noname / publish token used as the auth key for the public API."""
    info = _get_json(f"{BASE}/{event_id}/RRPublish/data/config?page=participants&noname=true")
    # Token lives under `key` for current RaceResult deployments.
    if isinstance(info, dict):
        for k in ("key", "Key", "noname"):
            if k in info and isinstance(info[k], str):
                return info[k]
    return ""


def fetch_lists(event_id: str, key: str) -> list[str]:
    cfg = _get_json(
        f"{BASE}/{event_id}/RRPublish/data/config?page=participants&noname=true&key={key}"
    )
    lists: list[str] = []
    if isinstance(cfg, dict):
        for section in cfg.get("lists", []) or []:
            name = section.get("name") if isinstance(section, dict) else None
            if name:
                lists.append(name)
        for ct in cfg.get("contests", []) or []:
            if isinstance(ct, dict) and ct.get("name"):
                lists.append(f"contest:{ct['name']}")
    return lists


def fetch_list(event_id: str, key: str, list_name: str) -> dict:
    params = {
        "key": key,
        "listname": list_name,
        "page": "participants",
        "contest": "0",
        "r": "all",
        "l": list_name,
    }
    url = f"{BASE}/{event_id}/RRPublish/data/list?" + urllib.parse.urlencode(params)
    return _get_json(url)


def normalize(raw: dict) -> list[dict]:
    """Flatten a RaceResult list payload into [{field: value}, ...]."""
    fields = raw.get("list", {}).get("Fields") or raw.get("Fields") or []
    field_names = [f.get("Label") or f.get("Expression") or f"f{i}" for i, f in enumerate(fields)]
    rows: list[dict] = []
    data = raw.get("data") or {}
    if isinstance(data, dict):
        groups = list(data.values())
    else:
        groups = [data]
    for group in groups:
        for row in group or []:
            if isinstance(row, list):
                rows.append({field_names[i] if i < len(field_names) else f"f{i}": v
                             for i, v in enumerate(row)})
            elif isinstance(row, dict):
                rows.append(row)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("event_id", help="numeric event id, e.g. 351313")
    ap.add_argument("-o", "--output", default=None, help="output JSON path")
    args = ap.parse_args()

    out_path = args.output or f"participants_{args.event_id}.json"

    print(f"[*] Fetching event token for {args.event_id} ...", file=sys.stderr)
    key = fetch_event_token(args.event_id)
    if not key:
        print("[!] Could not obtain a publish token; the event may not be public.",
              file=sys.stderr)
        return 1

    print(f"[*] Discovering lists ...", file=sys.stderr)
    list_names = fetch_lists(args.event_id, key) or ["Participants"]
    print(f"    found: {list_names}", file=sys.stderr)

    bundle: dict[str, Any] = {"event_id": args.event_id, "lists": {}}
    for name in list_names:
        try:
            raw = fetch_list(args.event_id, key, name)
            bundle["lists"][name] = normalize(raw)
            print(f"    {name}: {len(bundle['lists'][name])} rows", file=sys.stderr)
        except Exception as exc:
            print(f"    {name}: failed ({exc})", file=sys.stderr)

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(bundle, fh, ensure_ascii=False, indent=2)
    print(f"[+] Wrote {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
