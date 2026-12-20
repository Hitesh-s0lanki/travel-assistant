import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from os import getenv
from traceback import extract_tb
from typing import TextIO


class ApplicationLogFormatter(logging.Formatter):
    fields = (
        "request_id",
        "conversation_id",
        "method",
        "route",
        "status_code",
        "duration_ms",
        "session_backend",
    )

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for field in self.fields:
            if (value := getattr(record, field, None)) is not None:
                entry[field] = value
        if record.exc_info:
            exception_type, _, traceback = record.exc_info
            entry["error_type"] = exception_type.__name__
            entry["traceback"] = "\n".join(
                f"{frame.filename}:{frame.lineno} in {frame.name}"
                for frame in extract_tb(traceback)
            )
        return json.dumps(entry)


@contextmanager
def application_logging(stream: TextIO | None = None) -> Iterator[None]:
    """Configure logs for this application for the lifetime of the server."""
    level_name = getenv("APP_LOG_LEVEL", "INFO").strip().upper()
    level = logging.getLevelNamesMapping().get(level_name)
    if level is None:
        raise ValueError("APP_LOG_LEVEL must be a standard Python logging level.")

    logger = logging.getLogger("src")
    previous_level, previous_propagation = logger.level, logger.propagate
    handler = logging.StreamHandler(stream)
    handler.setFormatter(ApplicationLogFormatter())
    logger.setLevel(level)
    logger.propagate = False
    logger.addHandler(handler)
    try:
        yield
    finally:
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagation
