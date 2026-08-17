# JobAlert

Real-time job detection by polling ATS platforms directly through their public,
unauthenticated JSON APIs — upstream of aggregators like Simplify, which lag
postings by hours.

A cheap LLM then judges each new posting against your profile, so you only get
notified about jobs actually worth applying to.

## Why this exists

Aggregators re-publish what the ATS already made public. Polling the ATS itself
removes that hop. Measured median detection lag is written to
`metrics/latency.jsonl` every cycle; without that number "real-time" is an
unsupported claim.

## Architecture

```
ats_companies (Mongo)          board registry — ~2,100 validated boards
        │
        ▼
scrapers/ats/*.py              poll every active board concurrently
        │
        ▼
matching/rules.py              regex strips obvious non-engineering roles
        │                      (strict=False — seniority is NOT judged here)
        ▼
jobs (Mongo)                   seen-jobs dedup — nothing is processed twice
        │
        ▼
pipeline/enrich.py             fetch descriptions, post-dedup only
        │
        ▼
matching/llm.py                LLM judges fit against matching/profile.md
        │
        ▼
notify/ntfy.py                 push to your phone
```

Two datastores, both in Mongo, both with local fallbacks:

| Store | Collection | Holds | Fallback |
|---|---|---|---|
| Board registry | `ats_companies` | which sites to poll | `discovery/boards.json` |
| Seen jobs | `jobs` | every job already processed | `storage/jobs.db` (SQLite) |

The LLM only ever sees jobs that already survived the regex filter, dedup, and
enrichment — so it runs on a handful of postings per cycle, not thousands.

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

---

# Replicating this for yourself

Everything below assumes you want your own instance, tuned to your own profile.
Budget about 20 minutes. The only paid thing is optional.

## Prerequisites

| Thing | Needed for | Cost |
|---|---|---|
| Python 3.9+ | everything (3.11 recommended) | free |
| MongoDB Atlas cluster | board registry + dedup | free tier is plenty |
| ntfy app (iOS/Android) | push notifications | free |
| Claude Code CLI | LLM matching (optional) | needs a Claude subscription |

Mongo is technically optional — the code falls back to a local JSON file and
SQLite — but you'll want it if you run from more than one machine.

## 1. Clone and install

```bash
git clone https://github.com/Eswar-deep/job-alert-v2.git
cd job-alert-v2
python -m venv .venv
.venv/Scripts/activate      # Windows
source .venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
```

## 2. Configure

```bash
cp .env.example .env
```

Fill in `.env`:

- **`MONGO_URI`** — from Atlas: create a free M0 cluster, add a database user,
  then Connect → Drivers → copy the connection string. Under
  Security → Network Access add an IP allowlist entry (`0.0.0.0/0` is the
  simplest if your IP changes).
- **`NTFY_TOPIC`** — any string, but **make it long and random**. ntfy topics
  are unauthenticated: anyone who knows or guesses the name can read your job
  alerts. `jobs` is a bad topic name. `jobalert-a7f3k9x2mq` is a good one.
  Install the ntfy app and subscribe to that exact string.
- Leave `NTFY_TOPIC` empty to disable notifications entirely — the pipeline
  still runs and logs.

## 3. Populate the board registry

```bash
python -m discovery.bootstrap
```

This harvests ATS URLs from public job-listing datasets, extracts
`(platform, slug)` pairs, probes each board's live API to confirm it exists,
and writes the survivors to Mongo. Takes a few minutes and is safe to re-run —
it's idempotent.

Check what you got:

```bash
python -m tools.probe_check
```

## 4. Write your profile

Edit `matching/profile.md`. This is what the LLM judges every posting against,
and it matters more than any other config in the repo. Include:

- Target roles and seniority
- Hard rejects (visa/sponsorship needs, clearance, location, seniority ceiling)
- Your actual skills, split into "deep" vs "have touched"
- Location and remote preferences

Be specific about rejects. Vague profiles produce vague matching. Note that
most postings say nothing about visa sponsorship — the shipped profile treats
silence as "not a rejection", which you may want to change.

## 5. Run it

