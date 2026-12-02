"""Tests for the gallery-dl config builders (favgallery.gallerydl_config).

Regression guard for the recurring cookie-corruption bug: gallery-dl's
``cookies-update`` option defaults to True, which rewrites the live session
cookie jar back to cookies.txt after every extraction. On a datacenter IP
(Railway) X hands back a degraded/short-lived session, so that write-back
silently clobbered the pristine cookie the user pasted via the UI — making
auth "break again" minutes after it was fixed. The sync config must disable
the write-back so the UI stays the single source of truth for X auth.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from favgallery.gallerydl_config import build_sync_config, write_gallerydl_config


@pytest.mark.unit
def test_sync_config_disables_gallery_dl_cookie_writeback() -> None:
    config = build_sync_config(Path("/data/library"), "ffmpeg")
    twitter = config["extractor"]["twitter"]
    # gallery-dl must NOT rewrite cookies.txt with the live (degraded) session jar.
    assert twitter["cookies-update"] is False


@pytest.mark.unit
def test_write_gallerydl_config_leaves_a_matching_file_untouched(tmp_path: Path) -> None:
    library = tmp_path / "library"
    config_path = tmp_path / "config" / "gallery-dl.json"
    write_gallerydl_config(config_path, library)
    assert json.loads(config_path.read_text(encoding="utf-8")) == build_sync_config(
        library, "ffmpeg"
    )
    # Back-date the file: a no-op call must not rewrite it (mtime unchanged).
    os.utime(config_path, (1_000_000_000, 1_000_000_000))
    write_gallerydl_config(config_path, library)
    assert config_path.stat().st_mtime == 1_000_000_000


@pytest.mark.unit
@pytest.mark.parametrize("stale", ["{not json", '{"extractor": {"base-directory": "/old/"}}'])
def test_write_gallerydl_config_rewrites_stale_or_broken_file(tmp_path: Path, stale: str) -> None:
    library = tmp_path / "library"
    config_path = tmp_path / "config" / "gallery-dl.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(stale, encoding="utf-8")
    write_gallerydl_config(config_path, library)
    assert json.loads(config_path.read_text(encoding="utf-8")) == build_sync_config(
        library, "ffmpeg"
    )
