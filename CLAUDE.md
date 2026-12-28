# ResuMatch — Engineering Reference

ResuMatch is an AI-powered resume tailoring assistant. A candidate uploads a resume (PDF or DOCX),
supplies a job posting (via URL or pasted text), and the system evaluates fit against the job
description, rewrites the resume to improve ATS (Applicant Tracking System) compatibility, and
reports a quantitative before/after comparison — so a candidate can see exactly what changed, and
why it matters to a hiring pipeline that filters on keyword and semantic match before a human ever
reads the resume.

**Core capabilities**
1. Score the original resume against the job description
2. Tailor the resume using an LLM (GPT-4o-mini) to maximize ATS alignment
3. Re-score the tailored resume
4. Present a before/after comparison with matched and missing keywords
5. Export the tailored resume as a downloadable DOCX

---

## Tech Stack

| Layer | Technology |
|---|---|
| UI | Streamlit |
| LLM | OpenAI GPT-4o-mini via LangChain (LCEL) |
| Embeddings | OpenAI text-embedding-3-small |
| Resume parsing | pdfplumber (PDF), python-docx (DOCX) |
| Job scraping | requests + BeautifulSoup |
| Language | Python 3.12 |
| Deployment | Hugging Face Spaces |

---

## Architecture

```
app/
  main.py                  # Streamlit UI and orchestration; two-stage Analyze/Tailor flow
  resume_parser.py         # PDF/DOCX text extraction, section/header detection, bullet splitting
  job_scraper.py           # Job description retrieval from URL (User-Agent, graceful failure)
  skill_matcher.py         # LLM-based JD keyword extraction + case-insensitive matching
  resume_scorer.py         # Combined semantic + keyword + experience scoring; embeddings
  keyword_placement.py     # RAG-lite: maps selected keywords to the best-matching resume bullet
  resume_editor.py         # LLM-driven resume tailoring (LCEL)
  resume_diff.py           # Word-level diff + inline keyword highlighting for the preview
  resume_structurer.py     # Heuristic freeform-text -> structured resume fields
  resume_exporter.py       # Fixed-template DOCX export from structured fields
  resume_template.py       # ResumeTemplate dataclass — styling knobs, decoupled from rendering
  validators.py            # Upload size/type checks, token-limit truncation
  retry.py                 # Exponential-backoff decorator for OpenAI 429s (logs each retry)
  api.py                   # FastAPI backend for the React frontend (/api/analyze, /tailor, /export)
  logging_config.py        # Log format, request IDs, log_stage() timer, LLM token-usage logging
.env                       # Local API keys (never committed; outside app/ so Docker never copies it)
.env.example               # Onboarding template for environment variables
requirements.txt           # Pinned runtime dependencies
requirements-dev.txt       # + pytest, pytest-mock, ruff, black (pinned)
tests/                     # pytest suite — 82 tests, fully mocked, no real API calls
.github/workflows/ci.yml   # Lint + test on push/PR
Dockerfile, .dockerignore  # Container definition
CLAUDE.md                  # This document
CLAUDE.local.md            # Machine-local notes (gitignored, not for the team)
README.md                  # User-facing setup and usage guide
LICENSE                    # MIT
docs/                       # README screenshots
.gitignore
```

### Request Flow

```
User uploads resume + provides job description (URL or pasted text)
        │
        ▼
Parse resume text (pdfplumber / python-docx)
        │
        ▼
Isolate experience section (extract_experience_section)
        │
        ▼
Resolve job description (scrape URL, or fall back to pasted text)
        │
        ▼
Compute job description embedding + extract keywords  ── cached, reused below
        │
        ▼
Score original resume  →  before_score
        │
        ▼
[Stage 1 ends] Render before_score + missing-keyword multiselect (opt-in, none pre-selected)
        │
        ▼
User selects keywords to target  →  clicks "Tailor Resume"
        │
        ▼
Find keyword placements (embed resume bullets + selected keywords, cosine-match)  ── ephemeral
        │
        ▼
Tailor resume with LLM using selected keywords + placement guidance  →  tailored_resume_text
        │
        ▼
Score tailored resume against the full JD keyword set  →  after_score
        │
        ▼
Render before/after score delta, horizontal matched/missing keyword lists, newly-added
keywords, experience alignment, and a word-level diff of the tailored resume (green
additions + bold keyword highlights, exactly matching what will download)
        │
        ▼
Structure the tailored text heuristically and export as a fixed-template DOCX
```

