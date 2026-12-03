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


# ---- 12/3 夜: いいね + 保存が失敗した時 / 上の段のボタンが帯に隠れる時 ----


def _fn_body(src: str, head: str) -> str:
    start = src.index(head)
    return src[start : src.index("\n}\n", start)]


def test_like_and_save_reports_its_outcome_on_every_path() -> None:
    """★が成否で分かれるために、いいね + 保存は通った道ごとに結果を返す。"""
    body = _fn_body(_read(LIB / "posts.js"), "export async function likeAndSavePost")
    assert "liked: !!d.liked" in body
    assert "saved: !!d.saved" in body
    # 通信の失敗 (catch) も「いいねできなかった」として返す
    catch = body[body.index("} catch (e) {") :]
    assert "return { liked: false, saved: false" in catch


def test_star_stops_before_favoriting_when_like_and_save_fails() -> None:
    """フォロー中で★: いいね + 保存が失敗したら、お気に入りの API を呼ばずに戻る。"""
    body = _fn_body(_read(LIB / "posts.js"), "export async function toggleFavoritePost")
    call = body.index("await likeAndSavePost(p, dummy)")
    check = body.index("if (!res.liked || !res.saved) {")
    favorite = body.index("/favorite?on=${want}")
    assert call < check < favorite
    branch = body[check : body.index("const want")]
    # 失敗の道は登録へ進まずに抜ける
    assert "return;" in branch
    assert "fetch(" not in branch


def test_failed_star_returns_to_unpressed_look_and_shows_a_notice() -> None:
    """失敗の時は★を押す前 (未登録) の見た目に戻し、今のトーストで知らせる。"""
    body = _fn_body(_read(LIB / "posts.js"), "export async function toggleFavoritePost")
    check = body.index("if (!res.liked || !res.saved) {")
    branch = body[check : body.index("const want")]
    assert "btn.classList.remove('is-fav')" in branch
    assert "setAttribute('aria-pressed', 'false')" in branch
    assert "btn.title = 'お気に入りに追加'" in branch
    # 同じ投稿の他の★ (一覧・リール・1 枚表示) も p.is_favorite (未登録のまま) にそろえる
    assert "syncFavButtons(p)" in branch
    assert "showNotice(" in branch
    assert "kind: 'error'" in branch
    assert "お気に入りには入れていません" in branch
    # p.is_favorite は書き換えない (登録の答えを受けた時だけ書く)
    assert "p.is_favorite =" not in branch


def test_heart_callers_keep_ignoring_the_like_and_save_result() -> None:
    """♥ (タイル・未いいねの一覧) の動きは変えない: 返り値を使わずに呼ぶまま。"""
    posts = _read(LIB / "posts.js")
    assert "  await likeAndSavePost(p, btn);" in posts
    assert "await likeAndSavePost(state.unliked.items[i], lb);" in posts


def test_mobile_grid_leaves_room_for_the_floating_band_in_both_css_files() -> None:
    """スマホ幅: 一覧の上に帯の高さ分の余白を取り、上の段の★/♥ を帯の下に出す。"""
    for path in CSS_FILES:
        css = re.sub(r"/\*.*?\*/", "", _read(path), flags=re.S)
        css = re.sub(r"\s+", " ", css)
        assert re.search(
            r"@media \(max-width: 767px\) ?\{ ?#grid:not\(\.reel-mode\) ?\{ ?"
            r"padding-top: ?var\(--m-band-h, ?calc\(56px \+ env\(safe-area-inset-top, ?0px\)\)\)",
            css,
        ), path.name
        # 作者で絞った帯が出ている時は二重に空けない
        assert re.search(
            r"#authorHeader:not\(\.hidden\) ?~ ?#grid:not\(\.reel-mode\) ?\{ ?padding-top: ?0", css
        ), path.name


def test_band_height_is_measured_into_the_css_variable() -> None:
    main = _read(LIB / "main.js")
    body = _fn_body(main, "function syncBandHeight")
    assert "'--m-band-h'" in body
    assert "paddingBottom" in body
    assert "new ResizeObserver(syncBandHeight).observe($('#mainHeader'))" in main
