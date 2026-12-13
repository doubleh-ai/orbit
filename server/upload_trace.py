"""Correlate file processing phases with the reverse proxy's opaque request ID."""

import logging
import re
from contextvars import ContextVar


request_id: ContextVar[str] = ContextVar("upload_request_id", default="")
logger = logging.getLogger("uvicorn.error.upload")


def valid_id(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{32}", value))


def mark(phase: str) -> None:
    if trace := request_id.get():
        logger.info("orbit_upload request_id=%s phase=%s", trace, phase)
