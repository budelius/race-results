#!/usr/bin/env python3
"""Compute participant statistics from a scraped RaceResult JSON file.

Reads the bundle produced by ``scrape.py`` and prints a Markdown report covering:
  - total participants
  - gender split
  - country distribution
  - age-group / class distribution
  - club / contest breakdown when those fields exist

Usage:
    python stats.py participants_351313.json
    python stats.py participants_351313.json --json   # machine readable
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import re
import sys
from typing import Iterable

GENDER_KEYS = ("Sex", "Gender", "MaleFemale", "M/F", "M/W", "Geschlecht")
COUNTRY_KEYS = ("Country", "Nation", "Nationality", "Land", "Nat.")
AGEGROUP_KEYS = ("AgeGroup", "AG", "Class", "Klasse", "Category", "Kategorie")
CLUB_KEYS = ("Club", "Team", "Verein")
CONTEST_KEYS = ("Contest", "Wettbewerb", "Race", "Distance", "Strecke")
DOB_KEYS = ("DateOfBirth", "DOB", "Geburtsdatum", "YearOfBirth", "YOB", "Birthyear")


def first_present(row: dict, keys: Iterable[str]) -> str | None:
    for k in keys:
        if k in row and row[k] not in (None, "", "—"):
            return str(row[k]).strip()
    # Case-insensitive fallback.
    lower = {k.lower(): k for k in row}
    for k in keys:
        ck = lower.get(k.lower())
        if ck and row[ck] not in (None, "", "—"):
            return str(row[ck]).strip()
    return None


def parse_year(value: str) -> int | None:
    if not value:
        return None
    m = re.search(r"(19|20)\d{2}", value)
    return int(m.group(0)) if m else None


def derive_age_bucket(year: int, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    age = today.year - year
    bucket_start = (age // 10) * 10
    return f"{bucket_start}-{bucket_start + 9}"


def histogram(values: Iterable[str | None]) -> list[tuple[str, int]]:
    counter: collections.Counter[str] = collections.Counter()
    for v in values:
        counter[v if v else "(unknown)"] += 1
    return counter.most_common()


def render_table(title: str, rows: list[tuple[str, int]], total: int) -> str:
    lines = [f"### {title}", "", "| Value | Count | Share |", "|---|---:|---:|"]
    for label, count in rows:
        share = (count / total * 100) if total else 0.0
        lines.append(f"| {label} | {count} | {share:.1f}% |")
    lines.append("")
    return "\n".join(lines)


def analyze(rows: list[dict]) -> dict:
    total = len(rows)
    genders = histogram(first_present(r, GENDER_KEYS) for r in rows)
    countries = histogram(first_present(r, COUNTRY_KEYS) for r in rows)
    age_groups = histogram(first_present(r, AGEGROUP_KEYS) for r in rows)
    clubs = histogram(first_present(r, CLUB_KEYS) for r in rows)
    contests = histogram(first_present(r, CONTEST_KEYS) for r in rows)

    derived_age_buckets: collections.Counter[str] = collections.Counter()
    for r in rows:
        raw = first_present(r, DOB_KEYS)
        year = parse_year(raw) if raw else None
        if year:
            derived_age_buckets[derive_age_bucket(year)] += 1
        else:
            derived_age_buckets["(unknown)"] += 1

    return {
        "total": total,
        "gender": genders,
        "countries": countries,
        "age_groups": age_groups,
        "age_buckets_from_dob": derived_age_buckets.most_common(),
        "clubs_top20": clubs[:20],
        "club_count": len([c for c, _ in clubs if c != "(unknown)"]),
        "contests": contests,
    }


def render_report(event_id: str, stats: dict) -> str:
    total = stats["total"]
    out = [f"# Race {event_id} — Participant Statistics", "",
           f"**Total participants:** {total}", ""]

    if stats["contests"]:
        out.append(render_table("Contests", stats["contests"], total))
    out.append(render_table("Gender", stats["gender"], total))
    out.append(render_table(f"Countries ({len([c for c, _ in stats['countries'] if c != '(unknown)'])} unique)",
                            stats["countries"], total))
    if stats["age_groups"] and any(label != "(unknown)" for label, _ in stats["age_groups"]):
        out.append(render_table("Age groups (as published)", stats["age_groups"], total))
    out.append(render_table("Age buckets (decades, derived from DOB)",
                            stats["age_buckets_from_dob"], total))
    if stats["clubs_top20"]:
        out.append(render_table(f"Top clubs / teams (of {stats['club_count']} unique)",
                                stats["clubs_top20"], total))

    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", help="JSON file produced by scrape.py")
    ap.add_argument("--json", action="store_true", help="emit raw stats as JSON")
    ap.add_argument("--list", default=None,
                    help="only analyze a specific list name from the bundle")
    args = ap.parse_args()

    with open(args.input, encoding="utf-8") as fh:
        bundle = json.load(fh)

    event_id = bundle.get("event_id", "?")
    lists = bundle.get("lists", {})
    if args.list:
        rows = lists.get(args.list, [])
    else:
        # Merge by RaceID/Bib if present, else just concatenate.
        seen: dict[str, dict] = {}
        rows = []
        for name, items in lists.items():
            for r in items:
                pid = str(r.get("Bib") or r.get("RaceID") or r.get("ID") or "")
                if pid:
                    if pid in seen:
                        seen[pid].update(r)
                    else:
                        seen[pid] = dict(r)
                        rows.append(seen[pid])
                else:
                    rows.append(r)

    stats = analyze(rows)
    # Force UTF-8 on stdout so non-ASCII race/club names don't break on
    # consoles that default to a legacy code page (e.g. Windows cp1252).
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    if args.json:
        json.dump(stats, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render_report(str(event_id), stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
