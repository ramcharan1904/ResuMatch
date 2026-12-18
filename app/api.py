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

import os
import tempfile
import time
import uuid
from pathlib import Path
from threading import Lock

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

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from job_scraper import extract_job_description
from keyword_placement import find_keyword_placements
from pydantic import BaseModel
from resume_diff import render_tailored_html
from resume_editor import edit_resume
from resume_exporter import export_docx
from resume_parser import extract_experience_section, parse_docx, parse_pdf
from resume_scorer import get_embedding, score_resume
from skill_matcher import extract_keywords, match_keywords
from validators import truncate_to_token_limit, validate_upload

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
)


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
        try:
            job_desc = extract_job_description(job_url)
        except Exception:
            job_desc = None
        if job_desc is None:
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

    try:
        resume_text = _parse_resume(resume.filename or "", contents)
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

    job_desc, warning = _resolve_job_description(job_url.strip(), job_text.strip())
    job_desc = truncate_to_token_limit(job_desc, JOB_DESC_TOKEN_LIMIT)

    try:
        jd_embedding = get_embedding(job_desc)
        jd_keywords = extract_keywords(job_desc)
        before_score = score_resume(resume_text, experience_text, jd_embedding, jd_keywords)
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

    try:
        placements = find_keyword_placements(session["resume_text"], request.keywords)
        tailored_resume = edit_resume(
            session["resume_text"],
            session["job_desc"],
            request.keywords,
            placements,
        )
        tailored_experience_text = extract_experience_section(tailored_resume)
        after_score = score_resume(
            tailored_resume,
            tailored_experience_text,
            session["jd_embedding"],
            session["jd_keywords"],
        )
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
        document_bytes = export_docx(tailored_resume)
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
