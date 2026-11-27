"""database.py — локальная база AnchorBrowser: поисковый индекс, якоря, история."""
import os
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

APP_DIR = Path(os.environ.get("ANCHOR_HOME") or (Path.home() / ".anchorbrowser"))
APP_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = APP_DIR / "anchorbrowser.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS search_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    visits INTEGER NOT NULL DEFAULT 1,
    last_visit REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_index_last ON search_index(last_visit DESC);

CREATE TABLE IF NOT EXISTS anchors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    html TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    visited_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_time ON history(visited_at DESC);
"""


def _like(token: str) -> str:
    """Экранирует спецсимволы LIKE. Токен уже в нижнем регистре."""
    return "%" + token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def make_snippet(text: str, tokens, width: int = 170) -> str:
    low = text.lower()
    pos = -1
    for t in tokens:
        pos = low.find(t.lower())
        if pos >= 0:
            break
    if pos < 0:
        return text[:width].strip()
    start = max(0, pos - width // 3)
    snippet = text[start:start + width].replace("\n", " ").strip()
    return ("…" if start > 0 else "") + snippet + "…"


class Database:
    def __init__(self, path=DB_PATH):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # SQLite LIKE не понимает регистр кириллицы — используем свою функцию lc()
        self._conn.create_function("lc", 1, lambda s: (s or "").lower())
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ---------- служебное ----------
    def _query(self, sql, params=()):
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def _exec(self, sql, params=()):
        with self._lock, self._conn:
            return self._conn.execute(sql, params).lastrowid

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    # ---------- история ----------
    def add_history(self, url: str, title: str):
        self._exec("INSERT INTO history(url, title, visited_at) VALUES (?,?,?)",
                   (url, title or "", self._now()))

    def recent_history(self, limit: int = 50):
        return self._query("SELECT url, title, visited_at FROM history ORDER BY id DESC LIMIT ?", (limit,))

    # ---------- поисковый индекс ----------
    def index_page(self, url: str, title: str, content: str):
        content = re.sub(r"\s+", " ", content or "").strip()[:50000]
        self._exec(
            """INSERT INTO search_index(url, title, content, visits, last_visit)
               VALUES (?,?,?,1,?)
               ON CONFLICT(url) DO UPDATE SET
                   title = excluded.title,
                   content = excluded.content,
                   visits = visits + 1,
                   last_visit = excluded.last_visit""",
            (url, title or "", content, time.time()))

    def search_local(self, query: str, limit: int = 10):
        tokens = [t.lower() for t in re.split(r"\s+", query.strip()) if t]
        if not tokens:
            return []
        one = "(lc(title) LIKE ? ESCAPE '\\' OR lc(content) LIKE ? ESCAPE '\\' OR lc(url) LIKE ? ESCAPE '\\')"
        where = " AND ".join([one] * len(tokens))
        params = []
        for t in tokens:
            p = _like(t)
            params += [p, p, p]
        sql = (f"SELECT url, title, content, visits, last_visit FROM search_index WHERE {where} "
               "ORDER BY (lc(title) LIKE ? ESCAPE '\\') DESC, visits DESC, last_visit DESC LIMIT ?")
        params += [_like(tokens[0]), limit]
        rows = self._query(sql, params)
        for r in rows:
            r["snippet"] = make_snippet(r.pop("content"), tokens)
        return rows

    def top_sites(self, limit: int = 6):
        return self._query(
            "SELECT url, title, visits FROM search_index ORDER BY visits DESC, last_visit DESC LIMIT ?", (limit,))

    # ---------- якоря ----------
    def add_anchor(self, url: str, title: str, html: str, note: str = "") -> int:
        return self._exec(
            "INSERT INTO anchors(url, title, html, note, created_at) VALUES (?,?,?,?,?)",
            (url, title or url, html, note or "", self._now()))

    def list_anchors(self, query: str = ""):
        tokens = [t.lower() for t in re.split(r"\s+", query.strip()) if t]
        sql = "SELECT id, url, title, note, created_at, length(html) AS size FROM anchors"
        params = []
        if tokens:
            one = ("(lc(title) LIKE ? ESCAPE '\\' OR lc(url) LIKE ? ESCAPE '\\' "
                   "OR lc(note) LIKE ? ESCAPE '\\' OR lc(html) LIKE ? ESCAPE '\\')")
            sql += " WHERE " + " AND ".join([one] * len(tokens))
            for t in tokens:
                p = _like(t)
                params += [p, p, p, p]
        sql += " ORDER BY id DESC"
        return self._query(sql, params)

    def get_anchor(self, anchor_id: int):
        rows = self._query("SELECT * FROM anchors WHERE id = ?", (anchor_id,))
        return rows[0] if rows else None

    def delete_anchor(self, anchor_id: int):
        self._exec("DELETE FROM anchors WHERE id = ?", (anchor_id,))

    # ---------- приватность / статистика ----------
    def clear_history_and_index(self):
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM history")
            self._conn.execute("DELETE FROM search_index")
        with self._lock:
            self._conn.execute("VACUUM")

    def stats(self):
        def count(table):
            return self._query(f"SELECT COUNT(*) AS c FROM {table}")[0]["c"]
        return {"indexed": count("search_index"), "anchors": count("anchors"), "history": count("history")}