---

## Scoring System

The match score is a weighted blend of three independent signals, designed so that a resume can't
game the score with keyword stuffing alone — semantic relevance carries the most weight, with
keyword coverage and experience relevance as supporting signals.

| Signal | Method | Weight |
|---|---|---|
| Semantic Score | Rescaled cosine similarity — full resume embedding vs. job description embedding | 50% |
| Keyword Score | Priority-weighted coverage of LLM-extracted job description keywords present anywhere in the resume | 30% |
| Experience Score | Priority-weighted coverage of the same JD keywords present specifically within the isolated experience section | 20% |

```
combined_score = (0.5 × semantic) + (0.3 × keyword) + (0.2 × experience)
```

All scores are surfaced as 0–100% for readability.

**Semantic score calibration.** Raw cosine similarity between two real (non-identical)
professional texts rarely spans the full 0–1 range. Empirically, embedding a genuinely
unrelated resume/JD pair (e.g. a nursing resume against a data-engineer posting) yields ~0.15,
while an ideal resume with every JD keyword present tops out around ~0.55 — a flat ×100 scale
compresses all realistic outcomes into a narrow ~15–55% band, making real improvements look
like tiny bumps. `resume_scorer._rescale_semantic_similarity` min-max rescales raw cosine
similarity from that empirical 0.15–0.55 range onto the full 0–100 score before weighting. These
anchor values are a heuristic from a handful of manually-checked examples, not a statistically
derived calibration — worth revisiting if real usage shows scores clustering oddly.

**Output contract** (`resume_scorer.score_resume`):
```python
{
  "combined_score": 74,
  "semantic_score": 68,
  "keyword_score": 84,
  "experience_score": 71,
  "matched_keywords": [
    {"keyword": "Python", "priority": "required"},
    {"keyword": "SQL", "priority": "required"},
    {"keyword": "Airflow", "priority": "preferred"},
  ],
  "missing_keywords": [
    {"keyword": "Kubernetes", "priority": "preferred"},
    {"keyword": "dbt", "priority": "preferred"},
    {"keyword": "Spark", "priority": "required"},
  ],
}
```

**Keyword extraction** is LLM-driven (`ChatOpenAI.with_structured_output`, single GPT-4o-mini call
against the job description) rather than a static skills list, so it generalizes across roles
instead of being tuned to one domain. Structured output — not free-text parsing — also lets each
extracted keyword carry a `priority`: `"required"` if the JD uses mandatory language ("must have",
"required", "5+ years of X"), `"preferred"` for bonus/nice-to-have language or when the posting
doesn't clearly signal either way (`skill_matcher.ExtractedKeyword`/`KeywordExtraction`). Matching
against the resume uses case-insensitive substring search (`skill_matcher.match_keywords`), which
preserves each keyword's priority through the matched/missing split.

**Keyword priority weighting.** A resume missing a hard requirement ("required") costs more than
one missing a bonus skill ("preferred") — `resume_scorer._PRIORITY_WEIGHTS` assigns `required =
1.0` and `preferred = 0.5`, a 2:1 ratio. Both `keyword_score` and `experience_score` are computed
by `resume_scorer._weighted_keyword_coverage`: sum the weights of matched keywords, divide by the
sum of weights of all JD keywords, ×100 — so two missing `preferred` keywords cost the resume the
same as one missing `required` keyword. Like the semantic calibration anchors above, the 2:1 ratio
is a heuristic, not a statistically derived weighting — worth revisiting if real usage shows it
under- or over-penalizing missing requirements.

**Experience scoring** measures relevance of the candidate's experience section to the role by
reusing the same JD-keyword list already extracted for the keyword score, scoped to just the text
`resume_parser.extract_experience_section` isolates — deliberately *not* a fourth/fifth embedding
call. This keeps the score meaningfully distinct from the whole-resume keyword score (it answers
"do these terms show up in the experience itself, not just a skills list at the bottom") without
adding API cost.

