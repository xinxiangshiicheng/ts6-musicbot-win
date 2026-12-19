"""Durable playback journal used for verification and rate-limited retries."""

import sqlite3
import time
from pathlib import Path

from audio.resolver import CACHE_ROOT

DB_PATH = Path(CACHE_ROOT) / "playback_history.sqlite3"


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS plays (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            played_at INTEGER NOT NULL,
            source TEXT NOT NULL,
            source_id TEXT,
            bvid TEXT,
            aid INTEGER,
            cid INTEGER,
            title TEXT,
            artist TEXT,
            played_seconds INTEGER NOT NULL,
            duration INTEGER,
            cache_hit INTEGER NOT NULL DEFAULT 0,
            reported INTEGER NOT NULL DEFAULT 0,
            verified INTEGER NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0,
            error TEXT
        )
        """
    )
    return connection


def record_play(track: dict, played_seconds: int) -> int:
    with _connect() as connection:
        cursor = connection.execute(
            """
            INSERT INTO plays (
                played_at, source, source_id, bvid, aid, cid, title, artist,
                played_seconds, duration, cache_hit
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(time.time()),
                str(track.get('source') or ''),
                str(track.get('track_id') or track.get('source_id') or ''),
                str(track.get('_bvid') or ''),
                int(track.get('_aid') or 0),
                int(track.get('_cid') or 0),
                str(track.get('title') or ''),
                str(track.get('uploader') or ''),
                int(played_seconds),
                int(track.get('duration') or 0),
                int(bool(track.get('local_path'))),
            ),
        )
        return int(cursor.lastrowid)


def finish_report(play_id: int, *, reported: bool, verified: bool = False,
                  error: str = '') -> None:
    with _connect() as connection:
        connection.execute(
            """
            UPDATE plays
            SET reported = ?, verified = ?, attempts = attempts + 1, error = ?
            WHERE id = ?
            """,
            (int(reported), int(verified), error[:500], int(play_id)),
        )


def recent_plays(limit: int = 50) -> list[dict]:
    with _connect() as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT * FROM plays ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 500)),),
        ).fetchall()
    return [dict(row) for row in rows]
