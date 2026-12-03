"""FastAPI app factory: auth middleware, shared state and router wiring.

The route handlers live in ``favgallery.routers``; this module builds the
AppContext they share (DB, R2, gallery-dl runners, index state).
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
import shutil
import threading
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from favgallery import login_session
from favgallery.book_dedup import BookIndexRunner
from favgallery.book_importer import BookImportQueue
from favgallery.context import AppContext
from favgallery.db import Database
from favgallery.dedup import DedupRunner, VisualDedupRunner
from favgallery.gallerydl_config import write_gallerydl_config
from favgallery.http_perf import MediaAwareGZipMiddleware, etag_matches, shell_etag
from favgallery.paths import default_library_root, env_first, library_root_env
from favgallery.proxy import CdnProxy
from favgallery.r2 import R2Client, r2_config_from_env
from favgallery.routers import admin as admin_router
from favgallery.routers import admin_mem as admin_mem_router
from favgallery.routers import books as books_router
from favgallery.routers import cookies as cookies_router
from favgallery.routers import dedup as dedup_router
from favgallery.routers import me as me_router
from favgallery.routers import media as media_router
from favgallery.routers import posts as posts_router
from favgallery.routers import sync as sync_router
from favgallery.routers import timeline as timeline_router
from favgallery.scanner import (
    DEFAULT_LIBRARY,
    Index,
    build_index_from_db,
    ingest_to_db,
)
from favgallery.sync import SyncRunner
from favgallery.timeline import (
    TimelineRefresher,
)


def _write_cookies_from_env(cookies_path: Path) -> None:
    """Seed cookies.txt from the GALLERY_DL_COOKIES env var, **once**.

    Called at startup so Railway Variables can supply cookies without file
    transfers or CLI commands.  Seed-once semantics: an empty / unset var is
    ignored, and an existing cookies.txt is **never overwritten** — so cookies
    set via the in-app UI (POST /api/cookies, written to the persistent volume)
    survive a container restart instead of being clobbered by a now-stale env
    value. The env var only provisions the file on a fresh volume.
    """
    content = os.environ.get("GALLERY_DL_COOKIES", "")
    if not content:
        return
    if cookies_path.exists():
        return  # UI-managed / volume cookies win; don't clobber on restart.
    cookies_path.parent.mkdir(parents=True, exist_ok=True)
    cookies_path.write_text(content, encoding="utf-8")


def _migrate_legacy_cookies(old_path: Path, new_path: Path) -> None:
    """Move a cookies.txt left at the pre-volume-fix location into ``new_path``.

    Earlier builds stored cookies at ``library_root.parent / cookies.txt`` — one
    level *above* the Railway volume mount (``/data/library``) — so the file sat
    on ephemeral container storage and was wiped on every redeploy, silently
    dropping the X-sync auth. The cookie now lives inside ``library_root`` (on
    the volume); move any legacy file so the transition loses nothing. Best
    effort: a cross-device/permission error just means the user re-sets the
    cookie once. Skipped when ``new_path`` already exists (the volume cookie wins).
    """
    if new_path.exists() or not old_path.exists():
        return
    try:
        new_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_path), str(new_path))
    except OSError:
        pass


def _ensure_gallerydl_config(config_path: Path, library_root: Path) -> None:
    """Backwards-compatible shim — see gallerydl_config.write_gallerydl_config."""
    write_gallerydl_config(config_path, library_root)


def _resolve_app_version() -> str:
    """Installed package version — single source of truth is pyproject.toml."""
    try:
        from importlib.metadata import version

        return version("favgallery")
    except Exception:  # PackageNotFoundError 等 — 開発ツリー直実行
        return "dev"


#: Sent as X-App-Version on every response (401 含む) so the deployed version
#: is externally verifiable without credentials (2026-06-10 デプロイ検証盲点).
APP_VERSION = _resolve_app_version()


def _resolve_asset_version(static_dir: Path) -> str:
    """キャッシュバスト用トークン — 配信 static 資産のコンテンツハッシュ。

    `?v=` クエリに使う。Cloudflare が /static/*.js に 4h キャッシュを強制する
    ため、JS/CSS を変えたら URL のキャッシュキーを変える必要がある。

    なぜ app version と分離するか (2026-06-11 ひょーたさん「バージョンバンプは
    ミス」): app version をキャッシュバストの度に上げると、純粋なリファクタでも
    版が上がり SemVer の意味が壊れる。資産トークンは「内容が変わった時だけ」変わる
    べきで、それはコンテンツハッシュが正確に満たす。app version は表示専用に戻す。

    対象は ?v= 付きで参照される style.css + lib/*.js + manifest.webmanifest +
    icons/*.png (index.html 自体は no-cache 配信なのでトークン不要)。ファイル名も
    ハッシュに含めるので、モジュール追加・リネーム・アイコン差し替えでもトークンが
    変わる。内容が同じデプロイでは不変 = 不要な再取得なし。
    """
    h = hashlib.sha256()
    paths: list[Path] = []
    css = static_dir / "style.css"
    if css.exists():
        paths.append(css)
    lib_dir = static_dir / "lib"
    if lib_dir.exists():
        paths.extend(sorted(lib_dir.glob("*.js")))
    manifest = static_dir / "manifest.webmanifest"
    if manifest.exists():
        paths.append(manifest)
    icons_dir = static_dir / "icons"
    if icons_dir.exists():
        paths.extend(sorted(icons_dir.glob("*.png")))
    for p in paths:
        h.update(p.name.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:12]


#: ?v= cache key on versioned asset URLs. Content hash of style.css + lib/*.js,
#: decoupled from APP_VERSION so a pure refactor busts cache WITHOUT a version
#: bump (2026-06-11 ひょーたさん「バージョンバンプはミス」). Changes IFF assets change.
_STATIC_DIR = Path(__file__).resolve().parent / "static"
ASSET_VERSION = _resolve_asset_version(_STATIC_DIR)


def _unauthorized() -> Response:
    """The Basic-auth challenge every rejected request gets."""
    return Response(
        content="Unauthorized",
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="FavGallery"'},
    )


def _basic_credentials_ok(request: Request, auth_user: str, auth_password: str) -> bool:
    """Whether the request carries the configured Basic credentials."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Basic "):
        return False

    try:
        decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
        req_user, req_pass = decoded.split(":", 1)
    except Exception:
        return False

    # bytes で比べる: str の compare_digest は非 ASCII で TypeError (500) になる。
    user_ok = secrets.compare_digest(req_user.encode(), auth_user.encode())
    pass_ok = secrets.compare_digest(req_pass.encode(), auth_password.encode())
    return user_ok and pass_ok


def _make_basic_auth_middleware():
    """Return an HTTP Basic auth middleware if FAVGALLERY_USER/FAVGALLERY_PASSWORD
    (or legacy ARCHIVE_USER/ARCHIVE_PASSWORD) are set.

    When the env vars are absent the middleware is a no-op, so development /
    local self-host use works without configuration.
    Authentication uses secrets.compare_digest to prevent timing attacks.

    Stay signed in (login_session): with FAVGALLERY_SESSION_SECRET set, a
    request that passed Basic gets a signed cookie, and a valid cookie lets
    later requests through without Authorization. Without the secret every
    request needs Basic, as before.
    """

    async def basic_auth_middleware(request: Request, call_next):
        auth_user = env_first("FAVGALLERY_USER", "ARCHIVE_USER")
        auth_password = env_first("FAVGALLERY_PASSWORD", "ARCHIVE_PASSWORD")

        if not auth_user or not auth_password:
            # Auth not configured — pass through (local / dev use).
            return await call_next(request)

        key = login_session.key_from_env(auth_user, auth_password)
        now = login_session.now()
        issued_at = login_session.read_session(request, key, now) if key else None
        if issued_at is None and not _basic_credentials_ok(request, auth_user, auth_password):
            return _unauthorized()

        if login_session.is_cross_site_write(request):
            return login_session.forbidden()
        if login_session.is_logout(request):
            return login_session.logout_response(request)

        response = await call_next(request)
        if key and login_session.should_issue(request, response, issued_at, now):
            login_session.set_session_cookie(response, request, key, now)
        return response

    return basic_auth_middleware


def _register_http_shell_middleware(app: FastAPI) -> None:
    """Version stamp + /static cache policy + gzip (Phase 6 で create_app から分離).

    Outermost middleware (last added runs first): version-stamp every response,
    including the auth middleware's 401s. /static のキャッシュ方針:
    - style.css と lib/*.js は ?v=__ASSET_VERSION__ 付き参照
      (index.html の import map で全 ES モジュールがバージョン付き URL に解決済み・
      Phase 4B 2026-06-10) のため immutable 長期キャッシュ可
    - それ以外の /static (将来のフォントや画像) は no-cache フォールバック

    gzip 圧縮: lib/*.js 計 ~115KB → ~30KB に縮め Railway egress を圧縮
    (v0.6.2 Hobby 超過予防). 素の GZipMiddleware は jpeg/mp4 も圧縮していたので、
    /thumb・/api/media 等の媒体の道は素通しにする (http_perf.MediaAwareGZipMiddleware).
    """
    app.add_middleware(MediaAwareGZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def add_version_header(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-App-Version"] = APP_VERSION
        path = request.url.path
        if path.startswith("/static/"):
            # 成功応答のみ長期キャッシュ可。401 等に immutable を付けると
            # 認証失敗がキャッシュされ続ける事故になりうる (2026-06-10)。
            ok = response.status_code in (200, 304)
            is_versioned_asset = (
                path == "/static/style.css"
                or path.startswith("/static/lib/")
                or path.startswith("/static/icons/")
            )
            if is_versioned_asset and ok:
                # private: /static も認証の内側なので、共有キャッシュ
                # (Cloudflare) に置かせない (audit S-1, 2026-11-13)。
                response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "no-cache"
        return response


def _register_shell_routes(app: FastAPI, static_dir: Path) -> None:
    """SPA シェル配信 + 遠隔診断口 + /static mount (Phase 6 で create_app から分離)."""

    @app.get("/", response_class=HTMLResponse)
    def root(request: Request) -> Response:
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        # 端末側に表示中バージョンを出す (スマホ古キャッシュ診断 / 2026-06-10)
        html = html.replace("__APP_VERSION__", APP_VERSION)
        # 資産 URL の ?v= キャッシュキー。app version とは別トークン (2026-06-11)
        html = html.replace("__ASSET_VERSION__", ASSET_VERSION)
        # no-cache: SPA シェルを端末キャッシュさせない。デプロイ後にスマホが
        # 古い JS を使い回し「直したのに変わらない」が起きた (2026-06-10)。
        # no-cache は「毎回 確かめる」なので ETag を付け、変わっていなければ 304
        # (本文なし) で返す。デプロイで本文が変われば ETag も変わり全文を返す。
        headers = {"Cache-Control": "no-cache", "ETag": shell_etag(html)}
        if etag_matches(request.headers.get("if-none-match"), headers["ETag"]):
            return Response(status_code=304, headers=headers)
        return HTMLResponse(html, headers=headers)

    @app.get("/manifest.webmanifest")
    def pwa_manifest() -> Response:
        """PWA manifest を専用 route で配信 (root 配置 = scope:"/" と整合)。

        StaticFiles 任せだと OS の mimetypes レジストリ依存で MIME がブレるため
        (Windows で application/octet-stream になる既知バグあり)、ここで
        application/manifest+json を明示する。Cache-Control は no-cache —
        index.html と同方針で、デプロイ後は常に最新を取らせる。
        """
        body = (static_dir / "manifest.webmanifest").read_text(encoding="utf-8")
        return Response(
            content=body,
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.post("/api/client-log")
    async def client_log(request: Request) -> Response:
        """端末 (主にスマホ) の JS エラーを受けてサーバーログに出す遠隔診断口。

        DevTools を開けない端末の「押しても何も起きない」を Railway logs から
        特定するため (2026-06-10)。内容は記録するだけ — 解析も保存もしない。
        """
        try:
            body = (await request.body())[:2000].decode("utf-8", errors="replace")
        except Exception:
            body = "<unreadable>"
        logging.getLogger("favgallery.client").warning("client-log: %s", body)
        return Response(status_code=204)

    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")


def create_app(
    library_root: Path = DEFAULT_LIBRARY,
    *,
    scan_in_background: bool = True,
    r2_client: R2Client | None = None,
) -> FastAPI:
    if os.environ.get("FAVGALLERY_TRACEMALLOC") == "1":
        # Opt-in only — tracemalloc adds real overhead, so it stays off unless
        # a memory-reduction investigation explicitly asks for it (see
        # routers/admin_mem.py's tracemalloc_top).
        import tracemalloc

        tracemalloc.start()

    app = FastAPI(title="FavGallery", version=APP_VERSION)
    app.middleware("http")(_make_basic_auth_middleware())

    _register_http_shell_middleware(app)

    # Index is built from DB (persistent). On first run or after sync,
    # local JSON sidecars are ingested into the DB. The frontend polls
    # `scanning=True` via /api/library until the initial load completes.
    state: dict[str, object] = {
        "index": Index(library_root=library_root),
        "scanning": scan_in_background,
    }
    state_lock = threading.Lock()

    app.state.library_root = library_root

    db = Database(library_root / "xlikes.sqlite")
    # cookies.txt lives INSIDE library_root (the Railway volume mount at
    # FAVGALLERY_LIBRARY_ROOT / legacy ARCHIVE_LIBRARY_ROOT), next to the DB,
    # so the UI-set cookie survives redeploys. The old location
    # (library_root.parent) sat above the volume on ephemeral container
    # storage and was wiped on every redeploy.
    cookies_file = library_root / "cookies.txt"
    _migrate_legacy_cookies(library_root.parent / "cookies.txt", cookies_file)
    _write_cookies_from_env(cookies_file)

    # Allow tests / callers to inject an R2 client; otherwise build from env.
    # Production behaviour is unchanged (no injection -> env-derived client).
    if r2_client is None:
        r2_cfg = r2_config_from_env()
        r2_client = R2Client(r2_cfg) if r2_cfg is not None else None
    app.state.r2_client = r2_client
    cdn_proxy = CdnProxy(cookies_file)
    gallerydl_config_path = library_root.parent / "config" / "gallery-dl.json"
    _ensure_gallerydl_config(gallerydl_config_path, library_root)
    # Serialize gallery-dl invocations: prepare_config touches global state.
    # Shared by SyncRunner, TimelineRefresher, and the unliked author fetch so
    # concurrent runs don't trample the config or mix captured log lines.
    gdl_lock = threading.Lock()
    timeline_refresher = TimelineRefresher(db, gallerydl_config_path, gdl_lock=gdl_lock)
    dedup_runner = DedupRunner(db, library_root)
    visual_dedup_runner = VisualDedupRunner(db, library_root)
    book_index_runner = BookIndexRunner(db, library_root, r2_client)
    app.state.db = db
    app.state.cdn_proxy = cdn_proxy
    app.state.timeline_refresher = timeline_refresher
    app.state.dedup_runner = dedup_runner
    app.state.visual_dedup_runner = visual_dedup_runner
    app.state.book_index_runner = book_index_runner

    static_dir = Path(__file__).resolve().parent / "static"

    def _initial_scan() -> None:
        # If DB has posts, build from DB (fast). Ingest local JSON
        # sidecars only if DB is empty (first run or after wipe).
        try:
            existing = db.posts_count()
            if existing == 0:
                ingest_to_db(library_root, db)
            idx = build_index_from_db(db, library_root)
            with state_lock:
                state["index"] = idx
        except Exception:
            import traceback

            traceback.print_exc()
        finally:
            with state_lock:
                state["scanning"] = False

    if scan_in_background:
        threading.Thread(target=_initial_scan, daemon=True).start()
    else:
        _initial_scan()

    # Backfill perceptual fingerprints for existing books so duplicate detection
    # works against the current shelf. start() spawns its own daemon thread and
    # returns immediately; idempotent (only un-indexed books are processed).
    book_index_runner.start()

    _register_shell_routes(app, static_dir)

    def _after_sync() -> None:
        """Settle sync results into the DB/index (must run before added is counted).

        Runs on the sync worker thread, long after create_app has returned, so
        the AppContext built below is always in place by then.
        """
        app.state.context.refresh_index()

    def _on_new_items(added: int) -> None:
        """Run dedup ONLY when the sync actually added items.

        以前は毎同期 (=毎ページロード) で全ライブラリの SHA-256 + imagehash
        走査が無条件に走っていた (20〜90 秒 CPU / 2026-06-10 Phase 2)。
        visual dedup はフロントが毎回 POST していたものをサーバー所有に移管。
        """
        dedup_runner.start()
        visual_dedup_runner.start()

    # SyncRunner shares the same serialization lock so prepare_config calls
    # from concurrent gallery-dl users don't trample each other.
    sync_runner = SyncRunner(
        config_path=gallerydl_config_path,
        db=db,
        gdl_lock=gdl_lock,
        library_root=library_root,
        r2_client=r2_client,
        on_complete=_after_sync,
        on_new_items=_on_new_items,
    )
    app.state.sync_runner = sync_runner

    library_root_resolved = library_root.resolve()

    # Single-flight orchestrator state for /api/me/likes/sync (in routers/me.py).
    # gallery-dl's global config makes parallel runs unsafe, so the me router
    # serializes through this shared state + lock (held on the AppContext).
    me_likes_state: dict[str, object] = {
        "running": False,
        "last_started": None,
        "last_finished": None,
        "last_error": None,
        "last_added": 0,
    }
    me_likes_lock = threading.Lock()

    # --- Books (bookshelf) — handlers live in routers/books.py -------------
    books_dir = "_books"
    book_import_queue = BookImportQueue(
        db=db,
        library_root=library_root,
        r2_client=r2_client,
        books_dir=books_dir,
    )

    # All shared state + collaborators are now constructed; gather them into the
    # AppContext that the extracted routers reach via Depends(get_context).
    app.state.context = AppContext(
        library_root=library_root,
        library_root_resolved=library_root_resolved,
        cookies_file=cookies_file,
        gallerydl_config_path=gallerydl_config_path,
        static_dir=static_dir,
        books_dir=books_dir,
        db=db,
        r2_client=r2_client,
        cdn_proxy=cdn_proxy,
        timeline_refresher=timeline_refresher,
        dedup_runner=dedup_runner,
        visual_dedup_runner=visual_dedup_runner,
        book_index_runner=book_index_runner,
        sync_runner=sync_runner,
        _state=state,
        state_lock=state_lock,
        gdl_lock=gdl_lock,
        me_likes_lock=me_likes_lock,
        me_likes_state=me_likes_state,
        book_import_queue=book_import_queue,
    )

    app.include_router(sync_router.router)
    app.include_router(admin_router.router)
    app.include_router(admin_mem_router.router)
    app.include_router(dedup_router.router)
    app.include_router(posts_router.router)
    app.include_router(media_router.router)
    app.include_router(timeline_router.router)
    app.include_router(me_router.router)
    app.include_router(books_router.router)
    app.include_router(cookies_router.router)

    return app


# ---------------------------------------------------------------------------
# Module-level ASGI app for direct uvicorn invocation:
#   uvicorn favgallery.server:app --host 0.0.0.0 --port $PORT
#
# Library root is resolved from the FAVGALLERY_LIBRARY_ROOT env var when set
# (Railway production; legacy ARCHIVE_LIBRARY_ROOT still works as fallback),
# falling back to paths.default_library_root() (./data/library under the cwd).
# ---------------------------------------------------------------------------
def _module_level_app() -> FastAPI:
    configured = library_root_env()
    library_root = Path(configured) if configured else default_library_root()
    return create_app(library_root=library_root)


app = _module_level_app()
