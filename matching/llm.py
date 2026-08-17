# matching/llm.py
"""
LLM relevance judgement, implementing the Matcher protocol in pipeline/types.py.

Runs AFTER the regex prefilter, dedup, and enrichment, so it only ever sees
jobs that are already plausible and already carry a description. The regex
stage runs with strict=False and deliberately does not judge seniority — that
call happens here, where the full description is available.

Invocation goes through the Claude Code CLI in headless mode (`claude -p`),
which bills against the user's subscription rather than an API key. No
`anthropic` SDK dependency and no API key required.

Two implementation details that matter:

  * Jobs are sent in BATCHES. The dominant cost of a CLI call is process
    startup (~5s), not tokens, so one call for 40 jobs costs about the same as
    one call for 3. Per-job calls would take minutes per cycle.

  * The subprocess runs in a thread executor, not via
    asyncio.create_subprocess_exec. On Windows the runner installs
    WindowsSelectorEventLoopPolicy (aiohttp needs it) and the selector event
    loop does not support subprocesses at all.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from pipeline.types import Job, ScoredJob

# Windows installs the CLI here but does not add it to PATH.
_DEFAULT_WIN_CLI = Path.home() / ".local" / "bin" / "claude.exe"

BATCH_SIZE = int(os.getenv("LLM_BATCH_SIZE", "40"))
MODEL = os.getenv("LLM_MODEL", "claude-haiku-4-5-20251001")
CALL_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "240"))
DESCRIPTION_CHARS = 1200          # keep prompts bounded; the top of a JD carries the signal
SCORE_THRESHOLD = float(os.getenv("LLM_SCORE_THRESHOLD", "0.5"))

PROFILE_PATH = Path(__file__).with_name("profile.md")

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.MULTILINE)


def resolve_cli() -> Optional[str]:
    """Full path to the claude CLI, or None if it can't be found."""
    override = os.getenv("CLAUDE_BIN")
    if override and Path(override).exists():
        return override
    found = shutil.which("claude")
    if found:
        return found
    if _DEFAULT_WIN_CLI.exists():
        return str(_DEFAULT_WIN_CLI)
    return None


def load_profile() -> str:
    if not PROFILE_PATH.exists():
        raise FileNotFoundError(f"matching profile not found at {PROFILE_PATH}")
    return PROFILE_PATH.read_text(encoding="utf-8")


def _build_prompt(profile: str, batch: List[Job]) -> str:
    lines: List[str] = []
    for i, job in enumerate(batch):
        desc = (job.get("description") or "").strip().replace("\n", " ")
        if len(desc) > DESCRIPTION_CHARS:
            desc = desc[:DESCRIPTION_CHARS] + "..."
        lines.append(
            f"[{i}] title: {job['title']}\n"
            f"    company: {job['company']}\n"
            f"    location: {job['location'] or 'unspecified'}\n"
            f"    description: {desc or '(none available)'}"
        )
    jobs_block = "\n\n".join(lines)

    return (
        "You are screening job postings for a candidate. Apply the profile below "
        "strictly.\n\n"
        "=== CANDIDATE PROFILE ===\n"
        f"{profile}\n\n"
        "=== JOB POSTINGS ===\n"
        f"{jobs_block}\n\n"
        "=== YOUR TASK ===\n"
        f"Judge each of the {len(batch)} postings above. Respond with ONLY a JSON "
        "array — no prose, no markdown fences, no explanation before or after.\n\n"
        "One object per posting, in this exact shape:\n"
        '[{"i": 0, "keep": true, "score": 0.85, "reason": "brief justification"}]\n\n'
        "Rules:\n"
        '- "i" must be the posting index shown in brackets.\n'
        '- "keep" is true only if the candidate should actually apply.\n'
        '- "score" is 0.0-1.0 confidence in the fit.\n'
        '- "reason" is one short clause (under 15 words), naming the deciding '
        "factor — the matching skill, or the specific rule that rejected it.\n"
        "- Apply every hard filter in the profile. Reject senior/staff/lead roles, "
        "roles needing more than 3 years, non-engineering roles, and postings that "
        "explicitly exclude visa sponsorship. Silence about sponsorship is NOT a "
        "rejection.\n"
        f"- Return exactly {len(batch)} objects, one per posting."
    )


