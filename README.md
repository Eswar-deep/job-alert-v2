# JobAlert

Real-time job detection by polling ATS platforms directly through their public,
unauthenticated JSON APIs — upstream of aggregators like Simplify, which lag
postings by hours.

A cheap LLM then judges each new posting against your profile, so you only get
notified about jobs actually worth applying to.

## Why this exists

Aggregators re-publish what the ATS already made public. Polling the ATS itself
removes that hop. Median detection lag is written to `metrics/latency.jsonl`
every cycle; without that number "real-time" is an unsupported claim.

**Measured median detection lag: 0.7–1.0 minutes**, consistent across every
cycle at a 15-minute window. A posting goes live on a company's ATS and lands
on the phone about a minute later.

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

Live board counts, and the share of harvested candidates that survived probing:

| Platform | Active boards | Validation rate | Descriptions | Timestamp | Polled |
|---|---:|---:|---|---|---|
| Greenhouse | 781 | 93% | via enrich | exact | ✅ |
| Ashby | 565 | 96% | inline | exact | ✅ |
| Lever | 287 | 92% | inline | exact (`createdAt` only) | ✅ |
| Workday | 175 | 10% | via enrich | day-granularity only | ✅ |
| SmartRecruiters | 233 | — | — | — | ❌ no scraper |
| Workable | 110 | — | — | — | ❌ no scraper |
| Recruitee | 2 | — | — | — | ❌ no scraper |

**1,808 boards polled per cycle; 345 validated boards (16%) sit unpolled** for
want of the three missing scrapers.

Lever and Ashby return full descriptions in the list response, so `enrich.py`
skips them. Greenhouse and Workday don't, so each job carries a `detail_ref`
URL that `enrich.py` fetches lazily — only for jobs that survive filtering and
dedup, which avoids roughly doubling request volume on descriptions that get
discarded anyway. In practice enrichment succeeds on ~99% of attempts
(203/203, 143/143, 94/95 across sampled cycles).

Workday's 10% validation rate is not a defect: its URLs encode both a tenant
and a site path, and most harvested combinations were never valid, so the bulk
failed their first probe. It also exposes only relative posting text ("Posted
3 Days Ago"), so its latency figures are best-effort and its in-window counts
inflate through the day — every role posted since midnight still reads as
"Posted Today". Workday routinely contributes 80–90% of raw in-window volume
for that reason.

## Measured performance

Eight full cycles against the live registry:

| New after dedup | Cycle time | Alerts | Median lag |
|---:|---:|---:|---:|
| 4 | 1m38s | 0 | 1.0 min |
| 13 | 1m53s | 0 | 0.7 min |
| 97 | 5m38s | 3 | 0.8 min |
| 107 | 5m51s | 1 | 0.8 min |
| 147 | 8m15s | 3 | 0.7 min |
| 203 | 12m19s | 9 | 1.0 min |
| 340 | 19m00s | 36 | 1.0 min |

**Cycle time tracks new jobs, not board count.** Scraping all 1,808 boards is a
fixed ~90 seconds regardless; enrichment and LLM scoring scale with whatever
survives dedup. A warm dedup store means ~2-minute cycles. Long gaps between
runs accumulate a backlog and stretch the next cycle out.

Detection lag stays at 0.7–1.0 min throughout, independent of cycle length —
it measures time-from-posting, not time-in-pipeline.

A representative funnel (one 15-minute cycle):

```
970 scraped in window
 → 185 pass the regex prefilter
 → 171 after collapsing duplicate roles
 → 147 genuinely new (dedup)
 → 143 enriched with descriptions
 →   3 pass LLM screening
```

The regex drops ~80% cheaply; the LLM then rejects ~98% of what remains. Only
the last stage costs anything, and it only ever sees a couple hundred jobs.

Other measurements:

- **Workday pagination prune**: 41.4s → 14.6s across 40 boards (~2.8×), by
  stopping at the first page that reaches past the time window.
- **LLM throughput**: ~47s per batch of 40 postings via the Claude CLI.
- **Registry self-healing**: 7 boards auto-retired across these cycles, all
  confirmed genuinely 404. Of 1,808 active boards only 28 carry any failure
  streak, none above 1 — transient blips reset on the next success.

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

**The 60-second default is optimistic.** A warm cycle takes ~2 minutes and a
backlog cycle far longer, so at `POLL_SECONDS=60` runs overlap and re-poll
boards the previous cycle hasn't finished with. `POLL_SECONDS=120` matches
measured steady-state; raise it if your cycles run long.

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
take minutes per cycle. Measured throughput is ~47s per 40-job batch.

Expect the model to reject most of what reaches it — around 98% in practice,
yielding 0–9 alerts per cycle. Zero alerts is a normal outcome, not a fault.
If marginal matches aren't worth a notification, raise the threshold to ~0.65.

If the LLM step fails, it **fails open** — jobs pass through unscored rather
than being silently dropped. A scoring outage should never cost you a job.

## 7. Scheduling it

| Option | Realistic interval | LLM matching? | Runs when laptop is off? |
|---|---|---|---|
| Local loop (`python -m pipeline.runner`) | ~2 min warm | yes | no |
| Windows Task Scheduler / cron | any | yes | no |
| Claude Code scheduled routine | 1 hour (platform floor) | yes, natively | yes |
| GitHub Actions | 5 min | no (no subscription on runners) | yes |

A practical combination is a cloud routine hourly as the always-on baseline,
plus the local loop while you're actively job hunting.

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
| Zero alerts on a cycle | usually normal — the LLM rejects ~98% of what reaches it |
| A cycle takes 10+ minutes | a backlog built up since the last run; cycle time scales with new jobs |
| Boards being retired | 5 consecutive failures retires a board. Verify with `tools.probe_check`; a genuine 404 means the company removed its board |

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

- SmartRecruiters (233), Workable (110), and Recruitee (2) are validated in the
  registry but have no scrapers — 345 boards, 16% of the registry, unpolled.
- Workday resolution is capped at one day, so it cannot support a true
  sub-day window and inflates in-window counts as the day progresses.
- Board retirement is one-way. Five consecutive failures deactivates a board
  and nothing revives it, so a sustained outage could evict healthy boards.
  Retirement also does not distinguish a 404 (genuinely gone) from a timeout
  (try again later). Not currently a problem — every retirement observed so
  far was a confirmed 404 — but the failure mode exists.
- `discovery/bootstrap.py` probes SmartRecruiters by job count, not HTTP
  status: that API returns `200 {"totalFound": 0}` for companies that don't
  exist, so status alone silently validates dead slugs.
- The cloud-routine path needs an HTTPS-reachable datastore (see above).
