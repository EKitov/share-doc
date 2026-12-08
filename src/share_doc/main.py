"""FastAPI application entry point."""

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from share_doc.api.auth import router as auth_router
from share_doc.api.collaboration import router as collaboration_router
from share_doc.api.documents import router as documents_router
from share_doc.api.notifications import router as notifications_router
from share_doc.api.pages import router as pages_router
from share_doc.core.logging import setup_logging

setup_logging()
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance.

    Returns:
        Configured FastAPI application.
    """
    application = FastAPI(
        title="ShareDoc",
        description="Веб-приложение для совместной работы над документами",
        version="0.1.0",
    )

    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    application.include_router(auth_router)
    application.include_router(collaboration_router)
    application.include_router(documents_router)
    application.include_router(notifications_router)
    application.include_router(pages_router)

    logger.info("ShareDoc FastAPI application initialized.")
    return application


app = create_app()
