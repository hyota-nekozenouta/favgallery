"""Stay-signed-in cookie layered on top of the HTTP Basic auth.

Once a request passes Basic auth, the auth middleware (server.py) hands the
browser a signed cookie. While that cookie is valid, requests pass without an
Authorization header, so the Basic dialog appears once per device instead of
every time the browser forgets the credentials (iPhone home-screen PWA etc).

Design (standard library only):

- Token = ``v1.<issued_at>.<expires_at>.<HMAC-SHA256>``. It holds no password
  and nothing the password can be recovered from - only two timestamps and a
  MAC over them.
- The MAC key is derived from FAVGALLERY_SESSION_SECRET *and* the Basic
  user/password, so changing the password or rotating the secret invalidates
  every outstanding cookie on every device.
- No secret (or one shorter than MIN_SECRET_LENGTH) disables the cookie
  entirely: every request needs Basic auth exactly as before (fail safe).
- 400-day lifetime, rolling: re-signed at most about once a day, and only on
  HTML / JSON responses so cached static assets and media never carry a
  Set-Cookie.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import logging
import os
import time

from starlette.requests import Request
from starlette.responses import Response

SESSION_SECRET_ENV = "FAVGALLERY_SESSION_SECRET"
TOKEN_VERSION = "v1"

#: 400 days - also the ceiling Chrome enforces on any cookie lifetime.
MAX_AGE_SECONDS = 400 * 24 * 60 * 60
#: Re-sign once the token is a day old (remaining < 399 days).
REFRESH_AFTER_SECONDS = 24 * 60 * 60
#: Shorter secrets are refused (cookie stays off) - token_urlsafe(48) is 64 chars.
MIN_SECRET_LENGTH = 32
#: Tolerated future skew of issued_at (single server, so this is just slack).
CLOCK_SKEW_SECONDS = 300

#: ``__Host-`` = Secure + Path=/ + no Domain, enforced by the browser, so no
#: sibling subdomain can plant or shadow the cookie. Plain-http loopback (local
#: dev) cannot use the prefix and gets the unprefixed name instead.
COOKIE_NAME_SECURE = "__Host-favgallery_session"
COOKIE_NAME_PLAIN = "favgallery_session"

LOGOUT_PATH = "/api/logout"

_KEY_CONTEXT = b"favgallery-session-key/v1"
_MAX_TOKEN_LENGTH = 200
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_REFRESHABLE_CONTENT_TYPES = frozenset({"text/html", "application/json"})

logger = logging.getLogger(__name__)


def now() -> int:
    """Current Unix time. Tests monkeypatch this instead of sleeping."""
    return int(time.time())


def _length_prefixed(value: str) -> bytes:
    raw = value.encode("utf-8")
    return len(raw).to_bytes(4, "big") + raw


def derive_key(secret: str, user: str, password: str) -> bytes:
    """MAC key bound to the secret and the current Basic credentials."""
    message = _KEY_CONTEXT + _length_prefixed(user) + _length_prefixed(password)
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()


@functools.cache
def _warn_short_secret_once() -> None:
    # Never log the value (or its length) - only that it was refused.
    logger.warning(
        "%s is shorter than %d characters; the stay-signed-in cookie is disabled "
        "and every request needs Basic auth",
        SESSION_SECRET_ENV,
        MIN_SECRET_LENGTH,
    )


def key_from_env(user: str, password: str) -> bytes | None:
    """Derived MAC key, or None when the cookie mechanism is off."""
    secret = os.environ.get(SESSION_SECRET_ENV, "")
    if not secret.strip():
        return None
    if len(secret) < MIN_SECRET_LENGTH:
        _warn_short_secret_once()
        return None
    return derive_key(secret, user, password)


def _sign(key: bytes, payload: str) -> str:
    digest = hmac.new(key, payload.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def issue_token(key: bytes, issued_at: int) -> str:
    payload = f"{TOKEN_VERSION}.{issued_at}.{issued_at + MAX_AGE_SECONDS}"
    return f"{payload}.{_sign(key, payload)}"


def _parse_timestamp(text: str) -> int | None:
    if not text or len(text) > 12 or not (text.isascii() and text.isdigit()):
        return None
    return int(text)


def verify_token(token: str, key: bytes, current: int) -> int | None:
    """Return the token's issued_at when it is authentic and live, else None.

    Tampered, foreign-key, expired, future-dated and other-version tokens all
    come back as None; the caller turns that into the ordinary 401.
    """
    if not token or len(token) > _MAX_TOKEN_LENGTH or not token.isascii():
        return None
    payload, sep, signature = token.rpartition(".")
    if not sep or not hmac.compare_digest(signature, _sign(key, payload)):
        return None
    parts = payload.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        return None
    issued_at = _parse_timestamp(parts[1])
    expires_at = _parse_timestamp(parts[2])
    if issued_at is None or expires_at is None:
        return None
    if expires_at <= current or issued_at > current + CLOCK_SKEW_SECONDS:
        return None
    if expires_at - issued_at > MAX_AGE_SECONDS:
        return None
    return issued_at


def is_secure_request(request: Request) -> bool:
    """Whether the browser reached us over HTTPS (so the cookie gets Secure).

    Production runs behind Railway's proxy and uvicorn does not trust its
    X-Forwarded-Proto by default (forwarded_allow_ips=127.0.0.1), so the scheme
    alone is not enough. Errs on the safe side: only plain http to a loopback
    host (local dev) is treated as insecure; anything else gets Secure.
    """
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    if forwarded.split(",")[0].strip().lower() == "https":
        return True
    return (request.url.hostname or "").lower() not in _LOOPBACK_HOSTS


def cookie_name(secure: bool) -> str:
    return COOKIE_NAME_SECURE if secure else COOKIE_NAME_PLAIN


def read_session(request: Request, key: bytes, current: int) -> int | None:
    """issued_at of a valid session cookie on this request, else None."""
    token = request.cookies.get(cookie_name(is_secure_request(request)), "")
    return verify_token(token, key, current)


def should_issue(request: Request, response: Response, issued_at: int | None, current: int) -> bool:
    """Attach a (fresh) cookie to this response?

    Needed when the request came in on Basic (no valid cookie yet) or the
    cookie is a day old. Only on 2xx HTML / JSON outside /static, so the
    long-cached assets and image / video responses never carry Set-Cookie.
    """
    if issued_at is not None and current - issued_at < REFRESH_AFTER_SECONDS:
        return False
    if request.url.path.startswith("/static/"):
        return False
    if not 200 <= response.status_code < 300:
        return False
    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    return content_type in _REFRESHABLE_CONTENT_TYPES


def set_session_cookie(response: Response, request: Request, key: bytes, current: int) -> None:
    secure = is_secure_request(request)
    response.set_cookie(
        cookie_name(secure),
        issue_token(key, current),
        max_age=MAX_AGE_SECONDS,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )


def is_logout(request: Request) -> bool:
    return request.method == "POST" and request.url.path == LOGOUT_PATH


def logout_response(request: Request) -> Response:
    """204 that deletes the cookie. Basic credentials the browser still holds
    for this tab / session are out of reach of the server."""
    secure = is_secure_request(request)
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        cookie_name(secure), path="/", secure=secure, httponly=True, samesite="lax"
    )
    return response


def is_cross_site_write(request: Request) -> bool:
    """A state-changing request the browser itself marks as cross-site.

    SameSite=Lax keeps the cookie off cross-site POSTs, but not off requests
    from sibling subdomains (same-site), and cached Basic credentials are not
    covered by SameSite at all. Sec-Fetch-Site is set by the browser and
    cannot be forged by page script; clients that do not send it (curl,
    scripts, very old browsers) are not affected.
    """
    if request.method in _SAFE_METHODS:
        return False
    return request.headers.get("sec-fetch-site", "").lower() in ("cross-site", "same-site")


def forbidden() -> Response:
    return Response(content="Forbidden", status_code=403)