```bash
python -m pipeline.runner --once     # one cycle, then exit
python -m pipeline.runner --seed     # store all open jobs, notify nothing
python -m pipeline.runner            # loop forever at POLL_SECONDS
```

**Run `--seed` first.** It marks every currently-open job as already-seen, so
your first real cycle notifies you about genuinely new postings instead of
several thousand existing ones.

Tune with env vars: `POLL_SECONDS` (default 60), `WINDOW_MINUTES` (default 15).
`WINDOW_MINUTES` should comfortably exceed `POLL_SECONDS` so nothing slips
between cycles.

## 6. Enable LLM matching (optional)

Without this, every job passing the regex filter notifies you. With it, a cheap
model screens each posting against your profile first.

It shells out to the Claude Code CLI in headless mode (`claude -p`), which uses
your **Claude subscription** rather than an API key — no per-token billing.

```bash
npm install -g @anthropic-ai/claude-code    # if you don't have it
claude                                       # log in once, interactively
```

If `claude` isn't on your PATH, set `CLAUDE_BIN` in `.env` to the full binary
path. On Windows it's usually `C:\Users\<you>\.local\bin\claude.exe`.

Tuning knobs:

| Var | Default | Notes |
|---|---|---|
| `LLM_MODEL` | `claude-haiku-4-5-20251001` | Haiku is plenty for keep/skip |
| `LLM_BATCH_SIZE` | 40 | jobs per CLI call |
| `LLM_SCORE_THRESHOLD` | 0.5 | raise for fewer, higher-confidence alerts |

**Batching matters.** A CLI call costs ~5s of process startup regardless of
payload, so 40 jobs in one call costs about what 3 would. Per-job calls would
take minutes per cycle.

If the LLM step fails, it **fails open** — jobs pass through unscored rather
than being silently dropped. A scoring outage should never cost you a job.

## 7. Scheduling it

| Option | Polls as fast as | LLM matching? | Runs when laptop is off? |
|---|---|---|---|
| Local loop (`python -m pipeline.runner`) | 60s | yes | no |
| Windows Task Scheduler / cron | any | yes | no |
| Claude Code scheduled routine | 1 hour (platform floor) | yes, natively | yes |
| GitHub Actions | 5 min | no (no subscription on runners) | yes |

A practical combination is a cloud routine hourly as the always-on baseline,
plus the local loop at 60s while you're actively job hunting.

**Note on cloud routines:** the sandbox blocks outbound TCP on port 27017, so
MongoDB Atlas is unreachable from it (HTTPS on 443 works fine). Running there
requires swapping in an HTTPS-reachable datastore. GitHub Actions runners have
no such restriction, but also can't use your Claude subscription.

## Troubleshooting

| Symptom | Cause |
|---|---|
| `No active boards in registry` | `discovery.bootstrap` hasn't run, or Mongo is unreachable |
| Notifications never arrive | `NTFY_TOPIC` unset, or app subscribed to a different string (they're case-sensitive) |
| Thousands of alerts on first run | you skipped `--seed` |
| `claude CLI not found` | set `CLAUDE_BIN` to the full path |
| Everything gets rejected | your `profile.md` rejects are too aggressive — check with `tools.inspect_drops` |

Useful diagnostics:

```bash
python -m tools.probe_check                              # registry health per platform
python -m tools.probe_check --revalidate greenhouse      # re-probe boards live
python -m tools.inspect_drops 240                        # what the regex rejected, and why
python -m scrapers.ats.greenhouse 240                    # run one scraper standalone
```

---

## Invariants

These are load-bearing — breaking one breaks the thesis:

- `aiohttp` only in scrapers. Never `requests`.
- Scrapers read boards from the registry. Never hardcoded lists.
- One failing board must not kill a cycle; one failing platform must not kill
  the other platforms.
- All timestamps tz-aware UTC.
- Full type hints.

## Known gaps

- SmartRecruiters, Workable, and Recruitee are validated in the registry but
  have no scrapers.
- `discovery/bootstrap.py` probes SmartRecruiters by job count, not HTTP
  status: that API returns `200 {"totalFound": 0}` for companies that don't
  exist, so status alone silently validates dead slugs.
- The cloud-routine path needs an HTTPS-reachable datastore (see above).
