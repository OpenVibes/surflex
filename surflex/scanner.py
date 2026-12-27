"""Finds media in library folders and keeps the items table in step with the disk."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import identify, timewords
from .db import DB, SYSTEM, Actor, jdump, now

if TYPE_CHECKING:
    from .changes import Changes

log = logging.getLogger("surflex.scan")

SKIP_DIRS = {"@eaDir", "#recycle", ".Trash", ".Trashes", "$RECYCLE.BIN", "System Volume Information", "node_modules",
             ".git", "lost+found", "Thumbs", ".thumbnails", "extras", "featurettes", "samples", "Sample"}
MIN_VIDEO = 300 * 1024
MIN_PHOTO = 8 * 1024


def item_id(path: str) -> str:
    return hashlib.sha1(path.encode("utf-8", "surrogateescape")).hexdigest()[:12]


class Scanner:
    def __init__(self, db: DB, cache: Path, on_new: Callable[[str], None], on_index: Callable[[str], None],
                 changes: "Changes | None" = None):
        self.db = db
        self.cache = cache
        self.on_new = on_new
        self.on_index = on_index
        self.changes = changes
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

    def scan(self, lib: dict[str, Any], actor: Actor = SYSTEM) -> dict[str, int]:
        if lib["id"] in self.running:
            return {"added": 0, "changed": 0, "missing": 0, "busy": 1}
        self.running.add(lib["id"])
        try:
            return self._scan(lib, actor)
        finally:
            self.running.discard(lib["id"])

    def _scan(self, lib: dict[str, Any], actor: Actor = SYSTEM) -> dict[str, int]:
        from .changes import title_for
        root = Path(lib["path"])
        stats = {"added": 0, "changed": 0, "missing": 0, "back": 0}
        if not root.is_dir():
            self.db.x("UPDATE libraries SET last_scan=?, scan_note=? WHERE id=?",
                      (now(), "Folder not found. Is the drive mounted?", lib["id"]))
            return stats
        known = {r["path"]: r for r in self.db.q(
            "SELECT id, path, size, mtime, missing, title, kind, series, season, episode FROM items WHERE library_id=?",
            (lib["id"],))}
        seen: set[str] = set()
        to_add: list[tuple[Path, os.stat_result]] = []
        to_change: list[tuple[dict[str, Any], os.stat_result]] = []
        to_back: list[dict[str, Any]] = []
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
                    to_add.append((p, st))
                elif row["size"] != st.st_size or abs((row["mtime"] or 0) - st.st_mtime) > 1:
                    to_change.append((row, st))
                elif row["missing"]:
                    to_back.append(row)
        to_miss = [row for sp, row in known.items() if sp not in seen and not row["missing"]]

        ts = now()
        added_info: list[tuple[str, str]] = []
        with self.db.tx():
            # The walk can take minutes, so look at each row again: an upload may have added the file meanwhile, and
            # a title moved to the trash meanwhile (missing=2) must stay there.
            for p, st in to_add:
                if self.db.val("SELECT 1 FROM items WHERE path=?", (str(p),)):
                    continue
                iid = self.add(lib, p, st)
                it = self.db.one("SELECT title, kind, series, season, episode FROM items WHERE id=?", (iid,))
                added_info.append((iid, title_for(it) if it else p.stem))
                stats["added"] += 1
            changed, back, gone = [], [], []
            for row, st in to_change:
                if not self.db.x("UPDATE items SET size=?, mtime=?, missing=0, playable=0, status='new', updated=? "
                                 "WHERE id=? AND missing<>2", (st.st_size, st.st_mtime, ts, row["id"])).rowcount:
                    continue
                changed.append((row, st))
                rid = row["id"]
                self.db.after(lambda r=rid: self.on_new(r))
                stats["changed"] += 1
            for row in to_back:
                if self.db.x("UPDATE items SET missing=0, updated=? WHERE id=? AND missing=1", (ts, row["id"])).rowcount:
                    back.append(row)
                    stats["back"] += 1
            for row in to_miss:
                if self.db.x("UPDATE items SET missing=1, updated=? WHERE id=? AND missing=0", (ts, row["id"])).rowcount:
                    gone.append(row)
                    stats["missing"] += 1
            note = f"{stats['added']} new, {stats['changed']} changed, {stats['missing']} gone"
            self.db.x("UPDATE libraries SET last_scan=?, scan_note=? WHERE id=?", (ts, note, lib["id"]))

            total = stats["added"] + stats["changed"] + stats["missing"] + stats["back"]
            if self.changes and total > 0:
                self._record_scan(lib, stats, added_info, changed, back, gone, actor, ts)
        log.info("scanned %s: %s", lib["name"], note)
        return stats

    def _record_scan(
        self,
        lib: dict[str, Any],
        stats: dict[str, int],
        added_info: list[tuple[str, str]],
        to_change: list[tuple[dict[str, Any], os.stat_result]],
        to_back: list[dict[str, Any]],
        to_miss: list[dict[str, Any]],
        actor: Actor,
        ts: float,
    ) -> None:
        from .changes import title_for
        assert self.changes is not None
        total = stats["added"] + stats["changed"] + stats["missing"] + stats["back"]
        if total == 1:
            if added_info:
                iid, title = added_info[0]
                self.changes.record("title.created", object=f"title:{iid}", title=title,
                                    summary=f"Added in {lib['name']}", actor=actor, library_id=lib["id"],
                                    fetch={"tool": "get_title", "arguments": {"id": iid}}, at=ts)
            elif to_change:
                row = to_change[0][0]
                self.changes.record("title.updated", object=f"title:{row['id']}", title=title_for(row),
                                    summary=f"File updated in {lib['name']}", actor=actor, library_id=lib["id"],
                                    fetch={"tool": "get_title", "arguments": {"id": row["id"]}}, at=ts)
            elif to_back:
                row = to_back[0]
                self.changes.record("title.restored", object=f"title:{row['id']}", title=title_for(row),
                                    summary=f"Back in {lib['name']}", actor=actor, library_id=lib["id"],
                                    fetch={"tool": "get_title", "arguments": {"id": row["id"]}}, at=ts)
            else:
                row = to_miss[0]
                self.changes.record("title.removed", object=f"title:{row['id']}", title=title_for(row),
                                    summary=f"Gone from {lib['name']}", actor=actor, library_id=lib["id"],
                                    fetch=None, at=ts)
            return

        active = [k for k in ("added", "changed", "back", "missing") if stats[k]]
        if active == ["added"]:
            kind = "title.created"
            summary = f"{stats['added']} new titles in {lib['name']}"
            obj = ""
        elif active == ["missing"]:
            kind = "title.removed"
            summary = f"{stats['missing']} titles gone from {lib['name']}"
            obj = ""
        elif active == ["changed"]:
            kind = "title.updated"
            summary = f"{stats['changed']} titles updated in {lib['name']}"
            obj = ""
        elif active == ["back"]:
            kind = "title.restored"
            summary = f"{stats['back']} titles back in {lib['name']}"
            obj = ""
        else:
            parts = [f"{stats[k]} {w}" for k, w in (("added", "new"), ("changed", "changed"),
                                                    ("back", "back"), ("missing", "gone")) if stats[k]]
            kind = "library.scanned"
            summary = ", ".join(parts) + f" in {lib['name']}"
            obj = f"library:{lib['id']}"
        fetch = ({"tool": "list_titles", "arguments": {"from": timewords.iso(ts, self.changes.tz)}}
                 if (stats["added"] or stats["changed"] or stats["back"]) else None)
        self.changes.record(kind, object=obj, title=lib["name"], summary=summary, actor=actor,
                            library_id=lib["id"], fetch=fetch, at=ts)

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
        self.db.after(lambda i=iid: self.on_new(i))
        return iid

    def forget_missing(self, actor: Actor = SYSTEM) -> int:
        from .changes import title_for
        with self.db.tx():
            rows = self.db.q("SELECT id, title, kind, series, season, episode, library_id FROM items WHERE missing=1")
            for r in rows:
                self.db.x("DELETE FROM fts_items WHERE item_id=?", (r["id"],))
                self.db.x("DELETE FROM fts_lines WHERE item_id=?", (r["id"],))
                self.db.x("DELETE FROM items WHERE id=?", (r["id"],))
                if self.changes:
                    self.changes.record("title.purged", object=f"title:{r['id']}", title=title_for(r),
                                        summary="Removed missing file from catalog", actor=actor,
                                        library_id=r["library_id"], tombstone=True, alert=False)
            if self.changes and rows:
                if len(rows) == 1:
                    self.changes.notify("title.purged", object=f"title:{rows[0]['id']}", title=title_for(rows[0]),
                                        summary="Removed missing file from catalog", actor=actor)
                else:
                    self.changes.notify("title.purged", title=f"{len(rows)} titles",
                                        summary=f"Removed {len(rows)} missing files from catalog", actor=actor)
            ids = [r["id"] for r in rows]
            self.db.after(lambda: [shutil.rmtree(self.cache / "items" / i, ignore_errors=True) for i in ids])
        return len(rows)

    def forget_library(self, lib_id: str, actor: Actor = SYSTEM) -> None:
        with self.db.tx():
            lib = self.db.one("SELECT id, name FROM libraries WHERE id=?", (lib_id,))
            rows = self.db.q("SELECT id FROM items WHERE library_id=?", (lib_id,))
            for r in rows:
                self.db.x("DELETE FROM fts_items WHERE item_id=?", (r["id"],))
                self.db.x("DELETE FROM fts_lines WHERE item_id=?", (r["id"],))
            self.db.x("DELETE FROM libraries WHERE id=?", (lib_id,))
            if self.changes and lib:
                self.changes.record("library.deleted", object=f"library:{lib['id']}", title=lib["name"],
                                    summary="Removed library (files on disk untouched)", actor=actor,
                                    admin_only=True, tombstone=True)
            ids = [r["id"] for r in rows]
            self.db.after(lambda: [shutil.rmtree(self.cache / "items" / i, ignore_errors=True) for i in ids])


def new_library_row(name: str, path: str, kind: str, access: str = "everyone") -> dict[str, Any]:
    return {"id": hashlib.sha1(path.encode()).hexdigest()[:8], "name": name.strip()[:60] or Path(path).name,
            "path": path, "kind": kind, "access": access, "created": now()}


def access_value(v: Any) -> str:
    if v in ("everyone", "admins"):
        return v
    if isinstance(v, list):
        return jdump([str(x) for x in v])
    return "everyone"
