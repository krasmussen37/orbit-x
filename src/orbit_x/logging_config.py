"""G1/G2/G3: Structured logging, observability metrics, and error handling.

Provides:
- JSON-formatted structured logging for SLS ingestion
- Timer context manager for pipeline stage instrumentation
- Error handler with retry/backoff and actionable log output
- Metrics collector for per-stage counters

Usage:
    from orbit_x.logging_config import get_logger, PipelineTimer, metrics, retry_api_call

    log = get_logger("xsg.ingest")
    log.info("Starting ingestion", extra={"account": handle, "tier": "tier1"})

    with PipelineTimer("ingest", log):
        # ... pipeline work ...
        metrics.inc("tweets_fetched", count=50)

    result = retry_api_call(lambda: session.get(url), logger=log)
"""

import functools
import logging
import logging.handlers
import os
import sys
import time
import traceback
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from pythonjsonlogger.json import JsonFormatter

try:
    from config import load_config
except ImportError:
    from orbit_x.config import load_config

# --- Logging Setup ---

_RUNTIME_CONFIG = load_config()
LOG_DIR = Path(
    os.environ.get("ORBIT_X_LOG_DIR", _RUNTIME_CONFIG["log_dir"])
).expanduser()
LOG_FILE = LOG_DIR / "xsg.log"
LOG_LEVEL = os.environ.get("XSG_LOG_LEVEL", "INFO").upper()


