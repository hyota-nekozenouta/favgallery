"""HTTP 配信の速さの部品: 媒体を避ける gzip と、SPA シェルの ETag / 304。

server.py の _register_http_shell_middleware / _register_shell_routes から使う。

- MediaAwareGZipMiddleware: Starlette の GZipMiddleware は minimum_size 以上で
  content-type が text/event-stream 以外の応答を *すべて* 圧縮する。/thumb の JPEG や
  /api/media・/media の画像・動画 (FileResponse) も例外ではなく、既に圧縮済みの
  バイト列を毎回 gzip -9 にかけていた (実写の JPEG では 0〜1% しか縮まない)。
  サーバーの CPU を食い、FileResponse は Content-Length の無い chunked 応答になる。
  媒体の道だけ素通しにし、HTML / CSS / JS / JSON はこれまでどおり圧縮する。
- shell_etag / etag_matches: index.html は no-cache (毎回 再検証) なのに ETag が
  無く、再訪のたびに全文を取り直していた。ETag を付けて 304 で返せるようにする。
"""

from __future__ import annotations

import hashlib

from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

#: 応答の本体が圧縮済みの媒体 (JPEG / PNG / WebP / MP4 / WebM …) になる道。
INCOMPRESSIBLE_PATH_PREFIXES: tuple[str, ...] = (
    "/thumb/",
    "/api/media/",
    "/media/",
    "/api/timeline/proxy",
    "/static/icons/",
)


class MediaAwareGZipMiddleware:
    """GZipMiddleware と同じ働きで、媒体の道 (``skip_prefixes``) だけ圧縮しない。"""

    def __init__(
        self,
        app: ASGIApp,
        minimum_size: int = 1024,
        skip_prefixes: tuple[str, ...] = INCOMPRESSIBLE_PATH_PREFIXES,
    ) -> None:
        self.app = app
        self.skip_prefixes = tuple(skip_prefixes)
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path", "").startswith(self.skip_prefixes):
            await self.app(scope, receive, send)
            return
        await self._gzip(scope, receive, send)


def shell_etag(body: str) -> str:
    """配信する HTML 本文から作る弱い ETag。

    弱い (W/) にするのは、同じ本文が gzip の有無で別のバイト列になるため。
    Cloudflare も応答を圧縮し直すときは強い ETag を外すが、弱い ETag は残す。
    """
    return 'W/"' + hashlib.sha256(body.encode("utf-8")).hexdigest()[:20] + '"'


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """If-None-Match が ``etag`` に当たるか (弱い比較・カンマ区切り・``*`` に対応)。"""
    if not if_none_match:
        return False
    want = etag.removeprefix("W/")
    for tag in if_none_match.split(","):
        tag = tag.strip()
        if tag == "*" or tag.removeprefix("W/") == want:
            return True
    return False