def _strip_fences(text: str) -> str:
    return _FENCE_RE.sub("", text).strip()


def _parse_response(raw: str, batch_len: int) -> Dict[int, Dict[str, Any]]:
    """Tolerant parse: the CLI often wraps JSON in ``` fences or adds a preamble."""
    cleaned = _strip_fences(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("["), cleaned.rfind("]")
        if start == -1 or end == -1 or end <= start:
            raise
        data = json.loads(cleaned[start:end + 1])

    if not isinstance(data, list):
        raise ValueError("expected a JSON array")

    out: Dict[int, Dict[str, Any]] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        idx = item.get("i")
        if isinstance(idx, int) and 0 <= idx < batch_len:
            out[idx] = item
    return out


def _run_cli(cli: str, prompt: str) -> str:
    """Blocking CLI call. Must run in an executor — see module docstring."""
    proc = subprocess.run(
        [cli, "-p", "--model", MODEL],
        input=prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=CALL_TIMEOUT,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI exited {proc.returncode}: {(proc.stderr or '')[:300]}")
    return proc.stdout or ""


class LLMMatcher:
    """Implements the Matcher protocol from pipeline/types.py."""

    def __init__(self, batch_size: int = BATCH_SIZE) -> None:
        self.batch_size = batch_size
        self.cli = resolve_cli()

    async def score(self, jobs: List[Job], profile: str) -> List[ScoredJob]:
        if not jobs:
            return []
        if not self.cli:
            print("[llm] claude CLI not found (set CLAUDE_BIN) — keeping all jobs unscored.")
            return [self._unscored(j, "LLM unavailable") for j in jobs]

        loop = asyncio.get_event_loop()
        scored: List[ScoredJob] = []

        for start in range(0, len(jobs), self.batch_size):
            batch = jobs[start:start + self.batch_size]
            prompt = _build_prompt(profile, batch)
            try:
                raw = await loop.run_in_executor(None, _run_cli, self.cli, prompt)
                verdicts = _parse_response(raw, len(batch))
            except Exception as e:
                # Fail OPEN: a scoring outage must not silently swallow real job
                # alerts. Better an unscored notification than a missed posting.
                print(f"[llm] batch {start // self.batch_size} failed "
                      f"({type(e).__name__}: {e}) — keeping {len(batch)} unscored.")
                scored.extend(self._unscored(j, "LLM error") for j in batch)
                continue

            missing = 0
            for i, job in enumerate(batch):
                v = verdicts.get(i)
                if v is None:
                    missing += 1
                    scored.append(self._unscored(job, "no verdict returned"))
                    continue
                if not v.get("keep"):
                    continue  # rejected — drop it
                try:
                    conf = float(v.get("score", 0.5))
                except (TypeError, ValueError):
                    conf = 0.5
                scored.append(ScoredJob(
                    job=job,
                    score=conf,
                    matched_skills=[],
                    gaps=[],
                    reason=str(v.get("reason", ""))[:120],
                ))
            if missing:
                print(f"[llm] batch {start // self.batch_size}: {missing} postings got no verdict")

        kept = [s for s in scored if s["score"] >= SCORE_THRESHOLD]
        print(f"[llm] {len(jobs)} in -> {len(scored)} kept by model -> "
              f"{len(kept)} above threshold {SCORE_THRESHOLD}")
        return kept

    @staticmethod
    def _unscored(job: Job, reason: str) -> ScoredJob:
        return ScoredJob(job=job, score=0.5, matched_skills=[], gaps=[], reason=reason)


async def score_jobs(jobs: List[Job]) -> List[ScoredJob]:
    """Convenience wrapper used by pipeline/runner.py."""
    return await LLMMatcher().score(jobs, load_profile())