**API cost per run:** exactly 4 embedding calls + 2 completion calls. JD embedding and JD keyword
extraction are each computed once and cached (`st.session_state.jd_embedding` /
`st.session_state.jd_keywords`), then reused across both the before- and after-scoring passes.
Of the 4 embedding calls: 1 is the JD embedding, 2 are the resume embedding on each scoring pass,
and 1 is a single merged batched call (all resume bullets and all selected keywords together,
split back apart by index after the call returns) used to compute keyword placement guidance
ahead of tailoring — see Keyword Placement below. Merging bullets and keywords into one call
instead of two doesn't change cost meaningfully (`text-embedding-3-small` is ~$0.00002/1K
tokens either way) — the point is shaving a network round-trip off perceived latency in the
synchronous UI. The 2 completion calls are JD keyword extraction (once) and resume tailoring
(once), unchanged.

---

## Keyword Placement

Tailoring is a **two-stage flow**, not a single button:

1. **Analyze** — parses the resume, resolves the JD, computes/caches the JD embedding and
   keywords, and scores the original resume (`before_score`). Renders `before_score` plus an
   opt-in `st.multiselect` of `before_score["missing_keywords"]` (nothing pre-selected) so the
   user chooses which gaps to actually target.
2. **Tailor Resume** — runs only once at least one keyword is selected. Calls
   `keyword_placement.find_keyword_placements(resume_text, selected_keywords)` to get placement
   guidance, then `resume_editor.edit_resume(resume_text, job_desc, selected_keywords,
   placements)`, then re-scores the tailored resume against the **full** `jd_keywords` set (not
   just the selected subset) so `after_score` stays an honest measure of overall JD fit.

**Placement guidance is RAG-lite, not RAG.** A one-page resume already fits entirely in the LLM's
context, so there's no "too large to retrieve" problem to solve. What placement guidance adds is
narrower: `keyword_placement.find_keyword_placements` embeds every existing resume bullet
(`resume_parser.split_into_bullets`) and every selected keyword together in a single
`resume_scorer.get_embeddings_batch` call, then splits the result back apart by index, and for
each keyword finds the bullet with the highest cosine similarity. A keyword whose best match clears
`SIMILARITY_THRESHOLD` (0.3) is annotated with that bullet in the tailoring prompt
(`"Kubernetes → suggested bullet: '...'"`); a keyword below the threshold is passed through with no
placement guidance, and the LLM adds it to the existing skills section instead.

**Tailoring is truthful by construction.** The `resume_editor` prompt treats a user-selected
keyword as a skill the candidate has confirmed, and enforces hard rules: never add a number or
metric absent from the original resume, never add bullets/jobs/achievements, never add any
keyword beyond the selected set (even if the JD asks for it), and never change names, employers,
titles or dates. A keyword is woven into its suggested bullet only when that bullet's work
genuinely fits; otherwise it goes in the skills section. Temperature is 0.2 to favor
instruction-following over creativity. Everything here is ephemeral and in-memory: no
vector store, no persistence, nothing written to disk. This is deliberately not a persistent
RAG/vector-store setup — it exists purely to give the single tailoring LLM call better-informed
instructions, not to retrieve from a corpus.

---

## Resume Export

The downloadable `.docx` always renders into a **fixed template** — a centered name and contact
line, then `SUMMARY` / `EXPERIENCE` / `PROJECTS` / `EDUCATION` / `SKILLS` sections (only those
with content, in that order), regardless of how the originally uploaded resume was formatted. Each
experience/project/education entry renders as a bold heading with the date range right-aligned
on the same line (`resume_exporter._add_heading_dates_paragraph`, via a right tab stop), an
italic subheading line when one is detected, and bulleted achievements. `SUMMARY` renders
differently from the other four — as a single flowing paragraph, not bullets — matching how a
resume summary/objective actually reads. Any section from the original resume that doesn't map to
those five (e.g. Certifications) is appended at the end in a simple bulleted format, so nothing
from the original resume is silently dropped.

