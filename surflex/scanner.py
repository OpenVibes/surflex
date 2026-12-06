"""Finds media in library folders and keeps the items table in step with the disk."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Callable

from . import identify
from .db import DB, jdump, now

log = logging.getLogger("surflex.scan")

SKIP_DIRS = {"@eaDir", "#recycle", ".Trash", ".Trashes", "$RECYCLE.BIN", "System Volume Information", "node_modules",
             ".git", "lost+found", "Thumbs", ".thumbnails", "extras", "featurettes", "samples", "Sample"}
MIN_VIDEO = 300 * 1024
MIN_PHOTO = 8 * 1024


def item_id(path: str) -> str:
    return hashlib.sha1(path.encode("utf-8", "surrogateescape")).hexdigest()[:12]


class Scanner:
    def __init__(self, db: DB, cache: Path, on_new: Callable[[str], None], on_index: Callable[[str], None]):
        self.db = db
        self.cache = cache
        self.on_new = on_new
        self.on_index = on_index
        self._lock = threading.Lock()
        self.running: set[str] = set()

    def wanted(self, lib_kind: str, path: Path) -> str | None:
        k = identify.kind_for_ext(path)
        if k is None or path.name.startswith("."):
            return None
        if lib_kind == "photos" and k != "photo":
            return None
        if lib_kind in ("movies", "videos") and k != "video":
            return None
        try:
            size = path.stat().st_size
        except OSError:
            return None
        if size < (MIN_PHOTO if k == "photo" else MIN_VIDEO):
            return None
        if k == "video" and "sample" in path.stem.lower() and size < 300 * 1024 * 1024:
            return None
        return k

    def scan(self, lib: dict[str, Any]) -> dict[str, int]:
        if lib["id"] in self.running:
            return {"added": 0, "changed": 0, "missing": 0, "busy": 1}
        self.running.add(lib["id"])
        try:
            return self._scan(lib)
        finally:
            self.running.discard(lib["id"])

    def _scan(self, lib: dict[str, Any]) -> dict[str, int]:
        root = Path(lib["path"])
        stats = {"added": 0, "changed": 0, "missing": 0, "back": 0}
        if not root.is_dir():
            self.db.x("UPDATE libraries SET last_scan=?, scan_note=? WHERE id=?",
                      (now(), "Folder not found. Is the drive mounted?", lib["id"]))
            return stats
        known = {r["path"]: r for r in self.db.q("SELECT id, path, size, mtime, missing FROM items WHERE library_id=?",
                                                  (lib["id"],))}
        seen: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
            for name in sorted(filenames):
                p = Path(dirpath) / name
                if not self.wanted(lib["kind"], p):
                    continue
                sp = str(p)
                seen.add(sp)
                st = p.stat()
                row = known.get(sp)
                if row is None:
                    self.add(lib, p, st)
                    stats["added"] += 1
                elif row["size"] != st.st_size or abs((row["mtime"] or 0) - st.st_mtime) > 1:
                    self.db.x("UPDATE items SET size=?, mtime=?, missing=0, playable=0, status='new' WHERE id=?",
                              (st.st_size, st.st_mtime, row["id"]))
                    self.on_new(row["id"])
                    stats["changed"] += 1
                elif row["missing"]:
                    self.db.x("UPDATE items SET missing=0 WHERE id=?", (row["id"],))
                    stats["back"] += 1
        for sp, row in known.items():
            if sp not in seen and not row["missing"]:
                self.db.x("UPDATE items SET missing=1 WHERE id=?", (row["id"],))
                stats["missing"] += 1
        note = f"{stats['added']} new, {stats['changed']} changed, {stats['missing']} gone"
        self.db.x("UPDATE libraries SET last_scan=?, scan_note=? WHERE id=?", (now(), note, lib["id"]))
        log.info("scanned %s: %s", lib["name"], note)
        return stats

    def add(self, lib: dict[str, Any], p: Path, st: os.stat_result | None = None) -> str:
        st = st or p.stat()
        sp = str(p)
        existing = self.db.one("SELECT id FROM items WHERE path=?", (sp,))
        if existing:
            self.db.x("UPDATE items SET missing=0 WHERE id=?", (existing["id"],))
            return existing["id"]
        iid, n = item_id(sp), 1
        while self.db.val("SELECT 1 FROM items WHERE id=?", (iid,)):  # the old one is in the trash
            iid, n = item_id(f"{sp}#{n}"), n + 1
        info = identify.parse(p.relative_to(lib["path"]) if p.is_relative_to(lib["path"]) else p, lib["kind"])
        f = identify.fields(info)  # parse() already applies the library's kind
        f.update(id=iid, library_id=lib["id"], path=sp, size=st.st_size, mtime=st.st_mtime, status="new",
                 rel=str(p.relative_to(lib["path"])) if p.is_relative_to(lib["path"]) else p.name,
                 taken=info["taken"] or (st.st_mtime if f["kind"] == "video" else None), added=now(), updated=now())
        cols = ", ".join(f)
        self.db.x(f"INSERT INTO items({cols}) VALUES({', '.join('?' * len(f))}) "
                  "ON CONFLICT(path) DO UPDATE SET missing=0, size=excluded.size, mtime=excluded.mtime",
                  tuple(f.values()))
        self.on_index(iid)
        self.on_new(iid)
        return iid

    def forget_missing(self) -> int:
        rows = self.db.q("SELECT id FROM items WHERE missing=1")
        for r in rows:
            shutil.rmtree(self.cache / "items" / r["id"], ignore_errors=True)
            self.db.x("DELETE FROM fts_items WHERE item_id=?", (r["id"],))
            self.db.x("DELETE FROM fts_lines WHERE item_id=?", (r["id"],))
            self.db.x("DELETE FROM items WHERE id=?", (r["id"],))
        return len(rows)

    def forget_library(self, lib_id: str) -> None:
        for r in self.db.q("SELECT id FROM items WHERE library_id=?", (lib_id,)):
            shutil.rmtree(self.cache / "items" / r["id"], ignore_errors=True)
            self.db.x("DELETE FROM fts_items WHERE item_id=?", (r["id"],))
            self.db.x("DELETE FROM fts_lines WHERE item_id=?", (r["id"],))
        self.db.x("DELETE FROM libraries WHERE id=?", (lib_id,))


def new_library_row(name: str, path: str, kind: str, access: str = "everyone") -> dict[str, Any]:
    return {"id": hashlib.sha1(path.encode()).hexdigest()[:8], "name": name.strip()[:60] or Path(path).name,
            "path": path, "kind": kind, "access": access, "created": now()}


def access_value(v: Any) -> str:
    if v in ("everyone", "admins"):
        return v
    if isinstance(v, list):
        return jdump([str(x) for x in v])
    return "everyone"
