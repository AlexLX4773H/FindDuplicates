"""
Image and archive hash cache.
Exact-hash fingerprints and perceptual page signatures are stored in one SQLite
file under the cache directory, keyed by item path and a change token built from
file sizes and modification times. An unchanged chapter is not read again.
Set IMAGE_CACHE_DISABLED=1 to bypass it.
"""

import hashlib
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from src.cache_store import resolve_cache_directory

IMAGE_CACHE_FILENAME = "image_hashes.sqlite"
_ARCHIVE_SUFFIXES = {".cbz", ".zip"}
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".bmp"}

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None
_conn_path: Optional[Path] = None


def is_disabled() -> bool:
    return os.getenv("IMAGE_CACHE_DISABLED", "").strip().lower() in ("1", "true", "yes", "on")


def cache_file(cache_dir: Optional[Path] = None) -> Path:
    root = Path(cache_dir) if cache_dir is not None else resolve_cache_directory()
    return root / IMAGE_CACHE_FILENAME


def _connection() -> Optional[sqlite3.Connection]:
    """Open (or reuse) the connection for the configured cache directory. Caller holds _lock."""
    global _conn, _conn_path
    target = cache_file().resolve()
    if _conn is not None and _conn_path == target:
        return _conn
    if _conn is not None:
        try:
            _conn.close()
        except sqlite3.Error:
            pass
        _conn = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(target), check_same_thread=False, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS entries ("
            " path TEXT NOT NULL, kind TEXT NOT NULL, token TEXT NOT NULL, value TEXT NOT NULL,"
            " PRIMARY KEY (path, kind))"
        )
        conn.commit()
    except (sqlite3.Error, OSError):
        return None
    _conn, _conn_path = conn, target
    return _conn


def close() -> None:
    """Close the shared connection so the database files can be deleted."""
    global _conn, _conn_path
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            except sqlite3.Error:
                pass
        _conn = None
        _conn_path = None


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def get(path: str, kind: str, token: str) -> Optional[str]:
    """Cached value when the stored token still matches, else None."""
    if is_disabled() or not token:
        return None
    with _lock:
        conn = _connection()
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT token, value FROM entries WHERE path = ? AND kind = ?",
                (_key(path), kind),
            ).fetchone()
        except sqlite3.Error:
            return None
    if row and row[0] == token:
        return row[1]
    return None


def put(path: str, kind: str, token: str, value: str) -> None:
    if is_disabled() or not token or value is None:
        return
    with _lock:
        conn = _connection()
        if conn is None:
            return
        try:
            conn.execute(
                "INSERT OR REPLACE INTO entries (path, kind, token, value) VALUES (?, ?, ?, ?)",
                (_key(path), kind, token, value),
            )
            conn.commit()
        except sqlite3.Error:
            pass


def content_token(item_path: str) -> Optional[str]:
    """
    Change token read from file metadata only.
    Archives: size and mtime of the archive.
    Folders: names, sizes, and mtimes of every image under the folder, so a page
    replaced in place changes the token even when the folder mtime does not.
    """
    p = Path(item_path)
    try:
        if p.is_file():
            st = p.stat()
            return f"f|{st.st_size}|{getattr(st, 'st_mtime_ns', int(st.st_mtime * 1e9))}"
        if not p.is_dir():
            return None
        digest = hashlib.sha1()
        entries = []
        for dirpath, dirnames, filenames in os.walk(p):
            dirnames[:] = [d for d in dirnames if d != "__MACOSX"]
            for name in filenames:
                if Path(name).suffix.lower() not in _IMAGE_EXTENSIONS or name.startswith("._"):
                    continue
                full = Path(dirpath) / name
                try:
                    st = full.stat()
                except OSError:
                    continue
                rel = full.relative_to(p).as_posix()
                entries.append(f"{rel}|{st.st_size}|{getattr(st, 'st_mtime_ns', int(st.st_mtime * 1e9))}")
        for line in sorted(entries):
            digest.update(line.encode("utf-8", errors="replace"))
            digest.update(b"\n")
        return f"d|{len(entries)}|{digest.hexdigest()}"
    except OSError:
        return None


def summary(cache_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Entry count and on-disk size of the database files."""
    db = cache_file(cache_dir)
    size = 0
    files = 0
    for candidate in db.parent.glob(IMAGE_CACHE_FILENAME + "*") if db.parent.exists() else []:
        try:
            size += candidate.stat().st_size
            files += 1
        except OSError:
            continue
    entries = 0
    if db.exists():
        try:
            conn = sqlite3.connect(str(db), timeout=5)
            try:
                entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            entries = 0
    return {"path": str(db), "exists": db.exists(), "file_count": files, "entry_count": entries, "size_bytes": size}