**Styling is decoupled from rendering logic.** Every visual decision — font, name/header sizes,
bold/small-caps choices, section order, page margins, the date tab-stop position — lives in
`resume_template.ResumeTemplate`, a frozen dataclass, not hardcoded inside `resume_exporter.py`'s
rendering functions. `export_docx(tailored_text, template=DEFAULT_TEMPLATE)` takes the template as
an optional argument; changing the look is a new `ResumeTemplate(...)` value passed in, not a
rendering-code change. The current `DEFAULT_TEMPLATE` recreates the look of a classic single-column
LaTeX resume template ("Jake's Resume" style) as closely as `python-docx` reasonably allows:
Georgia font, small-caps centered name, small-caps non-bold section headers, 0.5" margins.

**Known simplifications versus the LaTeX reference design** (would require real content-model
changes, not just styling, so intentionally not attempted):
- No thin rule under section headers — `python-docx` has no native paragraph-border API; adding
  one needs low-level OOXML manipulation, skipped to avoid a nonstandard code pattern for a subtle
  visual detail.
- No hyperlinked, individually-parsed contact fields (phone/email/linkedin/github as separate
  clickable pieces) — `contact` stays one plain text line.
- No two-column tabular org/location line under an experience entry — `subheading` stays one
  string, styled italic as a whole.
- No inline bold-project-name + italic-tech-stack formatting within a single heading line — the
  whole heading run is bold or not, no partial styling.

`resume_structurer.structure_resume` extracts this structure **heuristically** — no extra LLM
call, no persistence:
- Name = the first non-blank line; contact = the next non-blank line if it contains `@` or a
  digit, else empty.
- A regex (`_DATE_RANGE_RE`) finds date ranges (`"2021-2024"`, `"Aug. 2019 – Present"`, etc.);
  the line containing one starts a new entry, split into heading (everything else on that line)
  and dates. Entries without a date range are recognized too — e.g. a Projects entry formatted as
  `"Name | Tech Stack"` with no dates at all: the first line of the section, or the first
  non-bullet-looking line after a blank-line gap, becomes that entry's (dateless) heading. This is
  what makes project titles render bold even when the project has no date range — previously,
  `_parse_entries` only recognized a date match as an entry boundary, so a dateless project's title
  fell through and rendered as a plain bullet like everything else. A second, stronger signal
  covers the common case where marked bullets ("-", "*", "•", "·") are used but no blank line
  separates entries: once an entry has collected at least one marked bullet, the next
  *unmarked* line is treated as the next entry's heading, since the marker switching off is
  itself a reliable boundary even with no blank-line gap.
- The line immediately after any heading (dated or dateless) becomes the entry's *subheading* only if it's short
  (≤40 chars) and doesn't end in sentence punctuation (e.g. "Remote") — otherwise it's treated as
  bullet content. This distinction matters because LLM-tailored output writes achievements as
  flowing multi-sentence paragraphs on one line rather than one bullet per line; such lines are
  split back into individual bullets at sentence boundaries (`_split_into_sentences`) so the
  final document reads as a normal bulleted resume, not one long italic paragraph.
- `SUMMARY` and `SKILLS` are both returned as flat lists of lines (no date-entry parsing) —
  `SKILLS` renders as bold-label/plain-value lines, `SUMMARY` renders as one joined paragraph.

Being heuristic, this **will misfire** on resumes formatted very differently than expected (dates
embedded mid-bullet, no date range at all, non-English date formats). If `structure_resume` finds
no recognizable sections at all, `export_docx` falls back to one plain paragraph per line rather
than producing a broken or empty document.

---

## LangChain Conventions

Use LCEL (LangChain Expression Language) for all chains:

```python
# Correct
chain = prompt | llm | output_parser
result = chain.invoke({"key": "value"})

# Avoid — deprecated API
chain = LLMChain(llm=llm, prompt=prompt)
chain.run(...)
```

