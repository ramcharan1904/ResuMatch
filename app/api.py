"""FastAPI backend for the React frontend.

This module is the direct replacement for the orchestration half of the old Streamlit
`main.py` — it owns the same two-stage Analyze/Tailor flow and calls the exact same
domain modules, unchanged. What it does *not* own is presentation: scores, keywords and
diffs go out as JSON, and the browser decides how to draw them.

The one genuinely new problem is state. Streamlit re-ran the whole script on every
interaction and kept `jd_embedding` / `jd_keywords` alive in `st.session_state` so the
before- and after-scoring passes could share them. HTTP has no equivalent: /analyze and
/tailor are separate requests that share nothing by default. Re-deriving the JD embedding
and keywords on /tailor would silently double this app's documented API budget, and
round-tripping a 1536-float embedding through the browser just to hand it back is pure
waste — so the analysis is parked in a server-side session, and the client carries only
an opaque id.
"""

import logging
import os
import tempfile
import time
import uuid
from pathlib import Path
from threading import Lock
from urllib.parse import urlparse

from dotenv import load_dotenv

# Must run before the domain imports below. resume_editor, resume_scorer and skill_matcher
# build their OpenAI clients at import time, and those clients read OPENAI_API_KEY the
# moment they are created — so the key has to be in the environment before the first
# `from resume_editor import ...` line executes, or the import itself crashes.
#
# The path is explicit (the repo root, one level above this file) rather than
# load_dotenv()'s default search, which depends on where the server was launched from.
# The file lives at the root, not in app/, so the Dockerfile's `COPY app/` can never
# bake the key into an image.
#
# load_dotenv never overrides a variable that is already set. That is deliberate: on
# Hugging Face the key arrives as a real environment variable (a Space Secret) and must
# win; .env is only a local-development convenience.
load_dotenv(Path(__file__).parent.parent / ".env")

# Right after .env is loaded (so LOG_LEVEL / LOG_FILE from it apply) and before the domain
# imports (so anything they log at import time is already formatted).
from logging_config import log_stage, request_id_var, setup_logging

setup_logging()

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from job_scraper import extract_job_description
from keyword_placement import find_keyword_placements
from pydantic import BaseModel
from resume_diff import render_tailored_html
from resume_editor import edit_resume
from resume_exporter import export_docx
from resume_parser import extract_experience_section, parse_docx, parse_pdf
from resume_scorer import get_embedding, score_resume
from skill_matcher import extract_keywords, match_keywords
from starlette.exceptions import HTTPException as StarletteHTTPException
from validators import truncate_to_token_limit, validate_upload

logger = logging.getLogger("api")

RESUME_TOKEN_LIMIT = 6000
JOB_DESC_TOKEN_LIMIT = 4000

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

app = FastAPI(title="ResuMatch API")

# The Vite dev server runs on its own origin (localhost:5173) while this API runs on
# localhost:8000, so the browser treats every request as cross-origin and blocks it
# unless the server opts in. In production both are served from one origin (see the
# Dockerfile), making this a development-only concession.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
    # Browsers hide response headers from cross-origin JavaScript unless listed here.
    expose_headers=["X-Request-ID"],
)


# --------------------------------------------------------------------------------------
# Logging: request IDs and error responses
# --------------------------------------------------------------------------------------


