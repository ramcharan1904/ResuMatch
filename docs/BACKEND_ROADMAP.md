# Backend roadmap: what's needed to match the new frontend

The React redesign (`docs/design/`) is being built now. Anything the backend can't supply yet is
**hidden** in the UI, never faked. This document lists the backend work, in priority order, and
what each item unlocks in the frontend.

Priority order: **1. Logging → 2. Find out why scores drop → 3. LLM guardrails →
4. Scoring and weight tuning → 5. New data for the frontend.** Logging comes first because
items 2–4 need it: you can't fix a score drop you can't see.

---

## 1. Logging — done (2026-12-25)

**Was:** there was no logging at all. Worse, every error handler in `app/api.py` does
`except Exception: raise HTTPException(...) from None`, which **throws the real error away**.
The user sees "We couldn't score your resume" and nobody can find out why.

To do:
- [x] **One logging setup**: a new `app/logging_config.py` using Python's built-in `logging`.
      Call it once at the top of `api.py`. Level comes from a `LOG_LEVEL` env var (default `INFO`).
- [x] **A request ID for every request**: FastAPI middleware creates a short ID (e.g. `a1b2c3`),
      adds it to every log line for that request, and returns it in an `X-Request-ID` header
      and in error responses. The UI shows it in error messages ("Error ref: a1b2c3"), so
      you can search the logs for exactly that request.
- [x] **Log the real error**: in every `except` block, call `logger.exception(...)` *before*
      raising the friendly `HTTPException`, so the full stack trace lands in the logs.
- [x] **Log each stage with its duration**: parse, scrape, JD embedding, keyword extraction,
      scoring, placement, tailoring, export. Example:
      `req=a1b2c3 stage=tailor ms=4210 keywords=2 tokens_in=1840 tokens_out=620`
- [x] **Log OpenAI token usage** (from the response metadata) so you can see cost per run.
- [x] **Never log PII**: no resume text, no job description text, no names or emails. Log
      lengths, counts, scores and keyword names (those come from the job post, not the person).
      Add a test that fails if resume text shows up in captured logs.
- [x] **Know where logs go**:
      local → the terminal running `uvicorn` (optionally also a rotating file in `logs/`,
      which is gitignored); Hugging Face → the Space's **Logs** tab.
- [ ] Optional later: an error tracker like Sentry (free tier) for alerts.

Still to do on the frontend side: show `request_id` as "Error ref: …" in error messages
(comes with the React rebuild). Streamlit `main.py` is not instrumented.

**Where to look when something breaks:**
error ref from the UI → search the logs for `req=<ref>` → the failing `stage=` shows which
module to open (`stage=tailor` → `resume_editor.py`, `stage=score` → `resume_scorer.py`, …).

---

## 2. Why the score sometimes drops after adding keywords

The keyword list is cached, so it isn't changing between runs. I read the scoring code, and
these are the likely causes, most likely first:

1. **Semantic score noise, amplified.** The semantic score is 50% of the total, and
   `_rescale_semantic_similarity` stretches the raw cosine range 0.15–0.55 onto 0–100. That
   stretch is **×2.5**, so a tiny wording change that moves the raw cosine by 0.01 moves the
   semantic score by 2.5 points and the total by ~1.25. Adding keywords to a skills list can
   lower the raw cosine slightly, even though the keyword score goes up.
2. **The LLM removes keywords that were already matched.** The prompt says "add these
   keywords" but never says "keep the ones you already have". If it rewords "SQL" into
   "databases", a matched keyword is lost.
3. **Experience section detection is inconsistent.** `extract_experience_section` falls back to
   the **whole resume** when it can't find the header. If the header is found in one version
   but not the other, the experience score jumps or drops for reasons that have nothing to do
   with your content.
4. **Plain substring matching** (`match_keywords`). A short keyword like "R" or "Go" matches
   inside other words, giving false matches that can disappear after a rewrite. Phrase-style
   keywords like "3+ years building data pipelines" can **never** match.

How to find out which one it is (needs item 1):
- [x] (Partly done: `score_change` line logs each signal before/after, `lost=` keywords and
      `experience_header_found_after`; raw cosine is not logged yet.) Log a **score diagnostic** after every tailor: raw cosine before and after; each signal
      before and after; **keywords lost** (matched before, missing after); and whether the
      experience header was found in each version, with the section length.
- [ ] Run 5–10 real tailors and read those lines. The cause will usually be obvious.

---

## 3. LLM guardrails

