"""SQLite storage: one file, WAL mode, a connection per thread."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from .notify import init_outbox

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  password TEXT,
  role TEXT NOT NULL DEFAULT 'member',          -- owner | admin | member
  disabled INTEGER NOT NULL DEFAULT 0,
  totp_secret TEXT,
  totp_on INTEGER NOT NULL DEFAULT 0,
  recovery TEXT NOT NULL DEFAULT '[]',          -- hashed one-time recovery codes
  media_epoch INTEGER NOT NULL DEFAULT 0,       -- bumping it voids every signed media link
  prefs TEXT NOT NULL DEFAULT '{}',
  created REAL, last_login REAL
);

CREATE TABLE IF NOT EXISTS tokens(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,                           -- session | key
  name TEXT NOT NULL DEFAULT '',
  prefix TEXT NOT NULL,
  hash TEXT UNIQUE NOT NULL,
  scope TEXT NOT NULL DEFAULT 'full',           -- full | read
  created REAL, last_used REAL, expires REAL, ip TEXT, agent TEXT
);
CREATE INDEX IF NOT EXISTS tokens_user ON tokens(user_id);

CREATE TABLE IF NOT EXISTS invites(
  id TEXT PRIMARY KEY,
  hash TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL,                           -- invite | reset
  email TEXT, role TEXT, user_id TEXT, created_by TEXT,
  created REAL, expires REAL, used REAL
);

CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL NOT NULL, user_id TEXT, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', ip TEXT
);

CREATE TABLE IF NOT EXISTS libraries(
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  path TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL DEFAULT 'auto',            -- auto | movies | videos | photos
  access TEXT NOT NULL DEFAULT 'everyone',      -- everyone | admins | JSON list of user ids
  created REAL, last_scan REAL, scan_note TEXT
);

CREATE TABLE IF NOT EXISTS items(
  id TEXT PRIMARY KEY,
  library_id TEXT NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,                           -- movie | episode | video | photo
  path TEXT UNIQUE NOT NULL,
  rel TEXT NOT NULL DEFAULT '',
  size INTEGER, mtime REAL, missing INTEGER NOT NULL DEFAULT 0,  -- 0 here, 1 gone from disk, 2 in the trash
  title TEXT NOT NULL DEFAULT '', sort_title TEXT NOT NULL DEFAULT '', year INTEGER,
  title_key TEXT NOT NULL DEFAULT '', edition TEXT NOT NULL DEFAULT '', quality INTEGER NOT NULL DEFAULT 0,
  overview TEXT NOT NULL DEFAULT '', overview_src TEXT NOT NULL DEFAULT '',
  genres TEXT NOT NULL DEFAULT '[]', tags TEXT NOT NULL DEFAULT '[]', keywords TEXT NOT NULL DEFAULT '[]',
  mood TEXT NOT NULL DEFAULT '', maturity TEXT NOT NULL DEFAULT '', people TEXT NOT NULL DEFAULT '[]',
  duration REAL, width INTEGER, height INTEGER, vcodec TEXT, hdr INTEGER NOT NULL DEFAULT 0,
  audio TEXT NOT NULL DEFAULT '[]', subs TEXT NOT NULL DEFAULT '[]', taken REAL,
  accent TEXT, best_t REAL, art TEXT NOT NULL DEFAULT '{}', emb BLOB,
  status TEXT NOT NULL DEFAULT 'new',           -- new | processing | ready | error
  playable INTEGER NOT NULL DEFAULT 0,
  stages TEXT NOT NULL DEFAULT '{}', locked TEXT NOT NULL DEFAULT '[]', error TEXT,
  tmdb TEXT, added REAL, updated REAL,
  series TEXT NOT NULL DEFAULT '', series_key TEXT NOT NULL DEFAULT '', season INTEGER, episode INTEGER,
  disk INTEGER NOT NULL DEFAULT 0              -- bytes this item's streams, stills and subtitles take
);
CREATE INDEX IF NOT EXISTS items_kind ON items(kind, missing);
CREATE INDEX IF NOT EXISTS items_title_key ON items(title_key);
CREATE INDEX IF NOT EXISTS items_lib ON items(library_id);

CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  stage TEXT NOT NULL, lane TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'queued',         -- queued | running | done | failed | skipped
  progress REAL NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '',
  created REAL, started REAL, finished REAL, error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, lane);
CREATE INDEX IF NOT EXISTS jobs_item ON jobs(item_id);

CREATE TABLE IF NOT EXISTS frames(
  item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  t REAL NOT NULL, file TEXT NOT NULL, score REAL NOT NULL DEFAULT 0, emb BLOB,
  PRIMARY KEY(item_id, t)
);

CREATE TABLE IF NOT EXISTS transcripts(
  item_id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
  source TEXT NOT NULL, lang TEXT, cues TEXT NOT NULL DEFAULT '[]'
);

CREATE VIRTUAL TABLE IF NOT EXISTS fts_items USING fts5(item_id UNINDEXED, title, overview, tags, tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_lines USING fts5(item_id UNINDEXED, t UNINDEXED, text, tokenize='unicode61 remove_diacritics 2');

CREATE TABLE IF NOT EXISTS progress(
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  position REAL NOT NULL DEFAULT 0, duration REAL, finished INTEGER NOT NULL DEFAULT 0,
  plays INTEGER NOT NULL DEFAULT 0, updated REAL,
  PRIMARY KEY(user_id, item_id)
);
CREATE TABLE IF NOT EXISTS mylist(
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  added REAL, PRIMARY KEY(user_id, item_id)
);
CREATE TABLE IF NOT EXISTS ratings(
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  value INTEGER NOT NULL, updated REAL, PRIMARY KEY(user_id, item_id)
);
CREATE TABLE IF NOT EXISTS uploads(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
  received INTEGER NOT NULL DEFAULT 0, created REAL, done REAL,
  library_id TEXT, folder TEXT NOT NULL DEFAULT ''  -- where it goes; no library = the Uploads library
);
CREATE TABLE IF NOT EXISTS trash(
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,                           -- movie | episode | video | photo | show
  title TEXT NOT NULL, subtitle TEXT NOT NULL DEFAULT '',
  items TEXT NOT NULL DEFAULT '[]',             -- [{id, path (original), trash (moved file), cache, ...}]
  user_id TEXT, deleted REAL NOT NULL, purge_at REAL NOT NULL,
  bytes INTEGER NOT NULL DEFAULT 0, thumb TEXT
);
CREATE TABLE IF NOT EXISTS changes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL NOT NULL,
  kind TEXT NOT NULL,
  object TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  actor_type TEXT NOT NULL DEFAULT 'app',
  actor_name TEXT NOT NULL DEFAULT '',
  actor_via TEXT NOT NULL DEFAULT 'system',
  library_id TEXT,
  admin_only INTEGER NOT NULL DEFAULT 0,
  tombstone INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS changes_at ON changes(at, id);
"""