`resume_editor.py` follows this with `prompt | llm | StrOutputParser()`. `skill_matcher.py` follows
the same pipe convention but swaps the final stage for structured output —
`prompt | llm.with_structured_output(KeywordExtraction)` — since the extraction result needs a
typed `priority` field per keyword, not free text; parsing is baked into the structured-output
stage, so there's no separate output-parser step. No deprecated `LLMChain` remains anywhere in the
codebase.

---

## Engineering Standards

**File handling** (resumes are PII and are treated accordingly) — **implemented**
- Uploaded files are written via `tempfile.NamedTemporaryFile(delete=False, suffix=...)` and
  explicitly removed with `os.unlink()` in a `finally` block — never left on disk beyond the request
- Resume content is processed in memory only and is never logged

```python
tmp_path = None
try:
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(uploaded_file.read())
        tmp_path = tmp.name
    result = parse_pdf(tmp_path)
finally:
    if tmp_path and os.path.exists(tmp_path):
        os.unlink(tmp_path)
```

**Streamlit state** — **implemented**, results persist across reruns via `st.session_state`:

```python
st.session_state["before_score"]              # dict from score_resume()
st.session_state["after_score"]                # dict from score_resume()
st.session_state["tailored_resume"]            # str
st.session_state["tailored_experience_text"]   # str
st.session_state["jd_embedding"]               # list[float], cached
st.session_state["jd_keywords"]                # list[str], cached
st.session_state["jd_analyzed"]                # bool, gates Stage 2 UI
st.session_state["resume_text"]                # str, persisted for Stage 2
st.session_state["experience_text"]            # str, persisted for Stage 2
st.session_state["job_desc"]                   # str, persisted for Stage 2
st.session_state["selected_keywords"]          # list[str], multiselect widget state
```

**Error handling** — **implemented**
- Every external API call (`get_embedding`, `get_embeddings_batch`, `extract_keywords`,
  `edit_resume`) is wrapped with `retry.with_backoff()`, retrying on OpenAI 429s with exponential
  backoff + jitter before giving up
- `main.py` wraps the scoring/tailoring flow in try/except and shows a friendly `st.error(...)` —
  no raw exception or stack trace ever reaches the UI
- Job description scraping failures (`job_scraper.extract_job_description` returning `None`)
  degrade gracefully to the pasted-text fallback

**Logging** — **implemented** (FastAPI backend; `app/logging_config.py`)
- Format: `2026-12-25 17:37:01 INFO  req=35ebdeba api: stage=tailor ms=2806 chars_in=407 chars_out=465`.
  `setup_logging()` runs once at the top of `api.py`; `LOG_LEVEL` (default `INFO`) and optional
  `LOG_FILE` (rotating, 1 MB × 3, e.g. `logs/resumatch.log`, gitignored) come from the environment.
- **Request IDs**: `RequestIdMiddleware` gives every request an 8-char ID, stored in a
  `ContextVar` so it lands on every line of that request (including the threadpool-run `def`
  routes), returned as the `X-Request-ID` header and as `request_id` in every error JSON body.
  Unhandled exceptions become a friendly 500 that still carries the ID.
- **Stages**: each pipeline step runs inside `log_stage(logger, "<stage>", **fields)`, which logs
  duration + counts on success and `status=failed` + the full stack trace on failure, then
  re-raises — so the friendly `HTTPException` no longer hides the real error.
  Stages: `parse`, `scrape`, `jd_embedding`, `extract_keywords`, `score_before`, `placement`,
  `tailor`, `score_after`, `export`.
- **Diagnostics**: `resume_sections ... experience_header_found=` (the whole-resume fallback),
  `session_created session=<8>` / `tailor_requested session=<8>` (links requests of one flow),
  and after every tailor `score_change combined=a->b semantic=.. keyword=.. experience=..
  added=[..] lost=[..]` — logged as WARNING when the total drops.
- **Cost**: `TokenUsageLogger` (a LangChain callback on both `ChatOpenAI` clients) logs
  `llm_call purpose=... tokens_in=... tokens_out=...`; `retry.with_backoff` logs each 429 retry.
- **Privacy**: never log resume text, JD text, names, emails or placement bullets — only lengths,
  counts, scores, durations and keyword names. `tests/test_logging.py` fails if planted resume/JD
  strings appear in captured logs.
