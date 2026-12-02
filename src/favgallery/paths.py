"""Resolve runtime paths and the environment variables that point at them."""

from __future__ import annotations

import os
from pathlib import Path

#: Library-root variable names, new name first. The legacy ARCHIVE_* name from
#: before the 2026-06-10 rename is still honoured (Railway may still carry it).
LIBRARY_ROOT_ENV_VARS = ("FAVGALLERY_LIBRARY_ROOT", "ARCHIVE_LIBRARY_ROOT")


def env_first(*names: str) -> str:
    """Return the first non-empty value among the given env var names ("" if none).

    Rename transition (2026-06-10): new FAVGALLERY_* vars take precedence,
    legacy ARCHIVE_* vars keep working until Railway env is migrated.
    """
    for name in names:
        value = os.environ.get(name, "")
        if value:
            return value
    return ""


def library_root_env() -> str:
    """The library root configured in the environment, or "" when unset."""
    return env_first(*LIBRARY_ROOT_ENV_VARS)


def default_library_root() -> Path:
    # ゼロ設定時の既定のライブラリの置き場 (クローンしたリポジトリ直下の
    # ./data/library)。ここは環境変数を見ない。環境変数 (library_root_env) が
    # 設定されていればそちらを優先するのは呼ぶ側 (server._module_level_app /
    # thumbs._thumb_cache_root)。cli.py は --library の既定値にだけ使う。
    return Path.cwd() / "data" / "library"
