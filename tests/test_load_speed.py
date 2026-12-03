"""読み込みの速さの直しの試験 (2026-12-03 スマホ表示の速さ)。

- 媒体 (/thumb・/api/media・/media) は gzip しない。HTML / JS / JSON は今までどおり圧縮。
- SPA シェル (/) は no-cache のまま ETag を付け、変わっていなければ 304。
- index.html は import map の全モジュールを modulepreload で先に取り始める。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.testclient import TestClient
from PIL import Image

from favgallery.http_perf import MediaAwareGZipMiddleware, etag_matches, shell_etag
from favgallery.server import create_app

GZIP = {"Accept-Encoding": "gzip"}


@pytest.fixture
def client(fake_library: Path) -> TestClient:
    # 圧縮の最小サイズ (1024B) を超える、写真並みに粒のある JPEG に差し替える。
    # conftest の単色 320x240 は小さすぎて、gzip の対象かどうかを確かめられない。
    noisy = Image.effect_noise((480, 360), 64).convert("RGB")
    noisy.save(fake_library / "alice" / "1001_1.jpg", "JPEG", quality=90)
    app = create_app(library_root=fake_library, scan_in_background=False)
    return TestClient(app)


def _photo(client: TestClient) -> dict:
    items = client.get("/api/posts", params={"media_type": "photo"}).json()["items"]
    return next(p for p in items if p["thumb_url"].startswith("/thumb/alice/1001_1.jpg"))


# --- gzip ---------------------------------------------------------------


@pytest.mark.integration
def test_thumb_jpeg_is_not_gzipped(client: TestClient) -> None:
    p = _photo(client)
    r = client.get(p["thumb_url"], params={"size": 600}, headers=GZIP)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert len(r.content) > 1024  # 圧縮の最小サイズを超えている = 以前なら gzip されていた
    assert "content-encoding" not in r.headers
    # キャッシュの見出しはそのまま
    assert "immutable" in r.headers["cache-control"]
    assert r.headers["etag"]


@pytest.mark.integration
def test_media_file_is_not_gzipped_and_keeps_length(client: TestClient) -> None:
    r = client.get("/api/media/alice/1001_1.jpg", headers=GZIP)
    assert r.status_code == 200
    assert "content-encoding" not in r.headers
    assert int(r.headers["content-length"]) == len(r.content) > 1024


@pytest.mark.integration
def test_media_range_request_stays_plain_206(client: TestClient) -> None:
    r = client.get("/api/media/alice/1001_1.jpg", headers={**GZIP, "Range": "bytes=0-99"})
    assert r.status_code == 206
    assert "content-encoding" not in r.headers
    assert len(r.content) == 100


@pytest.mark.integration
def test_text_responses_are_still_gzipped(client: TestClient) -> None:
    for path in ("/", "/static/lib/posts.js", "/static/style.css"):
        r = client.get(path, headers=GZIP)
        assert r.status_code == 200, path
        assert r.headers.get("content-encoding") == "gzip", path


def test_media_aware_gzip_skips_only_media_prefixes() -> None:
    app = FastAPI()
    app.add_middleware(MediaAwareGZipMiddleware, minimum_size=1024)
    blob = b"x" * 4096  # よく縮む中身でも、媒体の道なら圧縮しない

    @app.get("/thumb/{rel:path}")
    def thumb(rel: str) -> Response:
        return Response(blob, media_type="image/jpeg")

    @app.get("/media/{rel:path}")
    def media(rel: str) -> Response:
        return Response(blob, media_type="video/mp4")

    @app.get("/api/posts")
    def posts() -> JSONResponse:
        return JSONResponse({"items": ["x" * 4096]})

    c = TestClient(app)
    assert "content-encoding" not in c.get("/thumb/a.jpg", headers=GZIP).headers
    assert "content-encoding" not in c.get("/media/a.mp4", headers=GZIP).headers
    r = c.get("/api/posts", headers=GZIP)
    assert r.headers.get("content-encoding") == "gzip"
    assert r.json() == {"items": ["x" * 4096]}


def test_media_aware_gzip_streams_file_response_untouched(tmp_path: Path) -> None:
    f = tmp_path / "a.webm"
    f.write_bytes(b"\x1a\x45\xdf\xa3" + b"\0" * 8192)
    app = FastAPI()
    app.add_middleware(MediaAwareGZipMiddleware, minimum_size=1024)

    @app.get("/api/media/{rel:path}")
    def m(rel: str) -> FileResponse:
        return FileResponse(f)

    r = TestClient(app).get("/api/media/a.webm", headers=GZIP)
    assert "content-encoding" not in r.headers
    assert r.headers["content-length"] == str(f.stat().st_size)


# --- SPA シェルの ETag / 304 ---------------------------------------------------


@pytest.mark.integration
def test_index_has_etag_and_stays_no_cache(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["etag"].startswith('W/"')


@pytest.mark.integration
def test_index_revalidation_returns_304_without_body(client: TestClient) -> None:
    etag = client.get("/").headers["etag"]
    r = client.get("/", headers={"If-None-Match": etag})
    assert r.status_code == 304
    assert r.content == b""
    assert r.headers["etag"] == etag
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers.get("x-app-version")


@pytest.mark.integration
def test_index_stale_etag_gets_full_body(client: TestClient) -> None:
    r = client.get("/", headers={"If-None-Match": 'W/"stale"'})
    assert r.status_code == 200
    assert "favgallery" in r.text.lower()


@pytest.mark.integration
def test_index_304_stays_behind_basic_auth(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    etag = (
        TestClient(create_app(library_root=fake_library, scan_in_background=False))
        .get("/")
        .headers["etag"]
    )
    monkeypatch.setenv("FAVGALLERY_USER", "u")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "p")
    app = create_app(library_root=fake_library, scan_in_background=False)
    r = TestClient(app, raise_server_exceptions=False).get("/", headers={"If-None-Match": etag})
    assert r.status_code == 401


def test_shell_etag_changes_with_body() -> None:
    assert shell_etag("<html>a</html>") == shell_etag("<html>a</html>")
    assert shell_etag("<html>a</html>") != shell_etag("<html>b</html>")


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, False),
        ("", False),
        ('W/"abc"', True),
        ('"abc"', True),  # 弱い比較: W/ の有無は問わない
        ('"x", W/"abc"', True),
        ("*", True),
        ('W/"abd"', False),
    ],
)
def test_etag_matches(header: str | None, expected: bool) -> None:
    assert etag_matches(header, 'W/"abc"') is expected


# --- modulepreload ---------------------------------------------------------


@pytest.mark.integration
def test_every_import_map_module_is_modulepreloaded(client: TestClient) -> None:
    """import map の解決先と modulepreload の href が 1 対 1 で一致すること。

    モジュールを足したのに preload を足し忘れると、そのモジュールだけ「滝」に戻る。
    href が 1 文字でも違うと同じモジュールを二重に取る。
    """
    html = client.get("/").text
    imap = re.search(r'<script type="importmap">\s*(\{.*?\})\s*</script>', html, re.S)
    assert imap
    mapped = set(re.findall(r'"(/static/lib/[a-z]+\.js\?v=[0-9a-f]+)"', imap.group(1)))
    preloaded = set(re.findall(r'<link rel="modulepreload" href="([^"]+)"', html))
    assert mapped
    assert preloaded == mapped


@pytest.mark.integration
def test_modulepreload_comes_after_import_map(client: TestClient) -> None:
    """import map より前に module を取り始めると import map が無効になるため。"""
    html = client.get("/").text
    assert html.index('<script type="importmap">') < html.index('rel="modulepreload"')
    assert html.rindex('rel="modulepreload"') < html.index('<script type="module"')