@dataclass(frozen=True)
class Actor:
    type: str                                     # me | agent | app
    name: str
    via: str                                      # web | phone | api | mcp | system | ""


SYSTEM = Actor("app", "Surflex", "system")


class SurflexError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message: str = "", **extra: Any):
        super().__init__(message)
        self.message = message
        self.extra = extra


class Invalid(SurflexError):
    status = 400
    code = "invalid"


class Unauthorized(SurflexError):
    status = 401
    code = "unauthorized"


class Forbidden(SurflexError):
    status = 403
    code = "forbidden"


class NotFound(SurflexError):
    status = 404
    code = "not_found"


class Conflict(SurflexError):
    status = 409
    code = "conflict"


class TooMany(SurflexError):
    status = 429
    code = "too_many_attempts"


def now() -> float:
    return time.time()


def jload(v: Any, default: Any = None) -> Any:
    if v is None or v == "":
        return default
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return default


def jdump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


# Columns added after the first release, so databases made by an older version get them too.
ADDED_COLUMNS = {
    "items": [("series", "TEXT NOT NULL DEFAULT ''"), ("series_key", "TEXT NOT NULL DEFAULT ''"),
              ("season", "INTEGER"), ("episode", "INTEGER"), ("disk", "INTEGER NOT NULL DEFAULT 0")],
    "uploads": [("library_id", "TEXT"), ("folder", "TEXT NOT NULL DEFAULT ''")],
    "jobs": [("only", "INTEGER NOT NULL DEFAULT 0")],  # 1 = run just this stage, not the ones after it
    "libraries": [("updated_at", "REAL")],
    "audit": [("seen", "INTEGER")],
}


def _migrate(c: sqlite3.Connection) -> None:
    for table, cols in ADDED_COLUMNS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        for name, decl in cols:
            if name not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
    c.execute("CREATE INDEX IF NOT EXISTS items_series ON items(series_key, season, episode)")


class DB:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._local = threading.local()
        c = sqlite3.connect(self.path, timeout=30)
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        init_outbox(c)
        _migrate(c)
        c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema', ?)", (str(SCHEMA_VERSION),))
        c.commit()
        c.close()

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.c = c
            self._local.after = []
        return c

    def after(self, fn: Callable[[], Any]) -> None:
        """Run `fn` once the open transaction commits (never, if it rolls back); immediately if none."""
        if self.conn().in_transaction:
            self._local.after.append(fn)
        else:
            fn()

    def q(self, sql: str, args: tuple | list | dict = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple | list | dict = ()) -> dict[str, Any] | None:
        r = self.conn().execute(sql, args).fetchone()
        return dict(r) if r else None

    def val(self, sql: str, args: tuple | list | dict = (), default: Any = None) -> Any:
        r = self.conn().execute(sql, args).fetchone()
        return r[0] if r and r[0] is not None else default

    def x(self, sql: str, args: tuple | list | dict = ()) -> sqlite3.Cursor:
        return self.conn().execute(sql, args)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        c = self.conn()
        if c.in_transaction:
            yield c
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            self._local.after = []
            c.execute("ROLLBACK")
            raise
        done, self._local.after = self._local.after, []
        for fn in done:
            fn()

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        return self.val("SELECT value FROM meta WHERE key=?", (key,), default)

    def set_meta(self, key: str, value: str) -> None:
        self.x("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, value))