- **Debugging a failure**: error ref from the UI → search logs for `req=<ref>` → the
  `stage=... status=failed` line names the module (`tailor` → `resume_editor.py`, `score_*` →
  `resume_scorer.py`, `extract_keywords` → `skill_matcher.py`, `parse` → `resume_parser.py`,
  `scrape` → `job_scraper.py`). Logs are in the uvicorn terminal locally and in the Space's
  **Logs** tab on Hugging Face. Run uvicorn with `--no-access-log` to drop its duplicate
  request lines. The Streamlit `main.py` prototype is not instrumented.

**Input limits** — **implemented** via `validators.py`

| Input | Limit | Reason |
|---|---|---|
| Resume file size | 5 MB | Prevent large-upload abuse (`validate_upload`) |
| Resume text | 6,000 tokens | Stay within LLM context safely (`truncate_to_token_limit`) |
| Job description text | 4,000 tokens | Stay within LLM context safely (`truncate_to_token_limit`) |
| Accepted file types | `.pdf`, `.docx` only | Constrain parsing surface area (`validate_upload`) |

**Environment variables** — implemented

```bash
# .env (repo root) — never committed
OPENAI_API_KEY=sk-...
```

Loaded via `python-dotenv` at the very top of each entry point (`app/api.py`, `app/main.py`),
**before** the domain imports — `resume_editor`/`resume_scorer`/`skill_matcher` build their
OpenAI clients at import time, so the key must already be in the environment or the import
crashes. Those two files are exempted from ruff's `E402` for exactly this reason:
```python
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")  # repo root, not cwd-dependent
```

`load_dotenv` never overrides a variable that's already set, so a real environment variable
(e.g. the HF Space Secret, or one set in the OS) always wins over the file. The file lives at
the repo root rather than in `app/` so the Dockerfile's `COPY app/ ./app/` can never bake it
into an image; `.dockerignore` also excludes `**/*.env` as a second layer.

On Hugging Face Spaces, `OPENAI_API_KEY` is set as a Space Secret (Settings → Variables and Secrets),
never hardcoded.

**UI layout** — **implemented**
- Wide layout (`st.set_page_config(layout="wide")`)
- Two-column input: resume upload | job URL with paste fallback
- Two-stage flow: "Analyze" renders `before_score` + an opt-in missing-keyword multiselect;
  "Tailor Resume" (disabled until at least one keyword is selected) renders the full comparison
- Score display via `st.metric()`/`st.progress()` with before/after delta per signal
- Matched (✅) and missing (❌) keywords rendered as single horizontal lines, not one per row
- "Keywords Added by Tailoring" and "Experience Alignment" sections showing what changed
- Word-level diff preview of the tailored resume (green additions, bold keyword highlights) that
  always matches the download exactly
- DOCX download action at the bottom of the flow

---

## Deployment — Hugging Face Spaces

- Runtime: **Docker SDK**, built from the repo's own `Dockerfile` (not the Streamlit SDK — HF's
  Streamlit SDK card wasn't available at Space-creation time; Docker + the Streamlit template
  was used instead, which just means HF builds and runs `Dockerfile` directly rather than
  managing the Streamlit runtime itself).
- `Dockerfile` installs `requirements.txt`, copies `app/`, and runs
  `streamlit run app/main.py --server.port=8501 --server.address=0.0.0.0`.
- `README.md` carries the required HF Spaces front matter:

```yaml
---
title: ResuMatch
emoji: 📄
colorFrom: blue
colorTo: green
sdk: docker
app_port: 8501
pinned: false
---
```

  `app_port: 8501` is required because HF's Docker Spaces default to routing traffic to port
  7860; without it, the Space would build successfully but be unreachable.
- `OPENAI_API_KEY` is set under Space Settings → Variables and Secrets; keys are never hardcoded or
  committed. `.env` doesn't exist on the Space at all — `load_dotenv()` no-ops safely when the
  file is missing, and the secret is already in the container's environment.

---

## Current Status & Roadmap

