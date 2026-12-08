#!/usr/bin/env python3
"""Scrape participants from a RaceResult public event page.

RaceResult exposes participant lists through the `RRPublish` JSON endpoint that
backs the HTML page at `my.raceresult.com/<event_id>/participants`. The page
itself is rendered client-side, so a plain GET on the HTML returns no data.

This script:
  1. Looks up the event metadata to get the publish `key` token.
  2. Reads the configured participant lists (each list has a Contest filter
     and a list ID; one list with Contest=0 typically returns every contest
     grouped by name).
  3. Downloads every unique list, normalizes the row schema, dedupes by the
     RaceResult participant ID, and writes a single JSON bundle.

Usage:
    python scrape.py 351313                 # writes participants_351313.json
    python scrape.py 351313 -o out.json     # custom output path
    python scrape.py 351313 --keep-empty    # don't filter placeholder bibs
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from typing import Any

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
BASE = "https://my.raceresult.com"

# Map RaceResult API column expressions onto friendlier names that stats.py
# already understands. Anything not in this map is passed through verbatim.
FIELD_ALIASES: dict[str, str] = {
    "BIB": "Bib",
    "ID": "ID",
    "LASTNAME": "LastName",
    "FIRSTNAME": "FirstName",
    "GenderMF": "Sex",
    "NATION.IOCNAME": "Nation",
    "NATION.HOMENAME": "Nation",
    "NATION": "Nation",
    "CLUB": "Club",
    "Startblock": "Startblock",
    "Startzeit": "Startzeit",
    "AgeGroup": "AgeGroup",
    "AG": "AgeGroup",
    "Class": "Class",
    "DateOfBirth": "DateOfBirth",
    "YearOfBirth": "YearOfBirth",
}

# Background-color formula columns are layout junk, drop them.
SKIP_FIELD_PATTERNS = (
    re.compile(r'BG\(.*\)', re.IGNORECASE),
    re.compile(r'^"BG\("'),
    re.compile(r'^""$'),
)

# Some lists return localized country names (NATION.HOMENAME) instead of the
# 3-letter IOC code (NATION.IOCNAME). For participants present in both kinds of
# list our dedupe keeps the IOC value, but participants only present in a
# HOMENAME list would otherwise split the country counts. Normalize the most
# common ones so stats group cleanly.
HOMENAME_TO_IOC = {
    "deutschland": "GER",
    "österreich": "AUT",
    "oesterreich": "AUT",
    "schweiz": "SUI",
    "italia": "ITA",
    "italien": "ITA",
    "france": "FRA",
    "frankreich": "FRA",
    "belgique": "BEL",
    "belgien": "BEL",
    "nederland": "NED",
    "nederland/holland": "NED",
    "niederlande": "NED",
    "luxembourg": "LUX",
    "luxemburg": "LUX",
    "españa": "ESP",
    "spanien": "ESP",
    "portugal": "POR",
    "sverige": "SWE",
    "schweden": "SWE",
    "hrvatska": "CRO",
    "kroatien": "CRO",
    "united kingdom": "GBR",
    "großbritannien": "GBR",
    "united states of america": "USA",
    "vereinigte staaten": "USA",
}


def _normalize_nation(value: str) -> str:
    if not isinstance(value, str):
        return value
    v = value.strip()
    if not v or len(v) <= 3:
        return v
    return HOMENAME_TO_IOC.get(v.lower(), v)


def _get_json(url: str) -> Any:
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json,*/*"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return json.loads(raw.strip().lstrip(")]}',\n").rstrip(";"))


def fetch_config(event_id: str, key: str = "") -> dict:
    qs = "page=participants&noname=true"
    if key:
        qs += f"&key={key}"
    return _get_json(f"{BASE}/{event_id}/RRPublish/data/config?{qs}")


def fetch_list(event_id: str, key: str, list_name: str, contest: str, list_id: str) -> dict:
    params = {
        "key": key,
        "listname": list_name,
        "page": "participants",
        "contest": contest,
        "r": "all",
        "l": list_id,
    }
    url = f"{BASE}/{event_id}/RRPublish/data/list?" + urllib.parse.urlencode(params)
    return _get_json(url)


def parse_contests(cfg: dict) -> dict[str, str]:
    """Return {contest_id_str: contest_name} from the event config."""
    raw = cfg.get("contests")
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            out[str(k)] = str(v)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                out[str(item.get("ID") or item.get("id") or "")] = str(item.get("name") or item.get("Name") or "")
    return out


def _is_skip_field(expr: str) -> bool:
    return any(p.search(expr) for p in SKIP_FIELD_PATTERNS)


def _strip_group_prefix(group_name: str) -> str:
    # Group keys look like "#5_K85 - Heart of the Alps Ultra"; drop the "#N_".
    return re.sub(r"^#\d+_", "", group_name)


def normalize_list(raw: dict, default_contest: str = "", use_groups_as_contest: bool = False) -> list[dict]:
    """Flatten a RaceResult grouped list payload into a list of records.

    `default_contest` is applied to every row (e.g. "K7 - Nighttrail" for a
    list scoped to a single contest). When `use_groups_as_contest` is true the
    group keys (with their "#N_" sort prefix stripped) override the default —
    appropriate for an "all contests" list whose groups are contests, but not
    for team lists whose groups are team names.
    """
    data_fields: list[str] = raw.get("DataFields") or []
    if not data_fields:
        for f in raw.get("list", {}).get("Fields") or []:
            data_fields.append(f.get("Expression") or f.get("Label") or "")

    keep_idx = [i for i, expr in enumerate(data_fields) if expr and not _is_skip_field(expr)]
    out_keys = [FIELD_ALIASES.get(data_fields[i], data_fields[i]) for i in keep_idx]

    rows: list[dict] = []
    data = raw.get("data") or {}
    if isinstance(data, dict):
        groups = data.items()
    else:
        groups = [("", data)]

    for group_name, group_rows in groups:
        if use_groups_as_contest:
            contest_label = _strip_group_prefix(str(group_name)) or default_contest
        else:
            contest_label = default_contest
        for row in group_rows or []:
            if not isinstance(row, list):
                if isinstance(row, dict):
                    rec = {FIELD_ALIASES.get(k, k): v for k, v in row.items()}
                    if contest_label and not rec.get("Contest"):
                        rec["Contest"] = contest_label
                    rows.append(rec)
                continue
            record = {}
            for out_key, src_idx in zip(out_keys, keep_idx):
                if src_idx < len(row):
                    val = row[src_idx]
                    if out_key == "Nation":
                        val = _normalize_nation(val)
                    record[out_key] = val
            if contest_label and not record.get("Contest"):
                record["Contest"] = contest_label
            rows.append(record)
    return rows


def has_real_name(record: dict) -> bool:
    last = (record.get("LastName") or "").strip()
    first = (record.get("FirstName") or "").strip()
    return bool(last or first)


def dedupe(records: list[dict]) -> list[dict]:
    """Dedupe by participant ID (falling back to bib).

    Merge policy: first-seen non-empty wins. This matters when the same
    participant appears in two lists with different field formats (e.g. an
    IOC country code in one list and the localized country name in another) —
    we keep whichever value the first list provided rather than letting later
    lists clobber it.
    """
    seen: dict[str, dict] = {}
    ordered: list[dict] = []
    for r in records:
        pid = str(r.get("ID") or r.get("Bib") or "")
        if not pid:
            ordered.append(r)
            continue
        if pid in seen:
            for k, v in r.items():
                if v in (None, "", []):
                    continue
                if seen[pid].get(k) in (None, "", []):
                    seen[pid][k] = v
        else:
            seen[pid] = dict(r)
            ordered.append(seen[pid])
    return ordered


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("event_id", help="numeric event id, e.g. 351313")
    ap.add_argument("-o", "--output", default=None, help="output JSON path")
    ap.add_argument(
        "--keep-empty",
        action="store_true",
        help="keep rows with no participant name (placeholder bib reservations)",
    )
    args = ap.parse_args()

    out_path = args.output or f"participants_{args.event_id}.json"

    print(f"[*] Fetching event token for {args.event_id} ...", file=sys.stderr)
    cfg0 = fetch_config(args.event_id)
    key = cfg0.get("key") if isinstance(cfg0, dict) else ""
    if not key:
        print("[!] Could not obtain a publish token; the event may not be public.",
              file=sys.stderr)
        return 1

    cfg = fetch_config(args.event_id, key)
    event_name = cfg.get("eventname") or ""
    raw_lists = cfg.get("lists") or []
    contest_map = parse_contests(cfg)

    seen_ids: set[str] = set()
    list_specs: list[tuple[str, str, str]] = []
    for entry in raw_lists:
        if not isinstance(entry, dict):
            continue
        list_id = str(entry.get("ID") or "")
        if not list_id or list_id in seen_ids:
            continue
        seen_ids.add(list_id)
        list_specs.append(
            (str(entry.get("Name") or "Participants"), str(entry.get("Contest") or "0"), list_id)
        )

    print(f"[*] {event_name}: {len(list_specs)} unique participant lists", file=sys.stderr)

    all_records: list[dict] = []
    per_list: dict[str, int] = {}
    for name, contest, list_id in list_specs:
        try:
            raw = fetch_list(args.event_id, key, name, contest, list_id)
            # contest=0 means "all contests"; the API groups rows by contest
            # and the group keys are reliable contest names. For a single-
            # contest list, group keys may instead be team names — use the
            # config-resolved contest name as the default.
            is_all = contest in ("0", "", None)
            default_contest = "" if is_all else contest_map.get(contest, "")
            recs = normalize_list(
                raw,
                default_contest=default_contest,
                use_groups_as_contest=is_all,
            )
            all_records.extend(recs)
            per_list[f"{name} (contest={contest}, id={list_id})"] = len(recs)
            print(f"    {name} contest={contest} ({default_contest or 'all'}): {len(recs)} rows",
                  file=sys.stderr)
        except Exception as exc:
            print(f"    {name} contest={contest}: failed ({exc})", file=sys.stderr)

    deduped = dedupe(all_records)
    if not args.keep_empty:
        before = len(deduped)
        deduped = [r for r in deduped if has_real_name(r)]
        if before != len(deduped):
            print(
                f"[*] Filtered {before - len(deduped)} placeholder rows (no name); "
                f"use --keep-empty to retain.",
                file=sys.stderr,
            )

    bundle: dict[str, Any] = {
        "event_id": args.event_id,
        "event_name": event_name,
        "source": f"{BASE}/{args.event_id}/participants",
        "rows_per_list": per_list,
        "participants": deduped,
        # Back-compat with the older shape consumed by stats.py.
        "lists": {"Participants": deduped},
    }

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(bundle, fh, ensure_ascii=False, indent=2)
    print(f"[+] Wrote {out_path}: {len(deduped)} participants", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
