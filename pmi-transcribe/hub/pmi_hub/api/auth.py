"""People log in with Google Sign-In (email allowlist in .env). Devices use per-room bearer tokens (devices.py).

Roles: admin > editor. Room operators have no login: their device token can only upload to its room.
A break-glass local admin password (HUB_ADMIN_PASSWORD) works until Google Sign-In is configured.
"""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ..context import get_context
from ..db.engine import audit
from .templating import templates

router = APIRouter()
ROLE_RANK = {"editor": 1, "admin": 2}


@dataclass(frozen=True)
class User:
    email: str
    role: str

    def can(self, role: str) -> bool:
        return ROLE_RANK.get(self.role, 0) >= ROLE_RANK[role]


def role_for(email: str) -> str | None:
    """Role from .env (fixed) or from people added on the admin page."""
    from ..db.engine import db_session
    from ..db.models import Person

    ctx = get_context()
    e = email.strip().lower()
    if e in ctx.settings.admins:
        return "admin"
    with db_session(ctx.db) as db:
        p = db.get(Person, e)
    if p is not None:
        return p.role
    if e in ctx.settings.editors:
        return "editor"
    return None


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        request.session["csrf"] = tok
    return tok


DEMO_VISITOR = "demo.visitor@example.org"


def current_user(request: Request) -> User | None:
    data = request.session.get("user")
    if not data:
        settings = get_context().settings
        if settings.open_demo:
            settings.check_open_demo()  # belt and braces: never open a hub with real engines
            return User(DEMO_VISITOR, "admin")
        return None
    # re-check the allowlist on every request: removing someone (admin page or .env) revokes access at once
    if data.get("local"):
        return User(data["email"], "admin") if get_context().settings.admin_password else None
    role = role_for(data["email"])
    return User(data["email"], role) if role else None


class LoginRequired(Exception):
    pass


def require(role: str):
    async def dep(request: Request) -> User:
        user = current_user(request)
        if user is None:
            raise LoginRequired()
        if not user.can(role):
            raise HTTPException(403, f"{role} role required")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            sent = request.headers.get("x-csrf-token")
            if not sent:
                form = await request.form()
                sent = str(form.get("csrf", ""))
            if not sent or not hmac.compare_digest(sent, request.session.get("csrf", "")):
                raise HTTPException(403, "CSRF check failed: reload the page")
        return user

    return Depends(dep)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, error: str = ""):
    s = get_context().settings
    if s.open_demo:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {
        "client_id": s.google_signin_client_id, "password_enabled": bool(s.admin_password),
        "error": error, "csrf": csrf_token(request), "user": current_user(request), "base_url": s.base_url,
    })


@router.post("/auth/google")
def google_callback(request: Request, credential: str = Form(...), g_csrf_token: str = Form("")):
    s = get_context().settings
    if not s.google_signin_client_id:
        raise HTTPException(400, "Google Sign-In is not configured")
    cookie = request.cookies.get("g_csrf_token", "")
    if not cookie or not hmac.compare_digest(cookie, g_csrf_token):
        raise HTTPException(400, "CSRF check failed")
    from google.auth.transport import requests as g_requests
    from google.oauth2 import id_token

    try:
        info = id_token.verify_oauth2_token(credential, g_requests.Request(), s.google_signin_client_id)
    except ValueError:
        return RedirectResponse("/login?error=Sign-in+failed", status_code=303)
    email = str(info.get("email", "")).lower()
    if not info.get("email_verified") or not role_for(email):
        audit(email or "unknown", "login.denied", details={"method": "google"}, engine=get_context().db)
        return RedirectResponse("/login?error=This+account+is+not+on+the+hub+allowlist", status_code=303)
    request.session.clear()
    request.session["user"] = {"email": email}
    audit(email, "login", details={"method": "google"}, engine=get_context().db)
    return RedirectResponse("/", status_code=303)


@router.post("/auth/password")
def password_login(request: Request, password: str = Form(...), csrf: str = Form("")):
    s = get_context().settings
    if not hmac.compare_digest(csrf, request.session.get("csrf", "")):
        raise HTTPException(403, "CSRF check failed: reload the page")
    if not s.admin_password or not hmac.compare_digest(password.encode(), s.admin_password.encode()):
        audit("local-admin", "login.denied", details={"method": "password"}, engine=get_context().db)
        return RedirectResponse("/login?error=Wrong+password", status_code=303)
    request.session.clear()
    request.session["user"] = {"email": "local-admin", "local": True}
    audit("local-admin", "login", details={"method": "password"}, engine=get_context().db)
    return RedirectResponse("/", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