**Done:**
- **Core scoring feature** — `resume_scorer.py` implements the 50/30/20 weighted score,
  `skill_matcher.py` does LLM-based keyword extraction (no more static list or broken regex),
  `resume_parser.py` isolates the experience section, and `main.py` caches the JD
  embedding/keywords in session state and no longer leaks temp files.
- **UX polish** — `job_scraper.py` sends a `User-Agent` header and returns `None` on failure
  instead of an error string; `main.py` has a pasted-JD fallback textarea, wide layout, before/after
  score display with per-signal progress bars, matched/missing keyword columns, and a DOCX download
  button (`resume_exporter.py`).
- **Production hardening** — `resume_editor.py` migrated off deprecated `LLMChain` to LCEL
  (`prompt | llm | StrOutputParser()`); `validators.py` enforces the 5 MB/`.pdf`/`.docx` upload
  limits and truncates resume/JD text to the token budgets in Input Limits; `retry.py`'s
  `with_backoff` decorator wraps every OpenAI call site (`get_embedding`, `extract_keywords`,
  `edit_resume`) with exponential-backoff retry on 429s; `main.py` wraps the scoring/tailoring flow
  in try/except so no raw exception reaches the UI.
- **Testing** — `tests/` has real content: unit tests for `score_resume`'s weighted arithmetic and
  output contract, `extract_keywords`/`match_keywords`, `extract_experience_section`'s header
  detection (including the "mentioned mid-bullet, not a real header" regression case),
  `split_into_bullets`, `get_embeddings_batch`, and `keyword_placement.find_keyword_placements`,
  plus one integration test that mocks all three external boundaries (OpenAI embeddings, both LCEL
  chains, `requests.get`) and asserts the exact 4-embedding/2-completion API budget. The full suite
  passes with `OPENAI_API_KEY` completely unset, confirming no test path makes a real network call.
- Project scaffolding (tests/, CI, Dockerfile, lint config) is in place, and `ruff check` passes
  cleanly across `app/` and `tests/`.
- **Interactive keyword selection + placement guidance** — tailoring is now a two-stage
  Analyze/Tailor flow; see Keyword Placement above.
- **Semantic score recalibration** — raw cosine similarity between real resume/JD text pairs is
  compressed into roughly a 0.15–0.55 range rather than the full 0–1 range a flat `×100` scale
  assumes; `resume_scorer._rescale_semantic_similarity` min-max rescales against those empirical
  anchors so meaningful tailoring improvements actually move the score.
- **Fixed-template DOCX export, styling decoupled from rendering** — the download always renders
  into the same structured layout (name/contact, SUMMARY/EXPERIENCE/PROJECTS/EDUCATION/SKILLS with
  right-aligned dates + bullets) regardless of the original resume's formatting; every visual
  choice lives in `resume_template.ResumeTemplate`, not hardcoded in `resume_exporter.py`, so the
  look (currently a LaTeX-resume-inspired design) can change via a new template value alone. See
  Resume Export above.
- **Summary/Skills header aliases + dateless entries** — `resume_parser._SECTION_ALIASES`
  recognizes "Professional Summary", "Career Summary", "Profile", and "Profile Summary" as
  `SUMMARY` headers, and "Technical Skills", "Core Skills", "Key Skills", and "Skills Summary" as
  `SKILLS` headers, not just the bare words; `resume_structurer._parse_entries` recognizes an
  entry (bold heading) even with no date range, via a blank-line gap or a marked-bullet-to-unmarked
  transition — so Projects entries formatted as `"Name | Tech Stack"` with no dates render with a
  bold title instead of falling through as an unlabeled bullet, or getting silently absorbed into
  whatever section preceded an unrecognized header.
- **Required vs. preferred keyword weighting** — `skill_matcher.extract_keywords` uses structured
  output to tag each JD keyword `"required"` or `"preferred"` based on how the posting phrases it,
  instead of treating every keyword equally; `keyword_score`/`experience_score` weight matches 2:1
  in favor of required terms (`resume_scorer._weighted_keyword_coverage`); `main.py` surfaces the
  priority as a 🔴/🟡 badge in the multiselect and matched/missing keyword lists. See Scoring
  System above.

All items from the original roadmap (CLAUDE.md issues #3–#11) are now implemented.