Done so far: the prompt bans invented numbers, unselected keywords and new bullets;
temperature is 0.2.

To do:
- [ ] **"Keep what you have" rule**: pass the currently matched keywords to the prompt as
      "must stay in the resume" (fixes cause 2 above).
- [ ] **Check the output in code, not just in the prompt.** A new `app/tailor_guard.py` runs
      plain, deterministic checks on the LLM output:
      - a number that isn't in the original → violation
      - a JD keyword added that the user didn't select → violation
      - a previously matched keyword now missing → violation
      - section headers renamed or removed → violation
      - length changed by more than ~25% → warning
- [ ] **On a violation: retry once** with the problem stated ("You added '30%'; remove it").
      If it still fails, return the result **with warnings** and don't silently pass it off.
- [ ] Return those `warnings` in the `/api/tailor` response. The Review screen shows them.
- [ ] Unit tests for each check (they're pure functions, so they're easy to test).

---

## 4. Scoring and weight tuning

- [ ] **Build a small evaluation set first**: 5–10 resume and job pairs in `tests/fixtures/eval/`,
      each with an expected rough ranking ("strong", "partial", "unrelated").
- [ ] **A script to compare settings**: `scripts/eval_scoring.py` prints every pair's scores for
      different weights (50/30/20 vs. e.g. 40/35/25) and calibration anchors. Then you tune
      against evidence instead of guessing.
- [ ] Move the weights, the 0.15/0.55 anchors and the 2:1 priority ratio into one settings
      block (constants or env vars), so a change is one edit.
- [ ] **Recalibrate the anchors from logged raw cosine values** (item 1 records them).
- [ ] **Better matching**: word-boundary matching instead of substring, so "R" doesn't match
      "Researcher"; normalize spellings like "Node.js" / "NodeJS"; optional synonym list.
- [ ] **Better extraction**: tell the keyword extractor to return short terms (max ~4 words),
      not sentences like "3+ years building data pipelines".
- [ ] Make experience section detection log when it falls back to the whole resume, and
      consider treating "no experience section found" as its own case.

---

## 5. New backend data the frontend design needs

Each item says what the UI hides until it exists. **None of these add new OpenAI calls**
unless noted.

- [ ] **Job title and company** (top-bar pill): add `job_title` and `company` fields to the
      keyword extractor's structured output. Same single LLM call.
- [ ] **Job post text in the /analyze response** (Tailor screen highlights): needed when the
      job came from a link, because the scraped text never reaches the browser. One line.
- [ ] **"Fits in: bullet N" hints** (Tailor checklist): compute placements for *all* missing
      keywords during /analyze instead of /tailor, and reuse them in /tailor. The embedding
      call moves, so the 4-embedding budget stays the same.
- [ ] **Per-change list for Undo/Restore** (Review screen): return the changes as a list,
      e.g. `[{id, original_line, tailored_line}]`, by diffing line by line (no LLM), and let
      `/api/export` accept a list of change IDs to revert. Optionally re-score after undo.
- [ ] **Diff as data, not HTML** (Review preview): return diff segments as JSON
      (`[{text, type: "same" | "added", keyword: bool}]`) instead of `diff_html` with inline
      green styles, so React can style it with the design colours, with no
      `dangerouslySetInnerHTML`.
- [ ] **ATS check** (Report tile): a new heuristic module, with no LLM. It checks for icons or
      unusual symbols in the contact line, tables or multi-column layouts (pdfplumber), text
      that won't extract (scanned PDFs), and missing standard section headers. It returns a
      label ("Readable" / "Mostly readable" / "Hard to read") plus findings.
- [ ] **Structured tailored resume** (Review preview): return `structure_resume()` output
      (name, contact, sections) so the preview can match the design's layout.
- [ ] **Estimated score in the Tailor bar**: hidden for now. The semantic part can't be
      predicted without tailoring, so any estimate would be misleading. Revisit if needed.
- [ ] **Accounts and Sign in**: hidden. Out of scope for now.

---

## Housekeeping found along the way

- [ ] Rate limiting on `/api/analyze` and `/api/tailor` (each run costs OpenAI money).
- [ ] Block private and internal IP addresses in the job URL scraper (SSRF protection).
- [ ] Tests for `app/api.py` (FastAPI `TestClient`).
- [ ] Dockerfile: build React and serve it from FastAPI; fix the `curl` health check.
- [ ] Remove the leftover `scratch_check.docx` from the repo.
