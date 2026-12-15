"""FastAPI app factory. `uvicorn pmi_hub.api.app:app --factory` (what `make dev` runs)."""

from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from ..context import Context, get_context
from . import admin_config, auth, devices, recordings, web
from .templating import WEB

log = logging.getLogger(__name__)
GSI = "https://accounts.google.com/gsi/"
mimetypes.add_type("application/manifest+json", ".webmanifest")

CSP = (f"default-src 'self'; script-src 'self' {GSI}client; frame-src {GSI}; connect-src 'self' {GSI}; "
       f"style-src 'self' 'unsafe-inline' {GSI}style; img-src 'self' data:; media-src 'self' blob:; "
       "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def app(ctx: Context | None = None) -> FastAPI:
    ctx = ctx or get_context()
    settings = ctx.settings

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        workers = None
        if settings.run_workers:
            from ..jobs.worker import Workers

            try:
                ctx.storage().ensure_inbox_folders([r.name for r in ctx.event.rooms])
            except Exception:  # noqa: BLE001 - storage not configured yet: the board says so
                log.exception("storage not ready")
            workers = Workers(ctx)
            workers.start()
            log.info("workers started (io, asr, llm, inbox watcher)")
        yield
        if workers:
            workers.shutdown()

    application = FastAPI(title="PMI Transcribe hub", lifespan=lifespan, docs_url=None, redoc_url=None,
                          openapi_url=None)
    application.add_middleware(
        SessionMiddleware, secret_key=settings.resolved_secret_key(), session_cookie="pmi_hub",
        same_site="lax", https_only=settings.base_url.startswith("https"), max_age=12 * 3600,
    )

    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Permissions-Policy", "microphone=(self), camera=()")
        resp.headers.setdefault("Content-Security-Policy", CSP)
        return resp

    @application.exception_handler(auth.LoginRequired)
    async def _login_required(request: Request, _exc: auth.LoginRequired):
        if request.headers.get("hx-request"):
            return JSONResponse({"detail": "login required"}, status_code=401, headers={"HX-Redirect": "/login"})
        return RedirectResponse("/login", status_code=303)

    @application.get("/healthz")
    def healthz():
        return {"ok": True}

    application.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")
    application.include_router(auth.router)
    application.include_router(devices.router)
    application.include_router(recordings.router)
    application.include_router(web.router)
    application.include_router(admin_config.router)
    return application
