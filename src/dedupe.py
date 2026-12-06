"""SQLite-backed 'have I already emailed this listing?' store."""

import sqlite3
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "seen.sqlite"


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS seen ("
        " key TEXT PRIMARY KEY,"
        " first_seen REAL,"
        " title TEXT,"
        " url TEXT)"
    )
    return conn


def filter_new(listings):
    """Return only listings whose dedupe_key is not yet in the DB.

    Does NOT mark them seen — call mark_seen() after a successful email so a
    send failure doesn't silently swallow a listing.
    """
    if not listings:
        return []
    conn = _conn()
    try:
        existing = {row[0] for row in conn.execute("SELECT key FROM seen")}
        return [l for l in listings if l.dedupe_key not in existing]
    finally:
        conn.close()


def mark_seen(listings):
    """Record listings as seen so they aren't emailed again."""
    if not listings:
        return
    conn = _conn()
    try:
        now = time.time()
        conn.executemany(
            "INSERT OR IGNORE INTO seen (key, first_seen, title, url) VALUES (?,?,?,?)",
            [(l.dedupe_key, now, l.title, l.url) for l in listings],
        )
        conn.commit()
    finally:
        conn.close()
