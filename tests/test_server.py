"""Tests for favgallery.server using FastAPI's TestClient."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from favgallery.server import create_app
from tests.conftest import _write_post

# ---------------------------------------------------------------------------
# Basic auth tests
# ---------------------------------------------------------------------------


def _basic_header(user: str, password: str) -> str:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return f"Basic {token}"


@pytest.mark.integration
def test_basic_auth_returns_401_when_configured(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    monkeypatch.setenv("ARCHIVE_USER", "testuser")
    monkeypatch.setenv("ARCHIVE_PASSWORD", "testpass")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/", headers={})
    assert r.status_code == 401
    assert "Basic" in r.headers.get("WWW-Authenticate", "")


@pytest.mark.integration
def test_basic_auth_accepts_valid_credentials(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    monkeypatch.setenv("ARCHIVE_USER", "testuser")
    monkeypatch.setenv("ARCHIVE_PASSWORD", "testpass")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/", headers={"Authorization": _basic_header("testuser", "testpass")})
    assert r.status_code == 200


@pytest.mark.integration
def test_basic_auth_rejects_wrong_password(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    monkeypatch.setenv("ARCHIVE_USER", "testuser")
    monkeypatch.setenv("ARCHIVE_PASSWORD", "testpass")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/", headers={"Authorization": _basic_header("testuser", "wrongpass")})
    assert r.status_code == 401


@pytest.mark.integration
@pytest.mark.parametrize(
    "authorization",
    ["Bearer abc", "Basic !!!not-base64", "Basic " + base64.b64encode(b"no-colon").decode()],
)
def test_basic_auth_malformed_header_gets_the_same_challenge(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path, authorization: str
) -> None:
    monkeypatch.setenv("FAVGALLERY_USER", "testuser")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "testpass")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/", headers={"Authorization": authorization})
    assert r.status_code == 401
    assert r.text == "Unauthorized"
    assert r.headers["WWW-Authenticate"] == 'Basic realm="FavGallery"'


@pytest.mark.integration
def test_basic_auth_disabled_when_env_vars_absent(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    monkeypatch.delenv("ARCHIVE_USER", raising=False)
    monkeypatch.delenv("ARCHIVE_PASSWORD", raising=False)
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    # No Authorization header — should still succeed (dev / local mode)
    r = client.get("/")
    assert r.status_code == 200


@pytest.mark.integration
def test_basic_auth_accepts_favgallery_env_vars(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """New FAVGALLERY_* env vars configure Basic auth (rename, 2026-06-10)."""
    monkeypatch.delenv("ARCHIVE_USER", raising=False)
    monkeypatch.delenv("ARCHIVE_PASSWORD", raising=False)
    monkeypatch.setenv("FAVGALLERY_USER", "newuser")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "newpass")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/").status_code == 401
    r = client.get("/", headers={"Authorization": _basic_header("newuser", "newpass")})
    assert r.status_code == 200


@pytest.mark.integration
def test_basic_auth_favgallery_env_wins_over_archive_env(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """When both old and new env vars are set, FAVGALLERY_* takes precedence."""
    monkeypatch.setenv("ARCHIVE_USER", "olduser")
    monkeypatch.setenv("ARCHIVE_PASSWORD", "oldpass")
    monkeypatch.setenv("FAVGALLERY_USER", "newuser")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "newpass")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/", headers={"Authorization": _basic_header("newuser", "newpass")})
    assert r.status_code == 200
    r_old = client.get("/", headers={"Authorization": _basic_header("olduser", "oldpass")})
    assert r_old.status_code == 401


@pytest.mark.integration
def test_basic_auth_mixed_old_new_env_pair(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """Mid-migration state: each var resolves independently, so a new USER
    paired with a legacy PASSWORD still configures auth correctly."""
    monkeypatch.delenv("ARCHIVE_USER", raising=False)
    monkeypatch.delenv("FAVGALLERY_PASSWORD", raising=False)
    monkeypatch.setenv("FAVGALLERY_USER", "mixeduser")
    monkeypatch.setenv("ARCHIVE_PASSWORD", "mixedpass")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/").status_code == 401
    r = client.get("/", headers={"Authorization": _basic_header("mixeduser", "mixedpass")})
    assert r.status_code == 200


@pytest.mark.unit
def test_env_first_returns_first_non_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from favgallery.paths import env_first

    monkeypatch.delenv("FAVGALLERY_TEST_A", raising=False)
    monkeypatch.setenv("FAVGALLERY_TEST_B", "fallback-value")
    assert env_first("FAVGALLERY_TEST_A", "FAVGALLERY_TEST_B") == "fallback-value"
    monkeypatch.setenv("FAVGALLERY_TEST_A", "primary-value")
    assert env_first("FAVGALLERY_TEST_A", "FAVGALLERY_TEST_B") == "primary-value"
    monkeypatch.delenv("FAVGALLERY_TEST_A", raising=False)
    monkeypatch.delenv("FAVGALLERY_TEST_B", raising=False)
    assert env_first("FAVGALLERY_TEST_A", "FAVGALLERY_TEST_B") == ""


@pytest.mark.unit
def test_library_root_env_prefers_new_name_then_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    from favgallery.paths import library_root_env

    monkeypatch.setenv("FAVGALLERY_LIBRARY_ROOT", "")
    monkeypatch.setenv("ARCHIVE_LIBRARY_ROOT", "/legacy/library")
    assert library_root_env() == "/legacy/library"
    monkeypatch.setenv("FAVGALLERY_LIBRARY_ROOT", "/new/library")
    assert library_root_env() == "/new/library"
    monkeypatch.delenv("FAVGALLERY_LIBRARY_ROOT")
    monkeypatch.delenv("ARCHIVE_LIBRARY_ROOT")
    assert library_root_env() == ""


@pytest.fixture
def client(fake_library: Path) -> TestClient:
    app = create_app(library_root=fake_library, scan_in_background=False)
    return TestClient(app)


@pytest.mark.integration
def test_index_html_served(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert "favgallery" in r.text.lower()


@pytest.mark.integration
def test_index_injects_app_version(client: TestClient) -> None:
    """__APP_VERSION__ プレースホルダは配信時に実バージョンへ置換される
    (端末側にどの版が出ているか表示する遠隔診断 / 2026-06-10)。
    __ASSET_VERSION__ も同時に置換され、生プレースホルダが残らないこと。"""
    from favgallery.server import APP_VERSION

    r = client.get("/")
    assert "__APP_VERSION__" not in r.text
    assert "__ASSET_VERSION__" not in r.text
    assert f"v{APP_VERSION}" in r.text


@pytest.mark.integration
def test_asset_version_decoupled_from_app_version() -> None:
    """キャッシュバスト用 ASSET_VERSION は app version と独立したコンテンツハッシュ。
    純粋リファクタで版を上げずにキャッシュを更新するための分離 (2026-06-11
    ひょーたさん「バージョンバンプはミス」)。"""
    from favgallery.server import APP_VERSION, ASSET_VERSION

    # 12 桁の 16 進トークン
    assert len(ASSET_VERSION) == 12
    assert all(c in "0123456789abcdef" for c in ASSET_VERSION)
    # 版表示 (例 "0.4.3" / "dev") とは別物 = 分離できている
    assert ASSET_VERSION != APP_VERSION


@pytest.mark.integration
def test_client_log_endpoint_records_and_returns_204(client: TestClient) -> None:
    r = client.post("/api/client-log", json={"kind": "error", "message": "boom"})
    assert r.status_code == 204


@pytest.mark.integration
def test_index_is_never_cached(client: TestClient) -> None:
    """SPA シェルはキャッシュ無効で配信 — デプロイ後にスマホが古い JS を
    使い回して「直したのに挙動が変わらない」が再発しないこと (2026-06-10)。"""
    r = client.get("/")
    assert r.headers.get("Cache-Control") == "no-cache"


@pytest.mark.integration
def test_all_responses_carry_app_version_header(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """X-App-Version を全応答に付与 — 認証前の 401 にも付くので、本番にどの
    版が出ているか外部から確認できる (デプロイ検証の盲点解消 / 2026-06-10)。"""
    from favgallery.server import APP_VERSION

    assert APP_VERSION and APP_VERSION != ""
    monkeypatch.setenv("FAVGALLERY_USER", "u")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "p")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app, raise_server_exceptions=False)
    r401 = client.get("/")
    assert r401.status_code == 401
    assert r401.headers.get("X-App-Version") == APP_VERSION
    r200 = client.get("/", headers={"Authorization": _basic_header("u", "p")})
    assert r200.status_code == 200
    assert r200.headers.get("X-App-Version") == APP_VERSION


@pytest.mark.integration
def test_library_endpoint_lists_authors_and_tags(client: TestClient) -> None:
    r = client.get("/api/library")
    assert r.status_code == 200
    data = r.json()
    assert data["post_count"] == 4
    names = [a["name"] for a in data["authors"]]
    assert "alice" in names
    assert "carol" in names
    tag_names = [t["name"] for t in data["tags"]]
    assert "cat" in tag_names


@pytest.mark.integration
def test_posts_endpoint_returns_paginated(client: TestClient) -> None:
    r = client.get("/api/posts", params={"limit": 2})
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 4
    assert len(data["items"]) == 2
    item = data["items"][0]
    assert item["media_url"].startswith("/api/media/")
    assert item["thumb_url"].startswith("/thumb/")
    assert item["tweet_url"].startswith("https://x.com/")


@pytest.mark.integration
def test_posts_sort_old_reverses_default_order_and_preserves_pagination(
    client: TestClient,
) -> None:
    default_page = client.get("/api/posts", params={"limit": 2, "offset": 0})
    old_page = client.get("/api/posts", params={"sort": "old", "limit": 2, "offset": 0})
    old_next_page = client.get("/api/posts", params={"sort": "old", "limit": 2, "offset": 2})
    default_after_old = client.get("/api/posts", params={"limit": 2, "offset": 0})

    assert (
        default_page.status_code
        == old_page.status_code
        == old_next_page.status_code
        == default_after_old.status_code
        == 200
    )
    default_items = default_page.json()["items"]
    old_items = old_page.json()["items"]
    assert [item["tweet_id"] for item in old_items] == ["3001", "2001"]
    assert [item["tweet_id"] for item in default_items] == ["1001", "1002"]
    assert default_after_old.json()["items"] == default_items
    assert old_page.json()["total"] == old_next_page.json()["total"] == 4
    assert {item["tweet_id"] for item in old_items}.isdisjoint(
        {item["tweet_id"] for item in old_next_page.json()["items"]}
    )


@pytest.mark.integration
def test_posts_sort_rejects_unknown_value(client: TestClient) -> None:
    r = client.get("/api/posts", params={"sort": "popular"})
    assert r.status_code == 422


@pytest.mark.integration
def test_posts_filter_by_author(client: TestClient) -> None:
    r = client.get("/api/posts", params={"author": "alice"})
    data = r.json()
    assert data["total"] == 2
    assert all(it["author_name"] == "alice" for it in data["items"])


@pytest.mark.integration
def test_posts_filter_by_tag(client: TestClient) -> None:
    r = client.get("/api/posts", params={"tag": "cat"})
    data = r.json()
    assert data["total"] == 2


@pytest.mark.integration
def test_posts_filter_combines_author_and_tag(client: TestClient) -> None:
    r = client.get("/api/posts", params={"author": "alice", "tag": "pixiv"})
    data = r.json()
    assert data["total"] == 1


@pytest.mark.integration
def test_media_endpoint_serves_file(client: TestClient) -> None:
    posts = client.get("/api/posts").json()["items"]
    media_url = posts[0]["media_url"]
    assert media_url.startswith("/api/media/")
    r = client.get(media_url)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith(("image/", "video/", "application/"))


@pytest.mark.integration
def test_media_endpoint_rejects_path_escape(client: TestClient) -> None:
    r = client.get("/api/media/../../etc/passwd")
    assert r.status_code in (400, 404)


@pytest.mark.integration
def test_thumb_endpoint_returns_jpeg_for_image(client: TestClient) -> None:
    posts = client.get("/api/posts", params={"media_type": "photo"}).json()["items"]
    rel = posts[0]["thumb_url"].removeprefix("/thumb/")
    r = client.get(f"/thumb/{rel}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"


@pytest.mark.integration
def test_sync_status_reports_exe_presence(client: TestClient) -> None:
    r = client.get("/api/sync/status")
    assert r.status_code == 200
    data = r.json()
    assert "running" in data
    assert "exe_present" in data


@pytest.mark.integration
def test_sync_status_exposes_added_and_auth_error(client: TestClient) -> None:
    data = client.get("/api/sync/status").json()
    # The UI needs these to distinguish "cookies expired" from "nothing new".
    assert "last_added" in data
    assert "auth_error" in data
    assert data["auth_error"] is False  # fresh app: no failure yet


@pytest.mark.integration
def test_timeline_status_exposes_auth_error(client: TestClient) -> None:
    data = client.get("/api/timeline/status").json()
    assert "last_added" in data
    assert "auth_error" in data
    assert data["auth_error"] is False


@pytest.mark.integration
def test_library_refresh_works(client: TestClient) -> None:
    r = client.post("/api/library/refresh")
    assert r.status_code == 200
    assert r.json()["post_count"] == 4


@pytest.mark.integration
def test_sync_completion_ingests_new_sidecars_into_the_index(fake_library: Path) -> None:
    """The sync runner's on_complete hook re-ingests sidecars and swaps the index
    that every router reads (the order sync.py relies on before counting added)."""
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    assert client.get("/api/posts").json()["total"] == 4
    _write_post(
        fake_library,
        author="erin",
        nick="エリン",
        tweet_id=5001,
        num=1,
        extension="jpg",
        content="downloaded by the sync",
        date="2025-12-26 10:00:00",
    )

    app.state.sync_runner._on_complete()

    assert app.state.db.posts_count() == 5
    assert client.get("/api/posts").json()["total"] == 5
    assert client.get("/api/posts", params={"author": "erin"}).json()["total"] == 1


@pytest.mark.integration
def test_posts_by_tweet_returns_all_nums_in_order(fake_library: Path) -> None:
    # Add a multi-image tweet (insert out of order to verify sorting).
    for n in (3, 1, 2):
        _write_post(
            fake_library,
            author="dave",
            nick="デーブ",
            tweet_id=4001,
            num=n,
            extension="jpg",
            content="multi",
            date="2025-12-27 10:00:00",
        )
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    r = client.get("/api/posts/by-tweet/4001")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [it["num"] for it in items] == [1, 2, 3]
    assert all(it["tweet_id"] == "4001" for it in items)
    assert all(it["author_name"] == "dave" for it in items)


@pytest.mark.integration
def test_posts_by_tweet_unknown_returns_empty(client: TestClient) -> None:
    r = client.get("/api/posts/by-tweet/9999999999")
    assert r.status_code == 200
    assert r.json() == {"items": []}


@pytest.mark.integration
def test_author_summary_known(client: TestClient) -> None:
    r = client.get("/api/authors/alice/summary")
    assert r.status_code == 200
    data = r.json()
    assert data["author"] == "alice"
    assert data["nick"] == "アリス"
    assert data["counts"]["total"] == 2
    assert data["counts"]["photo"] == 2


@pytest.mark.integration
def test_author_summary_unknown_returns_empty_counts(client: TestClient) -> None:
    r = client.get("/api/authors/no_such_user/summary")
    assert r.status_code == 200
    data = r.json()
    assert data["author"] == "no_such_user"
    assert data["nick"] == ""
    assert data["counts"] == {"total": 0}


@pytest.mark.integration
def test_author_summary_video(client: TestClient) -> None:
    r = client.get("/api/authors/carol/summary")
    data = r.json()
    assert data["counts"]["total"] == 1
    assert data["counts"]["video"] == 1


@pytest.mark.integration
def test_author_unliked_filters_local_archive(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    from favgallery.db import TimelinePost

    def make(tweet_id: str) -> TimelinePost:
        return TimelinePost(
            tweet_id=tweet_id,
            num=1,
            fetched_at=0,
            date="2026-01-01 00:00:00",
            author_name="alice",
            author_nick="アリス",
            author_avatar_url="",
            content="x",
            media_url=f"https://pbs.twimg.com/media/{tweet_id}.jpg",
            thumb_url=f"https://pbs.twimg.com/media/{tweet_id}.jpg?name=small",
            media_type="photo",
            width=100,
            height=100,
            favorite_count=0,
            view_count=0,
            hashtags=(),
        )

    # tweet_id 1001 already exists in fake_library; 9999 is brand new.
    fake_posts = [make("1001"), make("9999")]

    def fake_fetch(_cfg: object, author: str, *, range_spec: str) -> list[TimelinePost]:
        assert author == "alice"
        return fake_posts

    monkeypatch.setattr("favgallery.routers.posts.fetch_author_media_posts", fake_fetch)
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    r = client.get("/api/authors/alice/unliked")
    assert r.status_code == 200
    data = r.json()
    assert data["author"] == "alice"
    assert data["fetched"] == 2
    assert len(data["items"]) == 1
    assert data["items"][0]["tweet_id"] == "9999"


@pytest.mark.integration
def test_author_unliked_propagates_gallerydl_failure(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:

    def boom(*_a: object, **_kw: object) -> None:
        raise RuntimeError("auth missing")

    monkeypatch.setattr("favgallery.routers.posts.fetch_author_media_posts", boom)
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    r = client.get("/api/authors/alice/unliked")
    assert r.status_code == 502
    assert "auth missing" in r.json()["detail"]


@pytest.mark.integration
def test_author_unliked_filters_x_side_favorited(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    from favgallery.db import TimelinePost

    def make(tweet_id: str, *, favorited: bool) -> TimelinePost:
        return TimelinePost(
            tweet_id=tweet_id,
            num=1,
            fetched_at=0,
            date="2026-01-01 00:00:00",
            author_name="alice",
            author_nick="アリス",
            author_avatar_url="",
            content="x",
            media_url=f"https://pbs.twimg.com/media/{tweet_id}.jpg",
            thumb_url=f"https://pbs.twimg.com/media/{tweet_id}.jpg?name=small",
            media_type="photo",
            width=100,
            height=100,
            favorite_count=0,
            view_count=0,
            hashtags=(),
            favorited=favorited,
        )

    fake_posts = [
        make("8001", favorited=True),  # already liked on X — filter out
        make("8002", favorited=False),  # truly unliked — keep
    ]

    def fake_fetch(_cfg: object, _author: str, *, range_spec: str) -> list[TimelinePost]:
        return fake_posts

    monkeypatch.setattr("favgallery.routers.posts.fetch_author_media_posts", fake_fetch)
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    r = client.get("/api/authors/alice/unliked")
    assert r.status_code == 200
    data = r.json()
    assert [it["tweet_id"] for it in data["items"]] == ["8002"]


@pytest.mark.integration
def test_author_unliked_pagination_offset(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """Offset must translate into a 1-based gallery-dl range."""

    captured: dict[str, str] = {}

    def fake_fetch(_cfg: object, _author: str, *, range_spec: str) -> list:
        captured["range_spec"] = range_spec
        return []

    monkeypatch.setattr("favgallery.routers.posts.fetch_author_media_posts", fake_fetch)
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)

    client.get("/api/authors/alice/unliked?limit=60&offset=0")
    assert captured["range_spec"] == "1-60"
    client.get("/api/authors/alice/unliked?limit=60&offset=60")
    assert captured["range_spec"] == "61-120"
    client.get("/api/authors/alice/unliked?limit=20&offset=40")
    assert captured["range_spec"] == "41-60"


@pytest.mark.integration
def test_timeline_by_tweet_returns_all_nums_in_order(client: TestClient) -> None:
    from favgallery.db import TimelinePost

    def post(num: int) -> TimelinePost:
        return TimelinePost(
            tweet_id="7777",
            num=num,
            fetched_at=0,
            date="2026-01-01 00:00:00",
            author_name="alice",
            author_nick="アリス",
            author_avatar_url="",
            content="multi",
            media_url=f"https://pbs.twimg.com/media/7777_{num}.jpg",
            thumb_url=f"https://pbs.twimg.com/media/7777_{num}.jpg?name=small",
            media_type="photo",
            width=100,
            height=100,
            favorite_count=0,
            view_count=0,
            hashtags=(),
        )

    db = client.app.state.db  # type: ignore[attr-defined]
    for n in (3, 1, 2):
        db.upsert_timeline_post(post(n))

    r = client.get("/api/timeline/by-tweet/7777")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [it["num"] for it in items] == [1, 2, 3]
    assert all(it["tweet_id"] == "7777" for it in items)


@pytest.mark.integration
def test_timeline_by_tweet_unknown_returns_empty(client: TestClient) -> None:
    r = client.get("/api/timeline/by-tweet/999999")
    assert r.status_code == 200
    assert r.json() == {"items": []}


@pytest.mark.integration
def test_me_set_and_get_username(client: TestClient) -> None:
    r = client.get("/api/me")
    assert r.status_code == 200
    assert r.json()["username"] == ""

    r = client.post("/api/me", json={"username": "@hyota_n"})
    assert r.status_code == 200
    assert r.json()["username"] == "hyota_n"

    r = client.get("/api/me")
    assert r.json()["username"] == "hyota_n"


@pytest.mark.integration
def test_me_rejects_invalid_username(client: TestClient) -> None:
    r = client.post("/api/me", json={"username": "not a handle!"})
    assert r.status_code == 400


@pytest.mark.integration
def test_me_likes_sync_requires_username(client: TestClient) -> None:
    r = client.post("/api/me/likes/sync")
    assert r.status_code == 400


@pytest.mark.integration
def test_unliked_filters_out_my_likes(monkeypatch: pytest.MonkeyPatch, fake_library: Path) -> None:
    from favgallery.db import TimelinePost

    def make(tweet_id: str) -> TimelinePost:
        return TimelinePost(
            tweet_id=tweet_id,
            num=1,
            fetched_at=0,
            date="2026-01-01 00:00:00",
            author_name="alice",
            author_nick="アリス",
            author_avatar_url="",
            content="x",
            media_url=f"https://pbs.twimg.com/media/{tweet_id}.jpg",
            thumb_url=f"https://pbs.twimg.com/media/{tweet_id}.jpg?name=small",
            media_type="photo",
            width=100,
            height=100,
            favorite_count=0,
            view_count=0,
            hashtags=(),
        )

    monkeypatch.setattr(
        "favgallery.routers.posts.fetch_author_media_posts",
        lambda *_a, **_kw: [make("5001"), make("5002"), make("5003")],
    )
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    # Pretend we have already liked 5002 on X (cached via my_likes).
    db = client.app.state.db  # type: ignore[attr-defined]
    db.upsert_my_likes(["5002"])
    r = client.get("/api/authors/alice/unliked")
    assert r.status_code == 200
    assert sorted(it["tweet_id"] for it in r.json()["items"]) == ["5001", "5003"]


# ---------------------------------------------------------------------------
# GALLERY_DL_COOKIES env var and /api/sync/start cookies check
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_gallery_dl_cookies_env_writes_cookies_file(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """GALLERY_DL_COOKIES env var content must be written to cookies.txt at startup."""
    cookies_path = fake_library / "cookies.txt"
    assert not cookies_path.exists()
    cookie_content = (
        "# Netscape HTTP Cookie File\nexample.com\tFALSE\t/\tFALSE\t0\tsession\tabc123\n"
    )
    monkeypatch.setenv("GALLERY_DL_COOKIES", cookie_content)
    create_app(library_root=fake_library, scan_in_background=False)
    assert cookies_path.exists()
    assert "abc123" in cookies_path.read_text(encoding="utf-8")


@pytest.mark.integration
def test_gallery_dl_cookies_env_empty_does_not_overwrite(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """Unset / empty GALLERY_DL_COOKIES must not touch existing cookies.txt."""
    cookies_path = fake_library / "cookies.txt"
    original = "# existing cookies\n"
    cookies_path.write_text(original, encoding="utf-8")
    monkeypatch.delenv("GALLERY_DL_COOKIES", raising=False)
    create_app(library_root=fake_library, scan_in_background=False)
    assert cookies_path.read_text(encoding="utf-8") == original


@pytest.mark.integration
def test_sync_start_returns_400_when_cookies_missing(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """POST /api/sync/start must return 400 when cookies.txt does not exist."""
    monkeypatch.delenv("GALLERY_DL_COOKIES", raising=False)
    cookies_path = fake_library / "cookies.txt"
    assert not cookies_path.exists()
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    r = client.post("/api/sync/start")
    assert r.status_code == 400
    assert "cookies" in r.json()["reason"].lower()


@pytest.mark.integration
def test_sync_start_not_400_when_cookies_present(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """POST /api/sync/start must not return 400 when cookies.txt exists."""
    monkeypatch.delenv("GALLERY_DL_COOKIES", raising=False)
    cookies_path = fake_library / "cookies.txt"
    cookies_path.write_text("# cookies\n", encoding="utf-8")
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    r = client.post("/api/sync/start")
    # cookies.txt present → 400 must NOT be returned
    # gallery-dl is always available so sync starts (200) or fails with 409 if already running
    assert r.status_code != 400


@pytest.mark.integration
def test_cookies_file_lives_inside_library_root(fake_library: Path) -> None:
    """cookies.txt must live INSIDE library_root (the Railway volume mount),
    not one level above it.

    Regression: the Railway volume is mounted at ``/data/library`` (==
    FAVGALLERY_LIBRARY_ROOT, legacy ARCHIVE_LIBRARY_ROOT), so a cookies file
    at ``library_root.parent`` (``/data``) sat on ephemeral storage, wiped on every
    redeploy — silently dropping the X-sync auth. Keeping it next to the DB
    (which demonstrably persists) makes it survive redeploys regardless of
    where the volume happens to be mounted.
    """
    app = create_app(library_root=fake_library, scan_in_background=False)
    assert app.state.context.cookies_file == fake_library / "cookies.txt"


@pytest.mark.integration
def test_legacy_cookies_migrated_into_library_root(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """A cookies.txt left at the old (pre-volume-fix) location is moved into
    library_root at startup so the transition loses no cookie."""
    monkeypatch.delenv("GALLERY_DL_COOKIES", raising=False)
    legacy = fake_library.parent / "cookies.txt"
    new_path = fake_library / "cookies.txt"
    legacy.write_text("# legacy\n.x.com\tTRUE\t/\tTRUE\t0\tauth_token\tTOK\n", encoding="utf-8")
    assert not new_path.exists()
    create_app(library_root=fake_library, scan_in_background=False)
    assert new_path.exists(), "legacy cookie must be migrated into library_root"
    assert "auth_token" in new_path.read_text(encoding="utf-8")
    assert not legacy.exists(), "legacy cookie must be moved, not left behind"


# ---------------------------------------------------------------------------
# gallery-dl.json Railway generation (ENG-106)
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_ensure_gallerydl_config_written_in_nonportable_env(
    fake_library: Path, tmp_path: Path
) -> None:
    """_ensure_gallerydl_config writes gallery-dl.json (Railway / server layout)."""
    from favgallery.server import _ensure_gallerydl_config

    config_path = tmp_path / "config" / "gallery-dl.json"
    _ensure_gallerydl_config(config_path, fake_library)

    assert config_path.exists(), "gallery-dl.json must be created in Railway mode"
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    assert cfg["downloader"]["ffmpeg-location"] == "ffmpeg"
    cookies_in_cfg = cfg["extractor"]["twitter"]["cookies"]
    expected_cookies = str(fake_library / "cookies.txt").replace("\\", "/")
    assert cookies_in_cfg == expected_cookies
    base_dir = cfg["extractor"]["base-directory"]
    assert base_dir.endswith("/")
    assert fake_library.name in base_dir


@pytest.mark.integration
def test_gallerydl_config_path_is_under_data_in_nonportable_env(fake_library: Path) -> None:
    """Railway / server layout: gallery-dl.json sits at library_root.parent/config/."""
    app = create_app(library_root=fake_library, scan_in_background=False)
    cfg_path: Path = app.state.timeline_refresher.gallerydl_config_path  # type: ignore[attr-defined]
    assert cfg_path == fake_library.parent / "config" / "gallery-dl.json"
    assert cfg_path.exists(), "config must be written at startup"


@pytest.mark.integration
def test_like_and_save_records_my_like(monkeypatch: pytest.MonkeyPatch, fake_library: Path) -> None:
    from favgallery import like as like_module
    from favgallery import save_one as save_module

    monkeypatch.setattr(
        "favgallery.routers.timeline.like_tweet",
        lambda *_a, **_kw: like_module.LikeResult(ok=True, status_code=200, message="ok"),
    )
    monkeypatch.setattr(
        "favgallery.routers.timeline.save_tweet",
        lambda *_a, **_kw: save_module.SaveResult(ok=True, return_code=0, message="ok"),
    )
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    r = client.post(
        "/api/timeline/like-and-save",
        json={"tweet_id": "12345", "author_name": "alice"},
    )
    assert r.status_code == 200
    assert r.json()["liked"] is True
    db = client.app.state.db  # type: ignore[attr-defined]
    assert "12345" in db.my_likes_ids()


@pytest.mark.integration
def test_like_and_save_waits_out_a_running_sync(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """audit B-12: while a sync holds gdl_lock, like-and-save must not touch
    gallery-dl's global config. It answers 409 "busy" without liking or saving."""
    from favgallery.routers import timeline as timeline_router

    calls: list[str] = []
    monkeypatch.setattr(timeline_router, "_GDL_LOCK_TIMEOUT_S", 0.05)
    monkeypatch.setattr(
        "favgallery.routers.timeline.like_tweet",
        lambda *_a, **_kw: calls.append("like"),
    )
    monkeypatch.setattr(
        "favgallery.routers.timeline.save_tweet",
        lambda *_a, **_kw: calls.append("save"),
    )
    app = create_app(library_root=fake_library, scan_in_background=False)
    client = TestClient(app)
    ctx = app.state.context  # type: ignore[attr-defined]

    assert ctx.gdl_lock.acquire(timeout=1)  # stands in for a running sync
    try:
        r = client.post(
            "/api/timeline/like-and-save",
            json={"tweet_id": "12345", "author_name": "alice"},
        )
    finally:
        ctx.gdl_lock.release()

    assert r.status_code == 409
    body = r.json()
    assert body["busy"] is True
    assert body["liked"] is False
    assert body["saved"] is False
    assert body["like_message"]
    assert calls == []
    assert "12345" not in app.state.db.my_likes_ids()  # type: ignore[attr-defined]


