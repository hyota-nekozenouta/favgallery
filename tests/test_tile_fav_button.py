"""一覧のタイルの★ (いいね・フォロー中) を、1 枚表示を開かずに押せるようにした所の静的な回帰テスト。

ブラウザを使わず、配信される CSS / JS の中身だけを見る。見た目と動きは手元の
headless chromium で撮って確かめた (この試験の外)。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "favgallery" / "static"
LIB = STATIC / "lib"
CSS_FILES = (ROOT / "scripts" / "tailwind.input.css", STATIC / "style.css")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _last_mobile_tile_fav_rule(css: str) -> str:
    """767px 以下の @media の中で、最後に出てくるタイル★の規則の中身を返す。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\s+", " ", css)
    hits = re.findall(
        r"\.tile:not\(\[data-book-id\]\) \.fav-btn, ?"
        r"\.tile:not\(\[data-book-id\]\) \.fav-btn\.is-fav ?\{([^}]*)\}",
        css,
    )
    assert hits, "スマホ幅のタイル★を押せるボタンにする規則が無い"
    return hits[-1]


def test_mobile_tile_star_is_a_44px_tappable_button_in_both_css_files() -> None:
    for path in CSS_FILES:
        body = _last_mobile_tile_fav_rule(_read(path))
        assert re.search(r"display: ?flex", body), path.name
        assert re.search(r"width: ?44px", body), path.name
        assert re.search(r"height: ?44px", body), path.name
        assert re.search(r"pointer-events: ?auto", body), path.name


def test_mobile_tile_star_sits_left_of_the_like_button_in_both_css_files() -> None:
    for path in CSS_FILES:
        css = re.sub(r"\s+", " ", _read(path))
        assert re.search(
            r"\.tile:not\(\[data-book-id\]\) \.like-btn ?~ ?\.fav-btn ?\{ ?right: ?56px", css
        ), path.name


def test_new_rules_come_after_the_plan_c_badge_rule() -> None:
    """案 C の「登録済みの印だけ (押せない)」の規則より後に置かないと上書きできない。"""
    for path in CSS_FILES:
        css = _read(path)
        badge = css.index("pointer-events: none")
        new = css.rindex("pointer-events: auto")
        assert badge < new, path.name


def test_tiles_and_reel_items_bind_the_same_toggle_as_the_viewer() -> None:
    posts = _read(LIB / "posts.js")
    lightbox = _read(LIB / "lightbox.js")
    # タイル/リールの★と 1 枚表示の★は同じ関数を呼ぶ
    assert "toggleFavoritePost(state.posts[parseInt(el.dataset.idx, 10)], fb)" in posts
    assert "toggleFavoritePost(state.lb.items[state.lb.pos], lbFav)" in lightbox
    # どちらのタブのタイルにも★を描く (フォロー中は ♥ の後ろ = CSS の ~ で横に並ぶ)
    for fn in ("function tileHtml", "function reelItemHtml"):
        start = posts.index(fn)
        body = posts[start : posts.index("\n}\n", start)]
        assert "favBtnHtml(p)" in body, fn
        assert body.index("${sideBtn}") < body.index("${favBtn}"), fn


def test_toggle_uses_the_same_favorite_api_and_only_likes_when_adding() -> None:
    posts = _read(LIB / "posts.js")
    start = posts.index("export async function toggleFavoritePost")
    body = posts[start : posts.index("\n}\n", start)]
    assert "/favorite?on=${want}" in body
    # フォロー中で入れるときだけ「いいね + 保存」。外すときはもう一度いいねしない
    assert "state.tab === 'timeline' && !p.is_favorite" in body
    assert "aria-pressed" in body


def test_star_markup_reports_its_state() -> None:
    posts = _read(LIB / "posts.js")
    start = posts.index("function favBtnHtml")
    body = posts[start : posts.index("\n}\n", start)]
    assert 'role="button"' in body
    assert 'aria-pressed="${on}"' in body
