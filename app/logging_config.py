"""One place that decides how ResuMatch logs.

Every log line looks like this:

    2026-12-25 10:42:07 INFO  req=a1b2c3d4 api: stage=tailor ms=4210 keywords=2

The `req=` part is the request ID. Every line written while handling one HTTP request
carries the same ID, and the same ID is sent back to the browser (the `X-Request-ID`
header and the `request_id` field of error responses). So when the UI shows
"Error ref: a1b2c3d4", searching the logs for `req=a1b2c3d4` gives you the whole story of
that one request, in order, including the stack trace of whatever broke.

Where the logs go:
  - Locally: the terminal running uvicorn (stderr). Set LOG_FILE=logs/resumatch.log to
    also write a rotating file.
  - Hugging Face Spaces: anything on stderr shows up in the Space's "Logs" tab.

PRIVACY RULE: never log resume text, job-description text, names or emails. Log lengths,
counts, scores, durations and keyword names (keywords come from the job post, not the
person). tests/test_logging.py fails if resume text ever appears in the logs.
"""

import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler

from langchain_core.callbacks import BaseCallbackHandler

# A ContextVar is like a global variable, except each request gets its own copy. Two
# requests running at the same time each see their own ID, never each other's. "-" means
# "not inside a request" (e.g. log lines written at startup).
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

LOG_FORMAT = "%(asctime)s %(levelname)-5s req=%(request_id)s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class RequestIdFilter(logging.Filter):
    """Stamps the current request ID onto every log record, so the format string's
    %(request_id)s always has a value. Attached to handlers, so it also covers log lines
    from libraries (uvicorn, httpx) that know nothing about our request IDs."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def setup_logging() -> None:
    """Configure the root logger once. Safe to call more than once (Streamlit re-runs the
    whole script on every click, and tests import the app repeatedly)."""
    root = logging.getLogger()
    if getattr(root, "_resumatch_configured", False):
        return

    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    root.setLevel(getattr(logging, level_name, logging.INFO))

    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)
    handlers: list[logging.Handler] = [logging.StreamHandler()]

    log_file = os.getenv("LOG_FILE")
    if log_file:
        os.makedirs(os.path.dirname(log_file) or ".", exist_ok=True)
        # Rotating: when the file hits 1 MB it is renamed to .1 and a new one starts, keeping
        # 3 old files — so a long-running server can never fill the disk with logs.
        handlers.append(
            RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        )

    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(RequestIdFilter())
        root.addHandler(handler)

    # These libraries log one INFO line per HTTP call to OpenAI, which buries our own
    # lines. Their warnings and errors still come through.
    for noisy in ("httpx", "httpcore", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    root._resumatch_configured = True


def _format_fields(fields: dict) -> str:
    """{"keywords": 2, "chars": 3100} -> " keywords=2 chars=3100" (leading space, or "")."""
    return "".join(f" {key}={value}" for key, value in fields.items() if value is not None)


@contextmanager
def log_stage(logger: logging.Logger, stage: str, **fields):
    """Times one step of the pipeline and writes one log line when it ends.

    Usage:
        with log_stage(logger, "tailor", keywords=len(keywords)) as stage_fields:
            tailored = edit_resume(...)
            stage_fields["chars_out"] = len(tailored)   # add facts learned during the stage

    Success  -> INFO  "stage=tailor ms=4210 keywords=2 chars_out=3100"
    Failure  -> ERROR "stage=tailor ms=950 keywords=2 status=failed" + the full stack trace,
                then the exception is re-raised so the caller still handles it.
    """
    start = time.perf_counter()
    try:
        yield fields
    except Exception:
        ms = round((time.perf_counter() - start) * 1000)
        logger.exception("stage=%s ms=%d%s status=failed", stage, ms, _format_fields(fields))
        raise
    ms = round((time.perf_counter() - start) * 1000)
    logger.info("stage=%s ms=%d%s", stage, ms, _format_fields(fields))


class TokenUsageLogger(BaseCallbackHandler):
    """LangChain calls on_llm_end after every chat-model call. Attaching this to a
    ChatOpenAI client (callbacks=[...]) logs how many tokens each call used — that is what
    OpenAI bills for, so these lines are the cost of a run.

    It reads only the token counts, never the prompt or the answer (those contain resume
    text)."""

    def __init__(self, purpose: str):
        self.purpose = purpose
        self._logger = logging.getLogger("llm")

    def on_llm_end(self, response, **kwargs) -> None:
        usage = (response.llm_output or {}).get("token_usage") or {}
        model = (response.llm_output or {}).get("model_name", "?")
        self._logger.info(
            "llm_call purpose=%s model=%s tokens_in=%s tokens_out=%s",
            self.purpose,
            model,
            usage.get("prompt_tokens", "?"),
            usage.get("completion_tokens", "?"),
        )
