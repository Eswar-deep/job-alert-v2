# JobAlert

Real-time job detection by polling ATS platforms directly through their public,
unauthenticated JSON APIs — upstream of aggregators like Simplify, which lag
postings by hours.

## Why this exists

Aggregators re-publish what the ATS already made public. Polling the ATS itself
removes that hop. Measured median detection lag is written to
`metrics/latency.jsonl` every cycle; without that number "real-time" is an
unsupported claim.

## Architecture

```
ats_companies (Mongo)          board registry — 2,160 validated boards
        │
        ▼
scrapers/ats/*.py              poll every active board concurrently
        │
        ▼
matching/rules.py              regex strips obvious non-engineering roles
        │                      (strict=False — seniority is not judged here)
        ▼
jobs (Mongo)                   seen-jobs dedup — nothing is processed twice
        │
        ▼
pipeline/enrich.py             fetch descriptions, post-dedup only
        │
        ▼
notify/ntfy.py                 push
```

Two datastores, both in Mongo, both with local fallbacks:

| Store | Collection | Holds | Fallback |
|---|---|---|---|
| Board registry | `ats_companies` | which sites to poll | `discovery/boards.json` |
| Seen jobs | `jobs` | every job already processed | `storage/jobs.db` (SQLite) |

## Platform coverage

| Platform | Boards | Descriptions | Timestamp |
|---|---:|---|---|
| Greenhouse | 785 | via enrich | exact |
| Ashby | 566 | inline | exact |
| Lever | 289 | inline | exact (`createdAt` only) |
| Workday | 175 | via enrich | day-granularity only |
| SmartRecruiters | 233 | scraper not yet written | — |
| Workable | 110 | scraper not yet written | — |
| Recruitee | 2 | scraper not yet written | — |

Lever and Ashby return full descriptions in the list response, so `enrich.py`
skips them. Greenhouse and Workday don't, so each job carries a `detail_ref`
URL that `enrich.py` fetches lazily — only for jobs that survive filtering and
dedup, which avoids roughly doubling request volume on descriptions that get
discarded anyway.

Workday exposes only relative posting text ("Posted 3 Days Ago"), so its
latency numbers are best-effort, not precise.

## Setup

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows
pip install -r requirements.txt
cp .env.example .env            # then fill in MONGO_URI and NTFY_TOPIC
```

Populate the board registry (idempotent, re-runnable):

```bash
python -m discovery.bootstrap
```

## Running

```bash
python -m pipeline.runner --once     # one cycle
python -m pipeline.runner --seed     # store every open job, notify nothing
python -m pipeline.runner            # loop at POLL_SECONDS
```

Individual scrapers take a window in minutes (`0` = all open jobs):

```bash
python -m scrapers.ats.greenhouse 240
python -m scrapers.ats.lever 240
python -m scrapers.ats.ashby 240
python -m scrapers.ats.workday 240
```

Diagnostics:

```bash
python -m tools.probe_check                                  # registry pass-rate per platform
python -m tools.probe_check --revalidate smartrecruiters     # re-probe live
python -m tools.inspect_drops 240                            # what the filter rejected, and why
```

## Invariants

These are load-bearing — breaking one breaks the thesis:

- `aiohttp` only in scrapers. Never `requests`.
- Scrapers read boards from the registry. Never hardcoded lists.
- One failing board must not kill a cycle; one failing platform must not kill
  the other platforms.
- All timestamps tz-aware UTC.
- Full type hints.

## Known gaps

- **No LLM matching layer yet.** `pipeline/types.py` defines the `Matcher`
  protocol and `ScoredJob`, but nothing implements it. The intended design is a
  cheap model judging each job against a short hand-written profile summary,
  running after dedup and enrich, before notification. `matching/rules.py` runs
  with `strict=False` specifically to leave that judgment to the model.
- SmartRecruiters, Workable, and Recruitee are validated in the registry but
  have no scrapers.
- `discovery/bootstrap.py` probes SmartRecruiters by job count, not HTTP
  status: that API returns `200 {"totalFound": 0}` for companies that don't
  exist, so status alone silently validates dead slugs.
