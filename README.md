# race-results

Tooling to scrape a public RaceResult event participant list and report
statistics on countries, age groups, gender, contests, and clubs.

The page at `https://my.raceresult.com/<event_id>/participants` renders its
data client-side from the `RRPublish` JSON endpoint. Static `curl` of the HTML
returns an empty shell; this repo talks to the JSON endpoint instead.

## Why a local script?

The Claude Code sandbox this repository was generated in blocks all outbound
HTTP, including `my.raceresult.com`, so the scrape has to run from a machine
with network access. The two scripts have no third-party dependencies — only
the Python 3.10+ standard library.

## Usage

```bash
# 1. Scrape (writes participants_351313.json)
python scrape.py 351313

# 2. Render a Markdown report
python stats.py participants_351313.json > report.md

# Or get the raw numbers as JSON
python stats.py participants_351313.json --json
```

`scrape.py` discovers every list the public page exposes and merges the rows by
`Bib` / `RaceID` so participants registered for multiple contests are counted
once. `stats.py` looks for the usual RaceResult field names
(`Sex`/`MaleFemale`, `Country`/`Nation`, `AgeGroup`/`Class`, `Contest`,
`Club`/`Team`, `DateOfBirth`) and falls back to deriving 10-year age buckets
from the year of birth when no published age class is present.

## Output sections

- **Contests** — distribution across the races offered at the event.
- **Gender** — male / female / other / unspecified split.
- **Countries** — count and share per country code, plus a unique-country
  total in the header.
- **Age groups (as published)** — only shown when the event publishes them.
- **Age buckets** — decade buckets (20-29, 30-39, …) derived from DOB.
- **Top clubs / teams** — top 20, with the total number of unique clubs.

If the event ID points at a non-public event the scraper will print an error;
RaceResult requires the organizer to enable the participant list publicly for
the JSON endpoint to respond.
