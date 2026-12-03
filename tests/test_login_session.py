"""「ログインの維持」: Basic 認証の上に重ねた署名つき cookie の試験.

favgallery.login_session と server.py の認証ミドルウェアを通しで確かめる。
時刻は login_session.now を差し替えて進める (sleep しない)。値はすべて試験用。
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from favgallery import login_session
from favgallery.server import create_app

USER = "tester"
PASSWORD = "test-only-password"
SECRET = "test-only-session-secret-0123456789abcdef"
OTHER_SECRET = "another-test-only-session-secret-0123456789"
T0 = 1_800_000_000
DAY = 24 * 60 * 60
MAX_AGE = login_session.MAX_AGE_SECONDS
PLAIN = login_session.COOKIE_NAME_PLAIN
SECURE = login_session.COOKIE_NAME_SECURE
LOCAL = "http://127.0.0.1"


def _basic(user: str = USER, password: str = PASSWORD) -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _cookie(token: str, name: str = PLAIN) -> dict[str, str]:
    return {"Cookie": f"{name}={token}"}


def _set_cookies(r: httpx.Response) -> list[str]:
    return r.headers.get_list("set-cookie")


def _token_from(r: httpx.Response, name: str = PLAIN) -> str:
    for header in _set_cookies(r):
        key, _, value = header.split(";", 1)[0].partition("=")
        if key == name:
            return value
    raise AssertionError(f"no Set-Cookie for {name}: {_set_cookies(r)}")


def _attrs(header: str) -> set[str]:
    return {part.strip().lower() for part in header.split(";")[1:]}


def _assert_challenge(r: httpx.Response) -> None:
    """The unchanged Basic challenge (same as before this feature)."""
    assert r.status_code == 401
    assert r.text == "Unauthorized"
    assert r.headers["WWW-Authenticate"] == 'Basic realm="FavGallery"'
    assert _set_cookies(r) == []


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    current = {"t": T0}
    monkeypatch.setattr(login_session, "now", lambda: current["t"])
    return current


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch, clock: dict[str, int]) -> pytest.MonkeyPatch:
    for name in ("ARCHIVE_USER", "ARCHIVE_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FAVGALLERY_USER", USER)
    monkeypatch.setenv("FAVGALLERY_PASSWORD", PASSWORD)
    monkeypatch.setenv(login_session.SESSION_SECRET_ENV, SECRET)
    return monkeypatch


@pytest.fixture
def app(auth_env: pytest.MonkeyPatch, fake_library: Path) -> FastAPI:
    return create_app(library_root=fake_library, scan_in_background=False)


def _client(app: FastAPI, base_url: str = LOCAL) -> TestClient:
    return TestClient(app, base_url=base_url, raise_server_exceptions=False)


def _login(app: FastAPI, base_url: str = LOCAL, name: str = PLAIN) -> str:
    """Pass Basic once and return the cookie token the server handed out."""
    r = _client(app, base_url).get("/", headers=_basic())
    assert r.status_code == 200
    return _token_from(r, name)


# --- 401 / 発行 / 印だけで通る ----------------------------------------------


@pytest.mark.integration
def test_no_cookie_and_no_basic_gets_the_unchanged_challenge(app: FastAPI) -> None:
    _assert_challenge(_client(app).get("/"))


@pytest.mark.integration
def test_basic_login_sets_cookie_with_expected_attributes(app: FastAPI) -> None:
    r = _client(app).get("/", headers=_basic())
    assert r.status_code == 200
    [header] = _set_cookies(r)
    assert header.startswith(f"{PLAIN}=")
    attrs = _attrs(header)
    assert "httponly" in attrs
    assert "path=/" in attrs
    assert "samesite=lax" in attrs
    assert f"max-age={400 * DAY}" in attrs
    # plain http on loopback (local dev): no Secure, so the cookie still works
    assert "secure" not in attrs
    assert not any(a.startswith("domain=") for a in attrs)


@pytest.mark.integration
def test_cookie_alone_passes_without_authorization(app: FastAPI) -> None:
    token = _login(app)
    c = _client(app)
    for path in ("/", "/api/library"):
        r = c.get(path, headers=_cookie(token))
        assert r.status_code == 200, path
        # fresh cookie: no re-issue (keeps Set-Cookie off ordinary responses)
        assert _set_cookies(r) == []


@pytest.mark.integration
def test_basic_with_a_fresh_cookie_does_not_reissue(app: FastAPI) -> None:
    token = _login(app)
    r = _client(app).get("/", headers={**_basic(), **_cookie(token)})
    assert r.status_code == 200
    assert _set_cookies(r) == []


@pytest.mark.integration
def test_cookie_holds_no_password(app: FastAPI) -> None:
    r = _client(app).get("/", headers=_basic())
    [header] = _set_cookies(r)
    pair_b64 = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
    pass_b64 = base64.b64encode(PASSWORD.encode()).decode().rstrip("=")
    for needle in (PASSWORD, pair_b64, pass_b64, USER, SECRET):
        assert needle not in header
    version, issued, expires, signature = _token_from(r).split(".")
    assert (version, issued, expires) == ("v1", str(T0), str(T0 + MAX_AGE))
    assert len(signature) == 43  # base64url(HMAC-SHA256) without padding


# --- 失敗する印は今までと同じ 401 --------------------------------------------


@pytest.mark.integration
def test_tampered_cookies_fall_back_to_the_challenge(app: FastAPI) -> None:
    token = _login(app)
    version, issued, expires, signature = token.split(".")
    flipped = signature[:-1] + ("A" if signature[-1] != "A" else "B")
    forged = [
        f"{version}.{issued}.{expires}.{flipped}",
        f"{version}.{issued}.{int(expires) + DAY}.{signature}",
        f"{version}.{int(issued) + 1}.{expires}.{signature}",
        f"{version}.{issued}.{expires}",
        f"{token}.extra",
        "garbage",
    ]
    c = _client(app)
    for value in forged:
        _assert_challenge(c.get("/", headers=_cookie(value)))


@pytest.mark.integration
def test_expired_cookie_gets_the_challenge(app: FastAPI, clock: dict[str, int]) -> None:
    token = _login(app)
    clock["t"] = T0 + MAX_AGE - 1
    assert _client(app).get("/", headers=_cookie(token)).status_code == 200
    clock["t"] = T0 + MAX_AGE
    _assert_challenge(_client(app).get("/", headers=_cookie(token)))


@pytest.mark.integration
def test_cookie_from_another_secret_gets_the_challenge(app: FastAPI) -> None:
    foreign = login_session.issue_token(login_session.derive_key(OTHER_SECRET, USER, PASSWORD), T0)
    _assert_challenge(_client(app).get("/", headers=_cookie(foreign)))


@pytest.mark.integration
def test_rotating_the_secret_invalidates_issued_cookies(
    app: FastAPI, auth_env: pytest.MonkeyPatch
) -> None:
    token = _login(app)
    auth_env.setenv(login_session.SESSION_SECRET_ENV, OTHER_SECRET)
    _assert_challenge(_client(app).get("/", headers=_cookie(token)))


@pytest.mark.integration
def test_changing_the_password_invalidates_issued_cookies(
    app: FastAPI, auth_env: pytest.MonkeyPatch
) -> None:
    token = _login(app)
    auth_env.setenv("FAVGALLERY_PASSWORD", "test-only-new-password")
    _assert_challenge(_client(app).get("/", headers=_cookie(token)))
    r = _client(app).get("/", headers=_basic(password="test-only-new-password"))
    assert r.status_code == 200
    assert _token_from(r) != token


@pytest.mark.integration
def test_other_version_future_and_overlong_tokens_get_the_challenge(app: FastAPI) -> None:
    key = login_session.derive_key(SECRET, USER, PASSWORD)

    def signed(payload: str) -> str:
        return f"{payload}.{login_session._sign(key, payload)}"

    c = _client(app)
    for payload in (
        f"v0.{T0}.{T0 + MAX_AGE}",  # old / unknown version
        f"v2.{T0}.{T0 + MAX_AGE}",
        f"v1.{T0 + 3600}.{T0 + 3600 + MAX_AGE}",  # issued in the future
        f"v1.{T0}.{T0 + MAX_AGE + 1}",  # lifetime longer than allowed
    ):
        _assert_challenge(c.get("/", headers=_cookie(signed(payload))))


@pytest.mark.unit
@pytest.mark.parametrize(
    "token",
    ["", "v1", "v1.1.2.3.4", "v1.x.y.zzz", "v1.²³.1.sig", "v1." + "9" * 300, "v1.1.2.ü"],
)
def test_verify_token_rejects_malformed_values(token: str) -> None:
    key = login_session.derive_key(SECRET, USER, PASSWORD)
    assert login_session.verify_token(token, key, T0) is None


@pytest.mark.integration
def test_non_ascii_basic_credentials_get_401_not_500(app: FastAPI) -> None:
    raw = base64.b64encode("ユーザー:パスワード".encode()).decode()
    _assert_challenge(_client(app).get("/", headers={"Authorization": f"Basic {raw}"}))


# --- 鍵が無い・短い / 認証そのものが無い -------------------------------------


@pytest.mark.integration
def test_without_secret_no_cookie_is_issued_or_accepted(
    app: FastAPI, auth_env: pytest.MonkeyPatch
) -> None:
    auth_env.delenv(login_session.SESSION_SECRET_ENV)
    r = _client(app).get("/", headers=_basic())
    assert r.status_code == 200
    assert _set_cookies(r) == []
    minted = login_session.issue_token(login_session.derive_key("", USER, PASSWORD), T0)
    _assert_challenge(_client(app).get("/", headers=_cookie(minted)))


@pytest.mark.integration
def test_short_secret_disables_the_cookie_and_warns_without_the_value(
    app: FastAPI, auth_env: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    short = "s" * (login_session.MIN_SECRET_LENGTH - 1)
    auth_env.setenv(login_session.SESSION_SECRET_ENV, short)
    login_session._warn_short_secret_once.cache_clear()
    with caplog.at_level(logging.WARNING, logger="favgallery.login_session"):
        r = _client(app).get("/", headers=_basic())
    assert r.status_code == 200
    assert _set_cookies(r) == []
    assert login_session.SESSION_SECRET_ENV in caplog.text
    assert short not in caplog.text
    # exactly the minimum length is accepted
    auth_env.setenv(login_session.SESSION_SECRET_ENV, "s" * login_session.MIN_SECRET_LENGTH)
    assert _set_cookies(_client(app).get("/", headers=_basic())) != []


@pytest.mark.integration
def test_auth_disabled_never_touches_cookies(
    auth_env: pytest.MonkeyPatch, fake_library: Path
) -> None:
    auth_env.delenv("FAVGALLERY_USER")
    auth_env.delenv("FAVGALLERY_PASSWORD")
    c = _client(create_app(library_root=fake_library, scan_in_background=False))
    r = c.get("/")
    assert r.status_code == 200
    assert _set_cookies(r) == []
    assert _set_cookies(c.post("/api/logout")) == []


# --- 延ばし方 ---------------------------------------------------------------


@pytest.mark.integration
def test_cookie_is_resigned_once_it_is_a_day_old(app: FastAPI, clock: dict[str, int]) -> None:
    token = _login(app)
    clock["t"] = T0 + DAY - 1
    r = _client(app).get("/", headers=_cookie(token))
    assert r.status_code == 200
    assert _set_cookies(r) == []

    clock["t"] = T0 + DAY
    r = _client(app).get("/", headers=_cookie(token))
    assert r.status_code == 200
    renewed = _token_from(r)
    assert renewed.split(".")[1:3] == [str(T0 + DAY), str(T0 + DAY + MAX_AGE)]

    # the renewed cookie outlives the original one (rolling 400 days)
    clock["t"] = T0 + MAX_AGE + 1
    _assert_challenge(_client(app).get("/", headers=_cookie(token)))
    assert _client(app).get("/", headers=_cookie(renewed)).status_code == 200


@pytest.mark.integration
def test_static_assets_and_media_never_carry_set_cookie(app: FastAPI) -> None:
    c = _client(app)
    for path in ("/static/style.css", "/static/lib/main.js", "/media/alice/1001_1.jpg"):
        r = c.get(path, headers=_basic())
        assert r.status_code == 200, path
        assert _set_cookies(r) == [], path


@pytest.mark.integration
def test_refresh_waits_for_an_html_or_json_response(app: FastAPI, clock: dict[str, int]) -> None:
    token = _login(app)
    clock["t"] = T0 + 2 * DAY
    c = _client(app)
    assert _set_cookies(c.get("/static/style.css", headers=_cookie(token))) == []
    assert _set_cookies(c.get("/api/library", headers=_cookie(token))) != []


# --- ログアウト -------------------------------------------------------------


@pytest.mark.integration
def test_logout_deletes_the_cookie(app: FastAPI) -> None:
    c = _client(app)
    assert c.get("/", headers=_basic()).status_code == 200
    assert c.get("/").status_code == 200  # the client's jar now carries the cookie

    r = c.post("/api/logout")
    assert r.status_code == 204
    assert r.headers["Cache-Control"] == "no-store"
    [header] = _set_cookies(r)
    assert header.startswith(f"{PLAIN}=")
    assert "max-age=0" in _attrs(header)

    _assert_challenge(c.get("/"))


@pytest.mark.integration
def test_logout_requires_authentication(app: FastAPI) -> None:
    _assert_challenge(_client(app).post("/api/logout"))


# --- HTTPS / Secure ---------------------------------------------------------


@pytest.mark.integration
def test_https_gets_a_secure_host_prefixed_cookie(app: FastAPI) -> None:
    base = "https://favgallery.test"
    r = _client(app, base).get("/", headers=_basic())
    [header] = _set_cookies(r)
    assert header.startswith(f"{SECURE}=")
    attrs = _attrs(header)
    assert {"secure", "httponly", "path=/", "samesite=lax"} <= attrs
    assert not any(a.startswith("domain=") for a in attrs)

    token = _token_from(r, SECURE)
    assert _client(app, base).get("/", headers=_cookie(token, SECURE)).status_code == 200
    # the unprefixed name is not honoured over HTTPS
    _assert_challenge(_client(app, base).get("/", headers=_cookie(token, PLAIN)))


@pytest.mark.integration
def test_forwarded_https_behind_the_proxy_gets_secure(app: FastAPI) -> None:
    r = _client(app, "http://favgallery.test").get(
        "/", headers={**_basic(), "X-Forwarded-Proto": "https"}
    )
    [header] = _set_cookies(r)
    assert header.startswith(f"{SECURE}=")
    assert "secure" in _attrs(header)


@pytest.mark.integration
def test_plain_http_off_loopback_still_marks_secure(app: FastAPI) -> None:
    """Without proxy info, only loopback counts as insecure (safe side)."""
    r = _client(app, "http://192.168.0.10:8000").get("/", headers=_basic())
    [header] = _set_cookies(r)
    assert "secure" in _attrs(header)


# --- cross-site の書き込み ---------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_cross_site_writes_are_refused(app: FastAPI, site: str) -> None:
    token = _login(app)
    c = _client(app)
    for path in ("/api/client-log", "/api/logout"):
        r = c.post(path, headers={**_cookie(token), "Sec-Fetch-Site": site})
        assert r.status_code == 403, path
        assert r.text == "Forbidden"
        assert _set_cookies(r) == []
    # Basic credentials do not get around it either
    r = c.post("/api/client-log", headers={**_basic(), "Sec-Fetch-Site": site})
    assert r.status_code == 403
    # navigation-style reads stay allowed
    r = c.get("/", headers={**_cookie(token), "Sec-Fetch-Site": site})
    assert r.status_code == 200


@pytest.mark.integration
@pytest.mark.parametrize("site", ["same-origin", "none", None])
def test_same_origin_and_non_browser_writes_pass(app: FastAPI, site: str | None) -> None:
    token = _login(app)
    headers = _cookie(token)
    if site is not None:
        headers["Sec-Fetch-Site"] = site
    r = _client(app).post("/api/client-log", headers=headers, content=b"{}")
    assert r.status_code == 204
