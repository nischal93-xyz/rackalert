"""FastAPI application factory."""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from .context import AppContext

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_EXEMPT = {"/api/auth/login", "/api/auth/signup"}


def create_app(settings: Settings | None = None, ctx: AppContext | None = None) -> FastAPI:
    settings = settings or get_settings()
    ctx = ctx or AppContext.build(settings)
    ctx.db.create_all()
    if "runtime" not in ctx.extras:
        from .runtime import AlarmRuntime

        ctx.extras["runtime"] = AlarmRuntime(settings, ctx.db)
    if "oncall" not in ctx.extras:
        from .oncall import Dispatcher, OnCallService

        ctx.extras["oncall"] = OnCallService(
            settings, ctx.db, ctx.extras["runtime"], Dispatcher(settings, ctx.db)
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runtime = ctx.extras.get("runtime")
        if runtime is not None:
            await runtime.start()
        try:
            yield
        finally:
            if runtime is not None:
                await runtime.stop()

    app = FastAPI(title="RackAlert API", version="0.1.0", lifespan=lifespan)
    app.state.ctx = ctx

    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):
        if (
            request.method in UNSAFE
            and request.url.path.startswith("/api/")
            and request.url.path not in CSRF_EXEMPT
            and settings.session_cookie in request.cookies
        ):
            cookie = request.cookies.get(settings.csrf_cookie, "")
            header = request.headers.get("x-csrf-token", "")
            if not cookie or not hmac.compare_digest(cookie, header):
                return JSONResponse(
                    {"detail": {"code": "csrf_failed", "message": "CSRF token missing or invalid"}},
                    status_code=403,
                )
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    from .api import alarms, audit_routes, auth, oncall, sim, stream

    app.include_router(auth.router)
    app.include_router(audit_routes.router)
    app.include_router(alarms.router)
    app.include_router(sim.router)
    app.include_router(stream.router)
    app.include_router(oncall.router)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    return app
