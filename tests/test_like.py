"""Tests for favgallery.like (X FavoriteTweet) and favgallery.save_one guards.

No network: X is replaced by an ``httpx.MockTransport`` so the tests pin how
like_tweet reads cookies.txt, what it sends, and how it maps X's answers.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from favgallery import like
from favgallery.save_one import save_tweet

_HEADER = "# Netscape HTTP Cookie File\n"


def _cookie_line(domain: str, name: str, value: str) -> str:
    return "\t".join([domain, "TRUE", "/", "TRUE", "9999999999", name, value]) + "\n"


@pytest.fixture
def cookies_file(tmp_path: Path) -> Path:
    path = tmp_path / "cookies.txt"
    path.write_text(
        _HEADER
        + _cookie_line(".x.com", "auth_token", "deadbeef")
        + _cookie_line(".x.com", "ct0", "csrf123")
        + _cookie_line(".example.com", "auth_token", "not-for-x"),
        encoding="utf-8",
    )
    return path


def _mock_x(monkeypatch: pytest.MonkeyPatch, handler) -> list[httpx.Request]:
    """Route like.py's httpx.Client through a MockTransport; return seen requests."""
    seen: list[httpx.Request] = []
    real_client = httpx.Client

    def _record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    transport = httpx.MockTransport(_record)
    monkeypatch.setattr(like.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    return seen


# --- cookie parsing ------------------------------------------------------------


@pytest.mark.unit
def test_read_cookies_keeps_only_x_auth_cookies(cookies_file: Path) -> None:
    assert like._read_cookies(cookies_file) == {"auth_token": "deadbeef", "ct0": "csrf123"}


@pytest.mark.unit
def test_read_cookies_missing_file_is_empty(tmp_path: Path) -> None:
    assert like._read_cookies(tmp_path / "nope.txt") == {}


# --- like_tweet guards (no request is made) --------------------------------------


@pytest.mark.unit
def test_like_tweet_requires_tweet_id(cookies_file: Path) -> None:
    result = like.like_tweet(cookies_file, "")
    assert (result.ok, result.status_code, result.message) == (False, 0, "tweet_id required")


@pytest.mark.unit
def test_like_tweet_requires_auth_cookies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _mock_x(monkeypatch, lambda _r: httpx.Response(200))
    result = like.like_tweet(tmp_path / "missing.txt", "123")
    assert result.ok is False
    assert result.status_code == 0
    assert "auth_token" in result.message
    assert seen == []


# --- like_tweet request + response mapping -------------------------------------


@pytest.mark.unit
def test_like_tweet_sends_csrf_and_tweet_id(
    cookies_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _mock_x(monkeypatch, lambda _r: httpx.Response(200, json={"data": {}}))
    result = like.like_tweet(cookies_file, "1234567890")
    assert result.ok is True
    assert result.status_code == 200
    (req,) = seen
    assert str(req.url) == like.FAVORITE_URL
    assert req.headers["x-csrf-token"] == "csrf123"
    # Exactly the two X auth cookies, nothing from other domains.
    assert req.headers["cookie"] == "auth_token=deadbeef; ct0=csrf123"
    assert json.loads(req.content)["variables"] == {"tweet_id": "1234567890"}


@pytest.mark.unit
def test_like_tweet_maps_403_to_cookie_hint(
    cookies_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_x(monkeypatch, lambda _r: httpx.Response(403, text="nope"))
    result = like.like_tweet(cookies_file, "1")
    assert (result.ok, result.status_code) == (False, 403)
    assert "cookies expired" in result.message


@pytest.mark.unit
def test_like_tweet_other_status_returns_truncated_body(
    cookies_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_x(monkeypatch, lambda _r: httpx.Response(500, text="x" * 500))
    result = like.like_tweet(cookies_file, "1")
    assert (result.ok, result.status_code) == (False, 500)
    assert result.message == "x" * 200


@pytest.mark.unit
def test_like_tweet_transport_error_is_reported_not_raised(
    cookies_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    _mock_x(monkeypatch, _fail)
    result = like.like_tweet(cookies_file, "1")
    assert (result.ok, result.status_code) == (False, 0)
    assert result.message.startswith("ConnectError")


# --- save_one guard ----------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(("author", "tweet_id"), [("", "1"), ("alice", "")])
def test_save_tweet_requires_author_and_tweet_id(
    tmp_path: Path, author: str, tweet_id: str
) -> None:
    result = save_tweet(tmp_path / "gallery-dl.json", author_name=author, tweet_id=tweet_id)
    assert (result.ok, result.return_code) == (False, -1)
    assert result.message == "author and tweet_id required"
