"""Tests for favgallery.db."""

from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path

import pytest

from favgallery.db import SCHEMA, Database, TimelinePost


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "x.sqlite")


def _upsert(db: Database, tweet_id: str, num: int) -> None:
    db.upsert_post(
        tweet_id=tweet_id,
        num=num,
        rel_media=f"a/{tweet_id}_{num}.jpg",
        media_type="photo",
        extension="jpg",
        width=1,
        height=1,
        date="2026-01-01 00:00:00",
        author_name="a",
        author_nick="",
        content="",
        favorite_count=0,
        view_count=0,
        sensitive=False,
        lang="ja",
        hashtags=(),
    )


@pytest.mark.unit
def test_all_post_keys_returns_inserted_keys(db: Database) -> None:
    _upsert(db, "1001", 1)
    _upsert(db, "1001", 2)
    assert db.all_post_keys() == {("1001", 1), ("1001", 2)}


@pytest.mark.unit
def test_all_post_keys_empty_when_no_posts(db: Database) -> None:
    assert db.all_post_keys() == set()


@pytest.mark.unit
def test_list_items_migrate_to_post_favorites_once(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute("DROP TABLE post_favorites")
    conn.execute("INSERT INTO lists (name, created_at) VALUES (?, ?)", ("a", 1))
    conn.execute("INSERT INTO lists (name, created_at) VALUES (?, ?)", ("b", 2))
    conn.execute(
        "INSERT INTO list_items (list_id, tweet_id, num, added_at) VALUES (?, ?, ?, ?)",
        (1, "111", 1, 20),
    )
    conn.execute(
        "INSERT INTO list_items (list_id, tweet_id, num, added_at) VALUES (?, ?, ?, ?)",
        (2, "111", 1, 10),
    )
    conn.execute(
        "INSERT INTO list_items (list_id, tweet_id, num, added_at) VALUES (?, ?, ?, ?)",
        (2, "222", 2, 30),
    )
    conn.commit()
    conn.close()

    first = Database(path)
    assert first.favorite_post_keys() == {("111", 1), ("222", 2)}
    assert first.get_setting("favorites_migrated_from_lists") == "1"
    first.toggle_post_favorite("111", 1)
    first.close()

    reopened = Database(path)
    assert reopened.favorite_post_keys() == {("222", 2)}
    reopened.close()


@pytest.mark.unit
def test_remove_item_from_all_lists_clears_leftover_legacy_rows(db: Database) -> None:
    # Legacy named-list rows only exist in old databases now, so seed them raw.
    db._conn.execute("INSERT INTO lists (id, name, created_at) VALUES (1, 'a', 1), (2, 'b', 2)")
    db._conn.execute(
        "INSERT INTO list_items (list_id, tweet_id, num, added_at) VALUES "
        "(1, '111', 1, 10), (2, '111', 1, 11), (2, '111', 2, 12)"
    )
    assert db.remove_item_from_all_lists("111", 1) == 2
    assert db.remove_item_from_all_lists("111", 1) == 0
    remaining = db._conn.execute("SELECT list_id, tweet_id, num FROM list_items").fetchall()
    assert remaining == [(2, "111", 2)]


@pytest.mark.unit
def test_timeline_upsert_replaces(db: Database) -> None:
    p = TimelinePost(
        tweet_id="111",
        num=1,
        fetched_at=10,
        date="2026-05-06 10:00:00",
        author_name="alice",
        author_nick="アリス",
        author_avatar_url="",
        content="hi #cat",
        media_url="https://pbs.twimg.com/media/abc.jpg",
        thumb_url="https://pbs.twimg.com/media/abc.jpg?name=small",
        media_type="photo",
        width=320,
        height=240,
        favorite_count=1,
        view_count=2,
        hashtags=("cat",),
    )
    db.upsert_timeline_post(p)
    db.upsert_timeline_post(dataclasses.replace(p, content="updated"))
    total, posts = db.list_timeline_posts(limit=10, offset=0)
    assert total == 1
    assert posts[0].content == "updated"


@pytest.mark.unit
def test_timeline_listed_newest_first(db: Database) -> None:
    older = TimelinePost(
        tweet_id="1",
        num=1,
        fetched_at=1,
        date="2025-01-01 00:00:00",
        author_name="a",
        author_nick="",
        author_avatar_url="",
        content="",
        media_url="https://pbs.twimg.com/media/a.jpg",
        thumb_url="https://pbs.twimg.com/media/a.jpg",
        media_type="photo",
        width=None,
        height=None,
        favorite_count=0,
        view_count=0,
        hashtags=(),
    )
    newer = TimelinePost(
        tweet_id="2",
        num=1,
        fetched_at=2,
        date="2026-05-06 10:00:00",
        author_name="a",
        author_nick="",
        author_avatar_url="",
        content="",
        media_url="https://pbs.twimg.com/media/b.jpg",
        thumb_url="https://pbs.twimg.com/media/b.jpg",
        media_type="photo",
        width=None,
        height=None,
        favorite_count=0,
        view_count=0,
        hashtags=(),
    )
    db.upsert_timeline_post(older)
    db.upsert_timeline_post(newer)
    _, posts = db.list_timeline_posts(limit=10, offset=0)
    assert posts[0].tweet_id == "2"


# --- Pragmas (Phase 1 / 2026-06-10 perf) -------------------------------------


def test_wal_mode_and_pragmas_enabled(tmp_path: Path) -> None:
    """WAL + NORMAL + busy_timeout: 並行読み書きと再起動耐性のため (perf Phase 1)。"""
    db = Database(tmp_path / "p.sqlite")
    assert db._conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert db._conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert db._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_timeline_media_type_index_exists(tmp_path: Path) -> None:
    """/api/timeline?media_type= の SQL フィルタ用インデックス (perf Phase 1)。"""
    db = Database(tmp_path / "p.sqlite")
    names = {
        r[0]
        for r in db._conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
    }
    assert "timeline_posts_media_type" in names


def test_book_tags_bulk_groups_by_book(tmp_path: Path) -> None:
    """N+1 根治: /api/books 用の一括タグ取得 (perf Phase 1)。"""
    db = Database(tmp_path / "p.sqlite")
    b1 = db.create_book("one", None, 1)
    b2 = db.create_book("two", None, 1)
    b3 = db.create_book("three", None, 1)
    db.set_book_tags(b1.id, ["a", "b"])
    db.set_book_tags(b2.id, ["b"])
    bulk = db.book_tags_bulk()
    assert bulk[b1.id] == ["a", "b"]
    assert bulk[b2.id] == ["b"]
    assert bulk.get(b3.id, []) == []
