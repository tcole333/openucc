from collections.abc import Callable

from fastapi import Request
from fastapi.responses import JSONResponse

from openucc.api_keys import ApiKeyAuthError, authenticate_api_key, record_api_usage
from openucc.config import settings
from openucc.db.engine import async_session

PUBLIC_API_PATHS = {"/api/v1/health"}


def _should_require_api_key(path: str) -> bool:
    return settings.api_require_keys and path.startswith("/api/v1") and path not in PUBLIC_API_PATHS


def install_api_key_middleware(app) -> None:
    @app.middleware("http")
    async def api_key_middleware(request: Request, call_next: Callable):
        path = request.url.path
        if not _should_require_api_key(path):
            return await call_next(request)

        session_factory = getattr(request.app.state, "async_session_factory", async_session)

        try:
            async with session_factory() as session:
                api_key = await authenticate_api_key(session, request.headers.get("X-API-Key", ""))
                request.state.api_key_id = api_key.id
                request.state.api_key_prefix = api_key.display_prefix
        except ApiKeyAuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

        route_pattern = path
        try:
            response = await call_next(request)
        except Exception:
            route = request.scope.get("route")
            if route is not None:
                route_pattern = getattr(route, "path", path) or path
            async with session_factory() as session:
                await record_api_usage(
                    session,
                    api_key_id=request.state.api_key_id,
                    route_pattern=route_pattern,
                    method=request.method,
                    status_code=500,
                )
                await session.commit()
            raise

        route = request.scope.get("route")
        if route is not None:
            route_pattern = getattr(route, "path", path) or path

        async with session_factory() as session:
            await record_api_usage(
                session,
                api_key_id=request.state.api_key_id,
                route_pattern=route_pattern,
                method=request.method,
                status_code=response.status_code,
            )
            await session.commit()

        return response
