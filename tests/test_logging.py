"""Logging tests: request IDs reach the browser, errors are findable, and resume text
never ends up in the logs.

Every OpenAI-backed function is replaced with a fake, so nothing here touches the network.
`api.py` imports those functions by name (`from resume_scorer import score_resume`), so
the fakes are patched onto the `api` module itself.
"""

import logging

import api
import pytest
from fastapi.testclient import TestClient
from logging_config import request_id_var

# Unusual strings that could never appear in a log line by accident. If any of them shows
# up in the captured logs, resume or job-post text has leaked.
SECRET_NAME = "Zelphira Quonsetville"
SECRET_EMAIL = "zelphira.q@example-secret.test"
SECRET_BULLET = "Reticulated 7431 splines for the Quonset initiative"
SECRET_JD = "Seeking a Flumbergast wrangler"

RESUME_TEXT = f"""{SECRET_NAME}
{SECRET_EMAIL}

EXPERIENCE
{SECRET_BULLET} using Python.

SKILLS
Python
"""

KEYWORDS = [
    {"keyword": "Python", "priority": "required"},
    {"keyword": "SQL", "priority": "required"},
]


def _fake_score(resume_text, experience_text, jd_embedding, jd_keywords):
    matched = [k for k in jd_keywords if k["keyword"].lower() in resume_text.lower()]
    missing = [k for k in jd_keywords if k not in matched]
    return {
        "combined_score": 50 + 10 * len(matched),
        "semantic_score": 60,
        "keyword_score": 50 * len(matched),
        "experience_score": 40,
        "matched_keywords": matched,
        "missing_keywords": missing,
    }


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api, "_parse_resume", lambda filename, contents: RESUME_TEXT)
    monkeypatch.setattr(api, "get_embedding", lambda text: [1.0, 0.0])
    monkeypatch.setattr(api, "extract_keywords", lambda text: KEYWORDS)
    monkeypatch.setattr(api, "score_resume", _fake_score)
    monkeypatch.setattr(
        api, "find_keyword_placements", lambda text, kws: {kws[0]: SECRET_BULLET}
    )
    monkeypatch.setattr(
        api, "edit_resume", lambda resume, jd, kws, placements: resume + "\nSQL\n"
    )
    return TestClient(api.app)


def _analyze(client):
    return client.post(
        "/api/analyze",
        files={"resume": ("resume.docx", b"fake-bytes", "application/octet-stream")},
        data={"job_url": "", "job_text": SECRET_JD},
    )


def test_every_response_has_a_request_id(client):
    response = client.get("/api/health")
    request_id = response.headers["X-Request-ID"]
    assert len(request_id) == 8
    # Two requests never share an ID.
    assert client.get("/api/health").headers["X-Request-ID"] != request_id


def test_error_response_includes_the_same_request_id(client):
    response = client.post(
        "/api/tailor", json={"session_id": "no-such-session", "keywords": ["SQL"]}
    )
    assert response.status_code == 404
    body = response.json()
    assert body["detail"].startswith("Your analysis session expired")
    # The ID in the body (what the UI shows) matches the header (what's in the logs).
    assert body["request_id"] == response.headers["X-Request-ID"]


def test_request_id_reaches_code_running_in_the_threadpool(client, monkeypatch):
    # /api/tailor is a plain `def` route, so FastAPI runs it on a worker thread. The ID is
    # stored in a ContextVar; this proves it survives the jump to that thread, which is
    # what puts `req=...` on the stage log lines.
    seen = []

    def spy_score(*args):
        seen.append(request_id_var.get())
        return _fake_score(*args)

    session_id = _analyze(client).json()["session_id"]
    monkeypatch.setattr(api, "score_resume", spy_score)
    response = client.post("/api/tailor", json={"session_id": session_id, "keywords": ["SQL"]})

    assert seen == [response.headers["X-Request-ID"]]


def test_unhandled_error_returns_friendly_500_with_request_id(client, monkeypatch):
    # render_tailored_html sits outside every try/except in /tailor — the kind of bug
    # that used to become a bare "Internal Server Error" with nothing in the logs.
    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(api, "render_tailored_html", broken)
    session_id = _analyze(client).json()["session_id"]
    response = client.post("/api/tailor", json={"session_id": session_id, "keywords": ["SQL"]})

    assert response.status_code == 500
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


def test_failed_stage_logs_the_stack_trace(client, monkeypatch, caplog):
    def broken_llm(*args):
        raise RuntimeError("openai exploded")

    monkeypatch.setattr(api, "edit_resume", broken_llm)
    session_id = _analyze(client).json()["session_id"]
    with caplog.at_level(logging.INFO):
        response = client.post(
            "/api/tailor", json={"session_id": session_id, "keywords": ["SQL"]}
        )

    assert response.status_code == 502
    failed = [r for r in caplog.records if "stage=tailor" in r.getMessage()]
    assert failed and "status=failed" in failed[0].getMessage()
    # exc_info means the full traceback was written — the real error is no longer lost.
    assert failed[0].exc_info is not None
    assert "openai exploded" in caplog.text


def test_full_flow_logs_stages_but_never_resume_or_job_text(client, caplog):
    with caplog.at_level(logging.DEBUG):
        session_id = _analyze(client).json()["session_id"]
        client.post("/api/tailor", json={"session_id": session_id, "keywords": ["SQL"]})
        client.post("/api/export", json={"session_id": session_id})

    log_text = caplog.text
    # The stages we rely on for debugging are all there...
    stages = ("parse", "extract_keywords", "score_before", "placement", "tailor")
    for stage in (*stages, "score_after", "export"):
        assert f"stage={stage}" in log_text, f"missing stage={stage}"
    assert "score_change combined=60->70" in log_text
    # ...and none of the private text is.
    for secret in (SECRET_NAME, SECRET_EMAIL, SECRET_BULLET, SECRET_JD):
        assert secret not in log_text, f"PII leaked into logs: {secret!r}"
