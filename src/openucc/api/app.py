from fastapi import FastAPI

from openucc.api.routers import debtors, filings, health, jurisdictions, search, secured_parties


def create_app() -> FastAPI:
    app = FastAPI(
        title="OpenUCC",
        description="Open source UCC filing aggregator API",
        version="0.1.0",
    )

    app.include_router(health.router, prefix="/api/v1")
    app.include_router(filings.router, prefix="/api/v1")
    app.include_router(debtors.router, prefix="/api/v1")
    app.include_router(secured_parties.router, prefix="/api/v1")
    app.include_router(search.router, prefix="/api/v1")
    app.include_router(jurisdictions.router, prefix="/api/v1")

    return app
