import logging
import random
import time
from functools import wraps

from openai import RateLimitError

logger = logging.getLogger(__name__)


def with_backoff(max_retries: int = 5, base_delay: float = 1.0):
    """Retries the wrapped call with exponential backoff + jitter on OpenAI 429 rate-limit
    errors. Re-raises once max_retries is exhausted."""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except RateLimitError:
                    if attempt == max_retries - 1:
                        logger.error(
                            "openai_rate_limited call=%s gave_up_after=%d attempts",
                            func.__name__,
                            max_retries,
                        )
                        raise
                    delay = base_delay * (2**attempt) + random.uniform(0, base_delay)
                    # A slow request with no error is confusing without this line: it shows
                    # the time went into waiting out OpenAI's rate limit, not into our code.
                    logger.warning(
                        "openai_rate_limited call=%s attempt=%d retry_in=%.1fs",
                        func.__name__,
                        attempt + 1,
                        delay,
                    )
                    time.sleep(delay)

        return wrapper

    return decorator
