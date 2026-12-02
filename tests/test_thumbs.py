"""Tests for favgallery.thumbs and the /thumb route's R2 path.

thumbs.py renders thumbnails twice over — from a local file (disk-cached) and
from raw bytes streamed out of R2 — so these pin the shared contract: a JPEG
no larger than ``size`` on its long side, alpha flattened onto the dark
background, ``None`` for anything Pillow cannot read, and a cache that heals a
truncated (zero-length) entry instead of serving it forever.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from favgallery import thumbs
from favgallery.server import create_app

_BG = (24, 24, 28)  # thumbs.py flattens transparency onto this colour


@pytest.fixture
def cache_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "thumb-cache"
    monkeypatch.setattr(thumbs, "THUMB_CACHE_ROOT", root)
    return root


def _save(path: Path, mode: str = "RGB", size: tuple[int, int] = (800, 600)) -> Path:
    color: object = (10, 120, 200) if mode == "RGB" else (255, 0, 0, 0)
    if mode == "P":
        Image.new("RGB", size, (10, 120, 200)).convert("P").save(path)
    else:
        Image.new(mode, size, color).save(path)
    return path


def _png_bytes(mode: str = "RGB", size: tuple[int, int] = (800, 600)) -> bytes:
    buf = BytesIO()
    color: object = (200, 10, 10) if mode == "RGB" else (255, 0, 0, 0)
    Image.new(mode, size, color).save(buf, "PNG")
    return buf.getvalue()


def _open(data: bytes) -> Image.Image:
    im = Image.open(BytesIO(data))
    im.load()
    return im


def _close_to(pixel: tuple[int, ...], want: tuple[int, int, int], tol: int = 6) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(pixel[:3], want, strict=True))


@pytest.mark.unit
def test_cache_root_sits_next_to_the_configured_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Never inside the library (the R2 sweeps upload-then-delete every .jpg there).
    monkeypatch.setenv("FAVGALLERY_LIBRARY_ROOT", "")
    monkeypatch.setenv("ARCHIVE_LIBRARY_ROOT", str(tmp_path / "library"))  # legacy name
    assert thumbs._thumb_cache_root() == tmp_path / ".thumb-cache"
    monkeypatch.setenv("FAVGALLERY_LIBRARY_ROOT", str(tmp_path / "vol" / "library"))
    assert thumbs._thumb_cache_root() == tmp_path / "vol" / ".thumb-cache"


# --- thumbnail_bytes (local file + disk cache) --------------------------------


@pytest.mark.unit
def test_thumbnail_bytes_returns_bounded_jpeg_and_caches_it(
    tmp_path: Path, cache_root: Path
) -> None:
    src = _save(tmp_path / "a.png")
    data = thumbs.thumbnail_bytes(src, size=200)
    assert data is not None
    im = _open(data)
    assert im.format == "JPEG"
    assert im.size == (200, 150)  # 800x600 scaled to fit 200 on the long side
    cached = list(cache_root.rglob("*.jpg"))
    assert len(cached) == 1
    assert cached[0].read_bytes() == data


@pytest.mark.unit
def test_thumbnail_bytes_serves_a_hit_without_rendering(
    tmp_path: Path, cache_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _save(tmp_path / "a.png")
    first = thumbs.thumbnail_bytes(src, size=200)

    def _boom(*_a: object, **_k: object) -> bytes:
        raise AssertionError("cache hit must not re-render")

    monkeypatch.setattr(thumbs, "_generate_image_thumb", _boom)
    assert thumbs.thumbnail_bytes(src, size=200) == first


@pytest.mark.unit
def test_zero_length_cache_entry_is_regenerated(tmp_path: Path, cache_root: Path) -> None:
    src = _save(tmp_path / "a.png")
    entry = thumbs._cache_key(src, 200)
    entry.parent.mkdir(parents=True)
    entry.write_bytes(b"")  # a write cut short by a crash / full disk
    data = thumbs.thumbnail_bytes(src, size=200)
    assert data
    assert entry.read_bytes() == data


@pytest.mark.unit
def test_thumbnail_bytes_flattens_alpha_onto_dark_background(
    tmp_path: Path, cache_root: Path
) -> None:
    src = _save(tmp_path / "clear.png", mode="RGBA", size=(100, 100))
    im = _open(thumbs.thumbnail_bytes(src, size=64) or b"")
    assert im.mode == "RGB"
    assert _close_to(im.getpixel((32, 32)), _BG)


@pytest.mark.unit
def test_thumbnail_bytes_handles_palette_images(tmp_path: Path, cache_root: Path) -> None:
    src = _save(tmp_path / "pal.png", mode="P", size=(120, 80))
    im = _open(thumbs.thumbnail_bytes(src, size=60) or b"")
    assert im.format == "JPEG"
    assert im.mode == "RGB"
    assert im.size == (60, 40)


@pytest.mark.unit
def test_thumbnail_bytes_none_for_missing_video_or_corrupt(
    tmp_path: Path, cache_root: Path
) -> None:
    assert thumbs.thumbnail_bytes(tmp_path / "missing.jpg") is None
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00 ftypisom")
    assert thumbs.thumbnail_bytes(video) is None
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"definitely not a jpeg")
    assert thumbs.thumbnail_bytes(broken) is None
    assert not list(cache_root.rglob("*.jpg"))  # nothing cached for failures


# --- thumbnail_bytes_from_raw (R2 bytes) ---------------------------------------


@pytest.mark.unit
def test_from_raw_returns_bounded_jpeg() -> None:
    im = _open(thumbs.thumbnail_bytes_from_raw(_png_bytes(), size=100) or b"")
    assert im.format == "JPEG"
    assert im.size == (100, 75)


@pytest.mark.unit
def test_from_raw_flattens_alpha_onto_dark_background() -> None:
    raw = _png_bytes(mode="RGBA", size=(100, 100))
    im = _open(thumbs.thumbnail_bytes_from_raw(raw, size=64) or b"")
    assert im.mode == "RGB"
    assert _close_to(im.getpixel((32, 32)), _BG)


@pytest.mark.unit
def test_from_raw_none_for_non_image_bytes() -> None:
    assert thumbs.thumbnail_bytes_from_raw(b"\x00\x00\x00 ftypisom") is None


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["RGB", "RGBA", "P", "L"])
def test_local_and_r2_paths_render_identical_bytes(
    tmp_path: Path, cache_root: Path, mode: str
) -> None:
    """Both entry points must produce the same JPEG for the same source image."""
    src = tmp_path / f"src-{mode}.png"
    if mode == "P":
        Image.new("RGB", (300, 200), (40, 90, 160)).convert("P").save(src)
    elif mode == "L":
        Image.new("L", (300, 200), 128).save(src)
    else:
        Image.new(mode, (300, 200), (40, 90, 160, 128)[: len(mode)]).save(src)
    assert thumbs.thumbnail_bytes_from_raw(src.read_bytes(), size=150) == (
        thumbs.thumbnail_bytes(src, size=150)
    )


# --- /thumb route: R2 path (local copy already uploaded + deleted) ---------------


@pytest.fixture
def r2_client_and_app(fake_library: Path, cache_root: Path) -> tuple[MagicMock, TestClient]:
    mock_r2 = MagicMock()
    app = create_app(library_root=fake_library, scan_in_background=False, r2_client=mock_r2)
    return mock_r2, TestClient(app)


@pytest.mark.integration
def test_thumb_renders_from_r2_when_local_copy_is_gone(
    fake_library: Path, r2_client_and_app: tuple[MagicMock, TestClient]
) -> None:
    mock_r2, client = r2_client_and_app
    raw = _png_bytes(size=(640, 480))
    mock_r2.stream_object.return_value = (len(raw), "image/png", iter([raw]))
    (fake_library / "alice" / "1001_1.jpg").unlink()

    r = client.get("/thumb/alice/1001_1.jpg?size=100")

    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"].startswith("private")
    assert _open(r.content).size == (100, 75)
    mock_r2.stream_object.assert_called_once_with("alice/1001_1.jpg")


@pytest.mark.integration
def test_thumb_is_404_when_r2_object_is_missing(
    fake_library: Path, r2_client_and_app: tuple[MagicMock, TestClient]
) -> None:
    mock_r2, client = r2_client_and_app
    mock_r2.stream_object.side_effect = RuntimeError("NoSuchKey")
    (fake_library / "alice" / "1001_1.jpg").unlink()

    assert client.get("/thumb/alice/1001_1.jpg").status_code == 404