class RequestIdMiddleware:
    """Gives every HTTP request a short ID and writes one summary line when it finishes.

    How it works, step by step:
      1. Make an ID (8 hex characters, e.g. "a1b2c3d4") and store it in request_id_var.
         From now on every log line written for this request carries `req=a1b2c3d4`.
      2. Run the app. On the way out, add an `X-Request-ID: a1b2c3d4` response header.
      3. If the app crashed with an error nobody handled, log the stack trace and send a
         friendly 500 that still includes the ID — so even the worst failure is findable.
      4. Log `request method=POST path=/api/tailor status=200 ms=5230`.

    This is a "pure ASGI" middleware (a class with __call__(scope, receive, send)) rather
    than @app.middleware("http"), because that form can't catch unhandled errors cleanly.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex[:8]
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status_code = 500
        response_started = False

        async def send_with_request_id(message):
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = [*message.get("headers", []), (b"x-request-id", request_id.encode())]
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception("unhandled_error path=%s", scope["path"])
            if response_started:
                raise  # Too late to send a different response; let the server close it.
            fallback = JSONResponse(
                {"detail": "Something went wrong on our side.", "request_id": request_id},
                status_code=500,
            )
            await fallback(scope, receive, send_with_request_id)
        finally:
            ms = round((time.perf_counter() - start) * 1000)
            # Only the path, never the query string or body.
            logger.info(
                "request method=%s path=%s status=%d ms=%d",
                scope["method"],
                scope["path"],
                status_code,
                ms,
            )
            request_id_var.reset(token)


app.add_middleware(RequestIdMiddleware)


@app.exception_handler(StarletteHTTPException)
async def http_error_with_request_id(request, exc):
    """Every error we raise on purpose (HTTPException) goes through here. Two jobs:
    log it (4xx = the user's input, WARNING; 5xx = our problem, ERROR), and add
    `request_id` to the JSON so the UI can show "Error ref: a1b2c3d4".

    The `detail` messages are our own fixed sentences, so logging them is safe — they
    never contain resume text."""
    level = logging.WARNING if exc.status_code < 500 else logging.ERROR
    logger.log(level, "http_error status=%d detail=%r", exc.status_code, exc.detail)
    return JSONResponse(
        {"detail": exc.detail, "request_id": request_id_var.get()},
        status_code=exc.status_code,
        headers=getattr(exc, "headers", None),
    )


def _score_fields(score: dict) -> dict:
    """The numbers from a score_resume() result, ready for log_stage fields."""
    return {
        "combined": score["combined_score"],
        "semantic": score["semantic_score"],
        "keyword": score["keyword_score"],
        "experience": score["experience_score"],
        "matched": len(score["matched_keywords"]),
        "missing": len(score["missing_keywords"]),
    }


# --------------------------------------------------------------------------------------
# Session store
# --------------------------------------------------------------------------------------

# In-memory and single-process on purpose: sessions hold resume text, which is PII, so it
# should live no longer than the flow that needs it and never touch disk. That does mean
# analysis is lost on restart and this won't survive being scaled to multiple workers —
# an acceptable trade for a single-container deployment, and the seam to swap in Redis if
# that ever changes.
_SESSION_TTL_SECONDS = 60 * 60
_sessions: dict[str, dict] = {}
_sessions_lock = Lock()


def _purge_expired_sessions() -> None:
    cutoff = time.time() - _SESSION_TTL_SECONDS
    expired = [sid for sid, data in _sessions.items() if data["created_at"] < cutoff]
    for sid in expired:
        del _sessions[sid]


def _create_session(data: dict) -> str:
    session_id = str(uuid.uuid4())
    with _sessions_lock:
        _purge_expired_sessions()
        _sessions[session_id] = {**data, "created_at": time.time()}
    return session_id


def _get_session(session_id: str) -> dict:
    with _sessions_lock:
        _purge_expired_sessions()
        session = _sessions.get(session_id)
    if session is None:
        raise HTTPException(
            status_code=404,
            detail="Your analysis session expired. Please analyze your resume again.",
        )
    return session


def _update_session(session_id: str, updates: dict) -> None:
    with _sessions_lock:
        if session_id in _sessions:
            _sessions[session_id].update(updates)


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


class _UploadAdapter:
    """Gives `validators.validate_upload` the `.name`/`.size` attributes it expects.

    That function was written against Streamlit's uploaded-file object; FastAPI's
    `UploadFile` exposes `.filename` instead, and its `.size` is unreliable. Adapting at
    this boundary keeps `validators.py` — and the tests covering it — untouched.
    """

    def __init__(self, filename: str, size: int):
        self.name = filename
        self.size = size


def _parse_resume(filename: str, contents: bytes) -> str:
    """Writes the upload to a temp file for the parsers (both need a real path), then
    always removes it — resumes are PII and must not outlive the request."""
    suffix = os.path.splitext(filename)[1].lower()
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(contents)
            tmp_path = tmp.name
        return parse_pdf(tmp_path) if suffix == ".pdf" else parse_docx(tmp_path)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


def _resolve_job_description(job_url: str, job_text: str) -> tuple[str, str | None]:
    """Returns (job_description, warning). Mirrors the Streamlit behaviour: a URL is
    tried first and any failure degrades to the pasted text rather than erroring out."""
    warning = None
    job_desc = None

    if job_url:
        # Log only the site (e.g. "boards.greenhouse.io"), not the full URL.
        host = urlparse(job_url).hostname or "invalid-url"
        try:
            with log_stage(logger, "scrape", host=host) as stage:
                job_desc = extract_job_description(job_url)
                stage["chars"] = len(job_desc) if job_desc else 0
        except Exception:
            job_desc = None  # log_stage already logged the stack trace
        if job_desc is None:
            # Not an error we can fix — many job boards block scrapers — but worth seeing
            # how often it happens, and on which sites.
            logger.warning("scrape_fallback host=%s has_pasted_text=%s", host, bool(job_text))
            warning = (
                "Couldn't fetch that job posting URL — falling back to the pasted "
                "description, if provided."
            )

    if not job_desc:
        job_desc = job_text

    if not job_desc:
        raise HTTPException(
            status_code=400,
            detail=(
                "We couldn't get a job description from that URL, and none was pasted. "
                "Please paste the job description and try again."
            ),
        )

    return job_desc, warning


# --------------------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------------------


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/api/analyze")
async def analyze(
    resume: UploadFile = File(...),
    job_url: str = Form(""),
    job_text: str = Form(""),
) -> dict:
    """Stage 1: parse the resume, resolve the JD, score the original, open a session."""
    contents = await resume.read()
    is_valid, validation_error = validate_upload(
        _UploadAdapter(resume.filename or "", len(contents))
    )
    if not is_valid:
        raise HTTPException(status_code=400, detail=validation_error)

    file_type = os.path.splitext(resume.filename or "")[1].lower()
    try:
        with log_stage(logger, "parse", file_type=file_type, bytes=len(contents)) as stage:
            resume_text = _parse_resume(resume.filename or "", contents)
            stage["chars"] = len(resume_text)
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="We couldn't read that file. Please upload a valid .pdf or .docx resume.",
        ) from None

    if not resume_text.strip():
        raise HTTPException(
            status_code=400,
            detail="We couldn't find any text in that resume. Scanned or image-only "
            "PDFs aren't supported.",
        )

    resume_text = truncate_to_token_limit(resume_text, RESUME_TOKEN_LIMIT)
    experience_text = extract_experience_section(resume_text)
    # extract_experience_section returns the WHOLE resume when it can't find an
    # "Experience" header. That fallback changes the experience score, so it's worth
    # seeing in the logs (one suspected cause of score drops — see BACKEND_ROADMAP.md §2).
    logger.info(
        "resume_sections chars=%d experience_chars=%d experience_header_found=%s",
        len(resume_text),
        len(experience_text),
        experience_text != resume_text,
    )

    job_desc, warning = _resolve_job_description(job_url.strip(), job_text.strip())
    job_desc = truncate_to_token_limit(job_desc, JOB_DESC_TOKEN_LIMIT)
    logger.info(
        "job_description source=%s chars=%d",
        "pasted" if warning or not job_url.strip() else "url",
        len(job_desc),
    )

    try:
        with log_stage(logger, "jd_embedding"):
            jd_embedding = get_embedding(job_desc)
        with log_stage(logger, "extract_keywords") as stage:
            jd_keywords = extract_keywords(job_desc)
            stage["keywords"] = len(jd_keywords)
            stage["required"] = sum(k["priority"] == "required" for k in jd_keywords)
        with log_stage(logger, "score_before") as stage:
            before_score = score_resume(resume_text, experience_text, jd_embedding, jd_keywords)
            stage.update(_score_fields(before_score))
    except Exception:
        raise HTTPException(
            status_code=502,
            detail="We couldn't score your resume right now. Please try again in a moment.",
        ) from None

    session_id = _create_session(
        {
            "resume_text": resume_text,
            "experience_text": experience_text,
            "job_desc": job_desc,
            "jd_embedding": jd_embedding,
            "jd_keywords": jd_keywords,
            "before_score": before_score,
        }
    )
    # The /tailor and /export requests that follow get new request IDs. Logging the first
    # 8 characters of the session links them back to this analyze: search "session=1f9e2a7c".
    logger.info("session_created session=%s", session_id[:8])

    return {
        "session_id": session_id,
        "before_score": before_score,
        "warning": warning,
    }


class TailorRequest(BaseModel):
    session_id: str
    keywords: list[str]


@app.post("/api/tailor")
def tailor(request: TailorRequest) -> dict:
    """Stage 2: tailor toward the selected keywords, then re-score against the *full* JD
    keyword set — not just the selected subset — so the after-score stays an honest
    measure of overall fit rather than a self-graded exam."""
    if not request.keywords:
        raise HTTPException(
            status_code=400, detail="Select at least one keyword to tailor toward."
        )

    session = _get_session(request.session_id)
    logger.info(
        "tailor_requested session=%s keywords=%s",
        request.session_id[:8],
        request.keywords,  # keyword names come from the job post, not the resume
    )

    try:
        with log_stage(logger, "placement", keywords=len(request.keywords)) as stage:
            placements = find_keyword_placements(session["resume_text"], request.keywords)
            # Only the count: the dict's values are resume bullets (PII).
            stage["placed"] = len(placements)
        with log_stage(logger, "tailor", chars_in=len(session["resume_text"])) as stage:
            tailored_resume = edit_resume(
                session["resume_text"],
                session["job_desc"],
                request.keywords,
                placements,
            )
            stage["chars_out"] = len(tailored_resume)
        tailored_experience_text = extract_experience_section(tailored_resume)
        with log_stage(logger, "score_after") as stage:
            after_score = score_resume(
                tailored_resume,
                tailored_experience_text,
                session["jd_embedding"],
                session["jd_keywords"],
            )
            stage.update(_score_fields(after_score))
    except Exception:
        raise HTTPException(
            status_code=502,
            detail="We couldn't tailor your resume right now. Please try again in a moment.",
        ) from None

    _update_session(
        request.session_id,
        {
            "tailored_resume": tailored_resume,
            "tailored_experience_text": tailored_experience_text,
            "after_score": after_score,
        },
    )

    before_score = session["before_score"]
    jd_keywords = session["jd_keywords"]

    before_matched = {k["keyword"] for k in before_score["matched_keywords"]}
    newly_added_keywords = sorted(
        (k for k in after_score["matched_keywords"] if k["keyword"] not in before_matched),
        key=lambda k: k["keyword"],
    )

    # One line that explains a score change. If the total drops, this shows which signal
    # dropped, and whether the rewrite LOST keywords the original already matched.
    after_matched = {k["keyword"] for k in after_score["matched_keywords"]}
    lost_keywords = sorted(before_matched - after_matched)
    logger.log(
        logging.WARNING if after_score["combined_score"] < before_score["combined_score"]
        else logging.INFO,
        "score_change combined=%d->%d semantic=%d->%d keyword=%d->%d experience=%d->%d "
        "added=%s lost=%s experience_header_found_after=%s",
        before_score["combined_score"], after_score["combined_score"],
        before_score["semantic_score"], after_score["semantic_score"],
        before_score["keyword_score"], after_score["keyword_score"],
        before_score["experience_score"], after_score["experience_score"],
        [k["keyword"] for k in newly_added_keywords],
        lost_keywords,
        tailored_experience_text != tailored_resume,
    )

    experience_matched_before, _ = match_keywords(jd_keywords, session["experience_text"])
    experience_matched_after, _ = match_keywords(jd_keywords, tailored_experience_text)
    experience_before_keywords = {k["keyword"] for k in experience_matched_before}

    return {
        "after_score": after_score,
        "tailored_resume": tailored_resume,
        "diff_html": render_tailored_html(
            session["resume_text"],
            tailored_resume,
            [k["keyword"] for k in jd_keywords],
        ),
        "newly_added_keywords": newly_added_keywords,
        "experience_alignment": {
            "before": experience_matched_before,
            "after": [
                {**k, "is_new": k["keyword"] not in experience_before_keywords}
                for k in experience_matched_after
            ],
        },
    }


class ExportRequest(BaseModel):
    session_id: str


@app.post("/api/export")
def export(request: ExportRequest) -> Response:
    """Renders the stored tailored text into the fixed DOCX template. Exporting from the
    session rather than from client-supplied text guarantees the download matches the
    diff preview the user just approved."""
    session = _get_session(request.session_id)
    tailored_resume = session.get("tailored_resume")
    if not tailored_resume:
        raise HTTPException(
            status_code=400, detail="Tailor your resume before downloading it."
        )

    try:
        with log_stage(logger, "export", session=request.session_id[:8]) as stage:
            document_bytes = export_docx(tailored_resume)
            stage["bytes"] = len(document_bytes)
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="We couldn't build your document right now. Please try again in a moment.",
        ) from None

    return Response(
        content=document_bytes,
        media_type=DOCX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="tailored_resume.docx"'},
    )
