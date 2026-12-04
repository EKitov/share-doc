"""Logging configuration for the application."""

import logging
import sys

from share_doc.core.config import settings


def setup_logging() -> None:
    """Configure root logger with a standardized format."""
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )