"""スマホの案 C「写真が主役」と、作者★の不具合 (提案 1) の静的な回帰テスト。

ブラウザを使わず、配信される HTML / CSS / JS の中身だけを見る。見た目と動きは
手元の headless chromium で撮って確かめた (この試験の外)。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from favgallery.server import create_app

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "favgallery" / "static"
LIB = STATIC / "lib"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.fixture
def client(fake_library: Path) -> TestClient:
    return TestClient(create_app(library_root=fake_library, scan_in_background=False))


def test_author_star_does_not_share_tile_fav_btn_class() -> None:
    """作者の★がタイル用の .fav-btn を共用すると、absolute で右上 (⚙ の上) に積み重なる。"""
    src = _read(LIB / "library.js")
    assert 'class="fav-btn' not in src
    assert "author-fav-btn" in src
    assert "closest('.author-fav-btn')" in src
    assert "closest('.fav-btn')" not in src


def test_author_star_css_is_in_both_css_files() -> None:
    for path in (ROOT / "scripts" / "tailwind.input.css", STATIC / "style.css"):
        css = _read(path)
        assert ".author-fav-btn" in css, path.name
        assert ".author-row" in css, path.name


def test_mobile_dock_has_five_labelled_tabs() -> None:
    html = _read(STATIC / "index.html")
    dock = re.search(r'<nav id="mDock".*?</nav>', html, re.S)
    assert dock, "下のタブ (#mDock) が無い"
    tabs = re.findall(r'data-dock="(\w+)" [^>]*aria-label="([^"]+)"', dock.group(0))
    assert tabs == [
        ("likes", "いいね"),
        ("timeline", "フォロー中"),
        ("bookshelf", "本棚"),
        ("search", "さがす"),
        ("settings", "設定"),
    ]


def test_mobile_settings_has_four_entries_and_sync_button() -> None:
    html = _read(STATIC / "index.html")
    entries = re.findall(r'class="m-item" data-mpanel="(\w+)"', html)
    assert entries == ["cookies", "sync", "view", "me"]
    assert 'id="mSyncNowBtn"' in html
    for mirror in ('data-mirror="sortSelect"', 'data-mirror="densitySelect"'):
        assert mirror in html


def test_existing_hooks_are_kept() -> None:
    """PC と既存の JS が使う id はそのまま残す。"""
    html = _read(STATIC / "index.html")
    for id_ in (
        "tabLikes",
        "tabTimeline",
        "tabBookshelf",
        "hamburger-btn",
        "layoutToggle",
        "sortSelect",
        "densitySelect",
        "resultCount",
        "optionsBtn",
        "manualSyncBtn",
        "optionsPopover",
        "meUsername",
        "meSaveBtn",
        "meSyncBtn",
        "meStatus",
        "cookieStatus",
        "cookieSetBtn",
        "lightbox",
        "lbClose",
        "lbPrev",
        "lbNext",
        "lbMedia",
        "lbMeta",
        "app-sidebar",
        "sidebar-overlay",
    ):
        assert f'id="{id_}"' in html, id_
    lb = _read(LIB / "lightbox.js")
    for id_ in ("lbFavBtn", "lbDelBtn", "lbLikeBtn", "lbMoreBtn", "lbMoreMenu"):
        assert f'id="{id_}"' in lb, id_


def test_mobile_css_only_applies_below_768px() -> None:
    """案 C の規則は 767px 以下の @media の中だけ。外にあるのは「出さない」の 1 行だけ。"""
    css = _read(ROOT / "scripts" / "tailwind.input.css")
    start = css.rindex("/*", 0, css.index("スマホ (767px 以下) の案 C"))
    block = css[start:]
    outside = block[: block.index("@media (max-width: 767px)")]
    body = re.sub(r"/\*.*?\*/", "", outside, flags=re.S)
    rules = [r.strip() for r in re.findall(r"([^{}]+)\{", body)]
    assert rules == [".m-only, #mDock, #mSettings, .m-panel, .m-panel-h"]
    assert "#mDock" in _read(STATIC / "style.css")


@pytest.mark.integration
def test_index_serves_mobile_parts_with_version(client: TestClient) -> None:
    html = client.get("/").text
    assert 'id="mDock"' in html
    assert 'id="mSettings"' in html
    assert "__APP_VERSION__" not in html
