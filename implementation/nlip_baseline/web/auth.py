"""Sign-in for the demo app (eng R2): Authlib's OpenID Connect client.

Authorization code flow with PKCE (S256); state and nonce checked; the ID token
is verified against the provider's published keys (issuer, audience, expiry).
Session cookie HttpOnly, SameSite=Lax, Secure off localhost. State-changing
requests need a same-origin Origin header. Secrets come from the environment.
Google in the demo; a local OIDC provider (oidc-provider-mock) for tests and
offline runs, through the same code path (R9). Benchmark runs have no sign-in.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import PlainTextResponse

GOOGLE_ISSUER = "https://accounts.google.com"
_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuthSettings:
    provider: str  # "google" or "dev"
    issuer: str
    client_id: str
    client_secret: str
    session_secret: str
    base_url: str

    def __post_init__(self):
        if self.provider not in ("google", "dev"):
            raise ValueError("provider must be google or dev")
        # D9: the dev login can't pass as Google.
        if self.provider == "google" and self.issuer.rstrip("/") != GOOGLE_ISSUER:
            raise ValueError(f"the google provider must use {GOOGLE_ISSUER}")
        if len(self.session_secret) < 32:
            raise ValueError("session secret must be at least 32 characters")

    @property
    def provider_label(self):
        return "Google" if self.provider == "google" else "dev"

    @property
    def origin(self):
        parts = urlsplit(self.base_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def secure_cookies(self):
        return urlsplit(self.base_url).hostname not in ("localhost", "127.0.0.1")


def settings_from_env():
    names = {
        "provider": "SIFT_OIDC_PROVIDER",
        "issuer": "SIFT_OIDC_ISSUER",
        "client_id": "SIFT_OIDC_CLIENT_ID",
        "client_secret": "SIFT_OIDC_CLIENT_SECRET",
        "session_secret": "SIFT_SESSION_SECRET",
        "base_url": "SIFT_BASE_URL",
    }
    missing = [env for env in names.values() if not os.environ.get(env)]
    if missing:
        raise ValueError("missing environment variables: " + ", ".join(missing))
    return AuthSettings(**{field: os.environ[env] for field, env in names.items()})


class SameOriginMiddleware(BaseHTTPMiddleware):
    """Refuse state-changing requests without this app's Origin (CSRF defense,
    alongside SameSite=Lax cookies)."""

    def __init__(self, app, origin):
        super().__init__(app)
        self.origin = origin

    async def dispatch(self, request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.headers.get("origin") != self.origin:
                return PlainTextResponse(
                    "cross-origin request refused", status_code=403
                )
        return await call_next(request)


def install(app, settings: AuthSettings):
    """Add sign-in routes and middleware; returns a dependency-free user lookup."""
    oauth = OAuth()
    oauth.register(
        "idp",
        client_id=settings.client_id,
        client_secret=settings.client_secret,
        server_metadata_url=settings.issuer.rstrip("/")
        + "/.well-known/openid-configuration",
        client_kwargs={
            "scope": "openid email profile",
            "code_challenge_method": "S256",
        },
    )
    router = APIRouter()

    @router.get("/login")
    async def login(request: Request):
        return await oauth.idp.authorize_redirect(
            request, settings.base_url + "/auth/callback"
        )

    @router.get("/auth/callback")
    async def callback(request: Request):
        if request.query_params.get("error"):
            reason = (
                "cancelled"
                if request.query_params["error"] == "access_denied"
                else "failed"
            )
            return RedirectResponse(f"/signin?error={reason}", status_code=303)
        try:
            token = await oauth.idp.authorize_access_token(request)
            claims = token["userinfo"]
        except Exception as exc:  # state, exchange, signature, iss/aud/exp/nonce
            _logger.info("sign-in rejected: %s", type(exc).__name__)
            return RedirectResponse("/signin?error=failed", status_code=303)
        request.session.clear()  # no pre-login session data survives
        request.session["user"] = {
            "sub": claims["sub"],
            "email": claims.get("email") or claims["sub"],
            "provider": settings.provider,
        }
        return RedirectResponse("/", status_code=303)

    @router.post("/signout")
    async def signout(request: Request):
        request.session.clear()
        return RedirectResponse("/signin", status_code=303)

    app.include_router(router)
    # Starlette runs the last-added middleware first: Origin check, then session.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie="sift_session",
        max_age=8 * 3600,
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    app.add_middleware(SameOriginMiddleware, origin=settings.origin)


def current_user(request: Request):
    return request.session.get("user")