@pytest.mark.integration
def test_like_and_save_holds_gdl_lock_while_saving(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """audit B-12: save_tweet runs under gdl_lock, and the lock is released after."""
    from favgallery import like as like_module
    from favgallery import save_one as save_module

    app = create_app(library_root=fake_library, scan_in_background=False)
    ctx = app.state.context  # type: ignore[attr-defined]
    seen: dict[str, bool] = {}

    def fake_save(*_a: object, **_kw: object) -> save_module.SaveResult:
        seen["locked_during_save"] = ctx.gdl_lock.locked()
        return save_module.SaveResult(ok=False, return_code=1, message="x")

    monkeypatch.setattr(
        "favgallery.routers.timeline.like_tweet",
        lambda *_a, **_kw: like_module.LikeResult(ok=True, status_code=200, message="ok"),
    )
    monkeypatch.setattr("favgallery.routers.timeline.save_tweet", fake_save)
    r = TestClient(app).post(
        "/api/timeline/like-and-save",
        json={"tweet_id": "777", "author_name": "alice"},
    )
    assert r.status_code == 200
    assert r.json()["liked"] is True
    assert seen == {"locked_during_save": True}
    assert not ctx.gdl_lock.locked()


@pytest.mark.integration
def test_media_and_thumb_etags_are_strong(client: TestClient) -> None:
    """immutable メディアの ETag は strong (W/ なし) — ブラウザキャッシュ強化
    (perf Phase 1 / 2026-06-10)。304 round-trip も維持。"""
    posts = client.get("/api/posts").json()["items"]
    media_url = posts[0]["media_url"]
    r = client.get(media_url)
    etag = r.headers.get("ETag", "")
    assert etag and not etag.startswith("W/")
    r304 = client.get(media_url, headers={"If-None-Match": etag})
    assert r304.status_code == 304


@pytest.mark.integration
def test_prebuilt_css_served_with_long_cache(client: TestClient) -> None:
    """事前生成 CSS は ?v= 付き参照なので immutable 長期キャッシュ。
    Phase 4B (2026-06-10) で import map が lib/*.js も ?v= 解決するようになり、
    lib/*.js も同方針 (test_lib_js_module_served_with_long_cache 参照)。"""
    r = client.get("/static/style.css")
    assert r.status_code == 200
    assert r.headers.get("Cache-Control") == "private, max-age=31536000, immutable"


@pytest.mark.integration
def test_index_references_versioned_stylesheet(client: TestClient) -> None:
    # 資産 URL の ?v= は app version ではなくコンテンツハッシュ (ASSET_VERSION)。
    # 純粋リファクタで版を上げずにキャッシュバストするため (2026-06-11 分離)。
    from favgallery.server import ASSET_VERSION

    html = client.get("/").text
    assert f"/static/style.css?v={ASSET_VERSION}" in html
    assert "cdn.tailwindcss.com" not in html


@pytest.mark.integration
def test_static_css_401_is_not_long_cached(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """認証前の 401 に immutable を付けない (401 が 1 年キャッシュされる事故防止)。"""
    monkeypatch.setenv("FAVGALLERY_USER", "u")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "p")
    app = create_app(library_root=fake_library, scan_in_background=False)
    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/static/style.css")
    assert r.status_code == 401
    assert r.headers.get("Cache-Control") == "no-cache"


@pytest.mark.integration
def test_lib_js_module_served_with_long_cache(client: TestClient) -> None:
    """lib/*.js は ?v= 付き参照 (index.html の import map で全モジュール解決済み /
    Phase 4B 2026-06-10) なので style.css と同じ immutable 長期キャッシュ。
    v0.6.2 で no-cache から格上げ (Railway egress 削減 / Hobby 超過予防)。
    2026-06-10 のスマホ古キャッシュ事故は ASSET_VERSION (コンテンツハッシュ) +
    import map で構造的に再発しない."""
    r = client.get("/static/lib/main.js")
    assert r.status_code == 200
    assert r.headers.get("Cache-Control") == "private, max-age=31536000, immutable"


@pytest.mark.integration
def test_static_lib_js_has_no_version_placeholder() -> None:
    """lib/*.js に __APP_VERSION__ / __ASSET_VERSION__ リテラルを書かない (regression)。

    サーバーの置換は index.html 配信時 (root()) のみ — /static 配下は無置換配信
    なので、静的 JS にプレースホルダを書くと画面に生文字列が出る (Phase 4A で
    cookie モーダルの版表示が「v__APP_VERSION__」になった生表示バグ / 2026-06-11
    修正)。版表示は window.APP_VERSION (index.html inline で置換済み) を使うこと。"""
    lib_dir = Path(__file__).resolve().parents[1] / "src" / "favgallery" / "static" / "lib"
    offenders = [
        f.name
        for f in sorted(lib_dir.glob("*.js"))
        if "__APP_VERSION__" in f.read_text(encoding="utf-8")
        or "__ASSET_VERSION__" in f.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"placeholder in static js (use window.APP_VERSION): {offenders}"


@pytest.mark.integration
def test_index_references_versioned_module_entry(client: TestClient) -> None:
    # モジュール URL の ?v= も ASSET_VERSION (コンテンツハッシュ)。
    from favgallery.server import ASSET_VERSION

    html = client.get("/").text
    assert f'<script type="module" src="/static/lib/main.js?v={ASSET_VERSION}"></script>' in html
    # bootstrap (エラーレポータ + APP_VERSION) は inline に残っていること
    assert "window.APP_VERSION" in html
    assert "reportClientError" in html


@pytest.mark.integration
def test_static_lib_js_401_is_not_long_cached(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """v0.6.2: lib/*.js を immutable 化したが、認証前の 401 は no-cache を維持。
    style.css の対称テスト (test_static_css_401_is_not_long_cached) と同方針 —
    401 が 1 年キャッシュされる事故防止。"""
    monkeypatch.setenv("FAVGALLERY_USER", "u")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "p")
    app = create_app(library_root=fake_library, scan_in_background=False)
    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/static/lib/main.js")
    assert r.status_code == 401
    assert r.headers.get("Cache-Control") == "no-cache"


@pytest.mark.integration
def test_lib_js_gzip_compressed_for_capable_clients(client: TestClient) -> None:
    """v0.6.2: GZipMiddleware を有効化。Accept-Encoding: gzip を受けると圧縮配信。
    lib/*.js (~114KB 計) を ~30KB に縮めて Railway egress を削減 (Hobby 超過予防)。
    main.js (7.8KB) は minimum_size=1024 を超えるので圧縮対象。"""
    r = client.get("/static/lib/main.js", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("Content-Encoding") == "gzip"


@pytest.mark.integration
def test_lib_js_uncompressed_when_gzip_not_accepted(client: TestClient) -> None:
    """gzip 非対応クライアントには無圧縮配信 (互換性保持)。"""
    r = client.get("/static/lib/main.js", headers={"Accept-Encoding": "identity"})
    assert r.status_code == 200
    assert "gzip" not in (r.headers.get("Content-Encoding") or "")


# --- PWA (v0.6.3) ---------------------------------------------------------
# iOS / Android / Windows のホーム画面アイコンから standalone 起動するための
# Web App Manifest + アイコン群 + iOS 専用 meta tags を提供する。manifest は
# /manifest.webmanifest 直下 (scope:"/" と整合) で配信し、icons/*.png は
# ASSET_VERSION 連動の ?v= で 1 年 immutable キャッシュする。


@pytest.mark.integration
def test_pwa_manifest_served_with_correct_mime(client: TestClient) -> None:
    """manifest は application/manifest+json で配信 + display=standalone 等の必須要素を含む。
    StaticFiles 任せだと OS の mimetypes 依存で MIME がブレるため専用 route で明示。"""
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")
    data = r.json()
    assert data["display"] == "standalone"
    assert data["start_url"] == "/"
    assert data["scope"] == "/"
    assert data["name"] == "FavGallery"
    assert data["background_color"] == "#000000"
    assert data["theme_color"] == "#1d9bf0"
    assert len(data["icons"]) >= 3  # 192 + 512 + 512-maskable
    assert any(icon.get("purpose") == "maskable" for icon in data["icons"])


@pytest.mark.integration
def test_pwa_manifest_no_cache(client: TestClient) -> None:
    """manifest は index.html と同じ no-cache (常に最新を取らせる)。"""
    r = client.get("/manifest.webmanifest")
    assert r.headers.get("Cache-Control") == "no-cache"


@pytest.mark.integration
def test_index_has_pwa_meta(client: TestClient) -> None:
    """index.html の head に PWA 必須要素が揃う
    (manifest link + iOS meta + theme-color + apple-touch-icon)."""
    from favgallery.server import ASSET_VERSION

    html = client.get("/").text
    assert f'<link rel="manifest" href="/manifest.webmanifest?v={ASSET_VERSION}"' in html
    assert '<meta name="apple-mobile-web-app-capable" content="yes"' in html
    assert '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"' in html
    assert '<meta name="apple-mobile-web-app-title" content="FavGallery"' in html
    assert '<meta name="theme-color" content="#1d9bf0"' in html
    assert (
        f'<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png?v={ASSET_VERSION}"'
        in html
    )


@pytest.mark.integration
def test_apple_touch_icon_served(client: TestClient) -> None:
    """apple-touch-icon.png (iOS 専用・180x180 PNG) が配信される。"""
    r = client.get("/static/icons/apple-touch-icon.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"


@pytest.mark.integration
def test_pwa_icons_long_cached(client: TestClient) -> None:
    """icons/*.png は ?v= 付き参照なので style.css / lib/*.js と同じ immutable 長期キャッシュ。"""
    r = client.get("/static/icons/icon-192.png")
    assert r.status_code == 200
    assert r.headers.get("Cache-Control") == "private, max-age=31536000, immutable"


@pytest.mark.integration
def test_pwa_icons_401_is_not_long_cached(
    monkeypatch: pytest.MonkeyPatch, fake_library: Path
) -> None:
    """icons も 401 時は no-cache (style.css / lib/*.js と対称・1 年キャッシュ事故防止)。"""
    monkeypatch.setenv("FAVGALLERY_USER", "u")
    monkeypatch.setenv("FAVGALLERY_PASSWORD", "p")
    app = create_app(library_root=fake_library, scan_in_background=False)
    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/static/icons/icon-192.png")
    assert r.status_code == 401
    assert r.headers.get("Cache-Control") == "no-cache"


@pytest.mark.integration
def test_asset_version_includes_manifest_and_icons(tmp_path: Path) -> None:
    """_resolve_asset_version が manifest + icons も hash 集計対象に含む
    (差し替えで ?v= が変わる = 自動キャッシュバスト)。"""
    from favgallery.server import _resolve_asset_version

    # baseline: style.css + lib/*.js + manifest + icons の構成を再現
    static = tmp_path / "static"
    (static / "lib").mkdir(parents=True)
    (static / "icons").mkdir()
    (static / "style.css").write_bytes(b"body{}")
    (static / "lib" / "main.js").write_bytes(b"console.log(1)")
    (static / "manifest.webmanifest").write_bytes(b'{"name":"X"}')
    (static / "icons" / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
    v1 = _resolve_asset_version(static)

    # icon を差し替えると hash が変わる
    (static / "icons" / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\xff" * 8)
    v2 = _resolve_asset_version(static)
    assert v1 != v2

    # manifest を差し替えても hash が変わる
    (static / "manifest.webmanifest").write_bytes(b'{"name":"Y"}')
    v3 = _resolve_asset_version(static)
    assert v2 != v3