def _setup_logging():
    """Configure the root xsg logger with JSON formatter."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    fmt = JsonFormatter(
        fmt="%(asctime)s %(levelname)s %(name)s %(funcName)s %(message)s",
        rename_fields={"asctime": "timestamp", "levelname": "level",
                        "name": "module", "funcName": "function"},
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    # Console handler (JSON)
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)

    # Rotating file handler
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)

    root = logging.getLogger("xsg")
    root.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))
    root.addHandler(console)
    root.addHandler(file_handler)
    root.propagate = False

    return root


_root_logger = _setup_logging()


def get_logger(name: str) -> logging.Logger:
    """Get a structured logger. Name should be like 'xsg.ingest' or 'xsg.score'."""
    if not name.startswith("xsg."):
        name = f"xsg.{name}"
    return logging.getLogger(name)


# --- Metrics Collector (G2) ---

class MetricsCollector:
    """Simple in-process metrics collector for pipeline observability."""

    def __init__(self):
        self._counters: dict[str, int] = defaultdict(int)
        self._timers: dict[str, list[float]] = defaultdict(list)

    def inc(self, name: str, count: int = 1):
        """Increment a counter."""
        self._counters[name] += count

    def record_time(self, name: str, duration_ms: float):
        """Record a timing measurement."""
        self._timers[name].append(duration_ms)

    def get(self, name: str) -> int:
        """Get a counter value."""
        return self._counters.get(name, 0)

    def summary(self) -> dict:
        """Get all metrics as a summary dict."""
        result = {}
        for k, v in sorted(self._counters.items()):
            result[k] = v
        for k, times in sorted(self._timers.items()):
            result[f"{k}_count"] = len(times)
            result[f"{k}_total_ms"] = round(sum(times), 1)
            result[f"{k}_avg_ms"] = round(sum(times) / len(times), 1) if times else 0
        return result

    def reset(self):
        """Reset all metrics."""
        self._counters.clear()
        self._timers.clear()


metrics = MetricsCollector()


# --- Pipeline Timer (G2) ---

@contextmanager
def PipelineTimer(stage: str, logger: logging.Logger = None):
    """Context manager that times a pipeline stage and logs it.

    Usage:
        with PipelineTimer("scoring", log):
            score_all_tweets()
    """
    log = logger or get_logger("xsg.pipeline")
    start = time.monotonic()
    log.info(f"Pipeline stage started: {stage}", extra={"stage": stage})
    try:
        yield
    except Exception as e:
        duration_ms = (time.monotonic() - start) * 1000
        metrics.record_time(f"stage.{stage}", duration_ms)
        metrics.inc("stage_errors")
        log.error(
            f"Pipeline stage failed: {stage}",
            extra={
                "stage": stage,
                "duration_ms": round(duration_ms, 1),
                "error_type": type(e).__name__,
                "error_message": str(e),
                "suggested_action": "Check logs for stack trace, fix and retry",
            },
        )
        raise
    else:
        duration_ms = (time.monotonic() - start) * 1000
        metrics.record_time(f"stage.{stage}", duration_ms)
        log.info(
            f"Pipeline stage completed: {stage}",
            extra={
                "stage": stage,
                "duration_ms": round(duration_ms, 1),
            },
        )


# --- Error Handling & Retry (G3) ---

def retry_api_call(func, max_retries: int = 3, base_delay: float = 1.0,
                   logger: logging.Logger = None):
    """Retry an API call with exponential backoff.

    Handles rate limits (429), server errors (5xx), and timeouts.
    Returns None on exhausted retries.
    """
    log = logger or get_logger("xsg.api")

    for attempt in range(1, max_retries + 1):
        try:
            result = func()

            # Check for rate limiting
            if hasattr(result, 'status_code'):
                if result.status_code == 429:
                    retry_after = int(result.headers.get('Retry-After', base_delay * attempt))
                    log.warning(
                        "Rate limited",
                        extra={
                            "attempt": attempt,
                            "retry_after": retry_after,
                            "error_type": "rate_limit",
                            "suggested_action": f"Waiting {retry_after}s before retry",
                        },
                    )
                    metrics.inc("api_rate_limits")
                    time.sleep(retry_after)
                    continue

                if result.status_code >= 500:
                    log.warning(
                        "Server error",
                        extra={
                            "attempt": attempt,
                            "status_code": result.status_code,
                            "error_type": "server_error",
                            "suggested_action": "Retrying with backoff",
                        },
                    )
                    metrics.inc("api_server_errors")
                    time.sleep(base_delay * (2 ** (attempt - 1)))
                    continue

            metrics.inc("api_calls_success")
            return result

        except Exception as e:
            delay = base_delay * (2 ** (attempt - 1))
            log.warning(
                f"API call failed (attempt {attempt}/{max_retries})",
                extra={
                    "attempt": attempt,
                    "max_retries": max_retries,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                    "retry_delay": delay,
                    "suggested_action": "Retrying with exponential backoff",
                },
            )
            metrics.inc("api_call_errors")
            if attempt < max_retries:
                time.sleep(delay)

    log.error(
        "API call exhausted all retries",
        extra={
            "max_retries": max_retries,
            "error_type": "retries_exhausted",
            "suggested_action": "Check API credentials and endpoint availability",
        },
    )
    metrics.inc("api_retries_exhausted")
    return None


def log_scoring_error(logger: logging.Logger, lens: str, tweet_id: str, error: Exception):
    """Log a scoring error with context (G3). Don't block other lenses."""
    logger.error(
        f"Scoring failed for {lens} lens",
        extra={
            "lens": lens,
            "tweet_id": tweet_id,
            "error_type": type(error).__name__,
            "error_message": str(error),
            "suggested_action": f"Check {lens} lens implementation. This tweet was skipped.",
        },
    )
    metrics.inc(f"scoring_errors.{lens}")


def log_db_error(logger: logging.Logger, operation: str, error: Exception,
                 query: str = None):
    """Log a database error with context (G3)."""
    extra = {
        "operation": operation,
        "error_type": type(error).__name__,
        "error_message": str(error),
        "suggested_action": "Check database integrity. Run init_db if needed.",
    }
    if query:
        # Truncate query for safety (no secrets in queries)
        extra["query"] = query[:200]
    logger.error(f"Database error in {operation}", extra=extra)
    metrics.inc("db_errors")
