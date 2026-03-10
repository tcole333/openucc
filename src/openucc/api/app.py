from fastapi import FastAPI

from openucc.api.middleware import install_api_key_middleware
from openucc.api.routers import debtors, filings, health, jurisdictions, search, secured_parties
from openucc.config import settings
from openucc.db.engine import async_session
from openucc.logging import configure_logging


def create_app() -> FastAPI:
    configure_logging()
    docs_enabled = (
        settings.api_enable_docs
        if settings.api_enable_docs is not None
        else settings.app_env != "production"
    )
    app = FastAPI(
        title="OpenUCC",
        description="Open source UCC filing aggregator API",
        version="0.1.0",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.async_session_factory = async_session

    install_api_key_middleware(app)

    app.include_router(health.router, prefix="/api/v1")
    app.include_router(filings.router, prefix="/api/v1")
    app.include_router(debtors.router, prefix="/api/v1")
    app.include_router(secured_parties.router, prefix="/api/v1")
    app.include_router(search.router, prefix="/api/v1")
    app.include_router(jurisdictions.router, prefix="/api/v1")

    return app
