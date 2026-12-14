"""
Structured JSON logging configuration.

Replaces the default Python logging format with structured JSON output
suitable for log aggregation systems (Render logs, Langfuse, etc.).

Usage:
    from averon.logging_config import setup_logging, get_logger

    setup_logging(level="INFO")
    logger = get_logger(__name__)
    logger.info("Workflow started", extra={"workflow_id": "abc-123"})
"""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any


class _JSONFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        # Include extra fields passed via logger.info("msg", extra={...})
        for key, value in record.__dict__.items():
            if key not in {
                "name", "msg", "args", "levelname", "levelno", "pathname",
                "filename", "module", "exc_info", "exc_text", "stack_info",
                "lineno", "funcName", "created", "msecs", "relativeCreated",
                "thread", "threadName", "processName", "process", "message",
                "taskName",
            }:
                log_entry[key] = value

        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        if record.stack_info:
            log_entry["stack_info"] = self.formatStack(record.stack_info)

        return json.dumps(log_entry, default=str)


def setup_logging(level: str = "INFO") -> None:
    """
    Configure the root logger with structured JSON output.
    Call once at application startup (in FastAPI lifespan).

    Args:
        level: Log level string ("DEBUG", "INFO", "WARNING", "ERROR").
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JSONFormatter())

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.handlers = [handler]

    # Silence noisy third-party loggers in production
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("psycopg").setLevel(logging.WARNING)
    logging.getLogger("psycopg_pool").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """
    Get a named logger. Use __name__ as the logger name in each module.

    Example:
        logger = get_logger(__name__)
        logger.info("Processing request", extra={"workflow_id": wf_id})
    """
    return logging.getLogger(name)



def safe_db_label(database_url: str) -> str:
    """
    Describe a database URL for logs/console WITHOUT the username or password.
    'postgresql://user:secret@host.neon.tech/db?sslmode=require' → 'host.neon.tech/db'
    """
    from urllib.parse import urlparse

    parsed = urlparse(database_url)
    return f"{parsed.hostname or 'unknown-host'}{parsed.path}"
