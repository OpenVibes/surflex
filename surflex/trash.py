"""The trash. Deleting a title moves its original file and everything Surflex made from it aside for
SURFLEX_TRASH_DAYS (30 by default), so it can be put back; after that the server deletes it for good.

A trashed title lives in two places on disk, each on the same drive as before, so moving is instant:
  <library>/.surflex-trash/<entry>/<item>/<file name>   the original file
  <cache>/trash/<entry>/<item>/                          streaming copies, previews, subtitles
Its rows stay in the database (watch history, transcript, picture vectors) with missing=2, which hides
them everywhere, until it is restored or deleted for good."""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import threading
from pathlib import Path
from typing import Any

from .db import DB, Invalid, NotFound, jdump, jload, now

log = logging.getLogger("surflex.trash")

TRASHED = 2
TRASH_DIR = ".surflex-trash"
DAY = 86400


def _prune_empty(folder: Path, stop: Path) -> None:
    """Remove folders left empty by a move, up to (not including) the library folder."""
    try:
        folder, stop = folder.resolve(), stop.resolve()
    except OSError:
        return
    while folder != stop and stop in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _free_path(db: DB, p: Path) -> Path:
    """p, or "name (restored).ext", "name (restored 2).ext"… when p is taken on disk or in the database."""
    n, out = 1, p
    while out.exists() or db.val("SELECT 1 FROM items WHERE path=?", (str(out),)):
        out = p.with_name(f"{p.stem} (restored{'' if n == 1 else f' {n}'}){p.suffix}")
        n += 1
    return out


class Trash:
    def __init__(self, db: DB, cache: Path, days: int, queue: Any = None, on_index: Any = None,
                 measure: Any = None):
        self.db = db
        self.cache = Path(cache)
        self.days = days
        self.queue = queue
        self.on_index = on_index or (lambda _id: None)
        self.measure = measure or (lambda _id: None)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ helpers

    def _lib(self, library_id: str) -> dict[str, Any] | None:
        return self.db.one("SELECT * FROM libraries WHERE id=?", (library_id,))

    def check_writable(self, items: list[dict[str, Any]]) -> None:
        """Refuse before anything moves when Surflex can't move one of the files."""
        for it in items:
            p = Path(it["path"])
            if not p.exists():
                continue
            lib = self._lib(it["library_id"])
            root = Path(lib["path"]) if lib else p.parent
            if not os.access(p.parent, os.W_OK) or not os.access(root, os.W_OK):
                raise Invalid(f"Surflex can't move files in the “{lib['name'] if lib else root}” library: its folder "
                              "is read-only for the server. Make it writable (SURFLEX_MEDIA_MODE=rw), then try again.")

    def _thumb(self, entry_dir: Path, items: list[dict[str, Any]]) -> str | None:
        """Keep one small picture so the Trash page can show what it is."""
        for it in items:
            art = jload(it["art"], {})
            d = self.cache / "items" / it["id"]
            for rel in (("art/backdrop-card.jpg" if art.get("backdrop") else None),
                        ("art/still-card.jpg" if art.get("still") else None), "photo/thumb.webp"):
                if rel and (d / rel).is_file():
                    name = "thumb" + Path(rel).suffix
                    entry_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(d / rel, entry_dir / name)
                    return name
        return None

    # ------------------------------------------------------------------ moving in

    def put(self, items: list[dict[str, Any]], kind: str, title: str, subtitle: str = "",
            user_id: str | None = None) -> dict[str, Any]:
        items = [it for it in items if it["missing"] != TRASHED]
        if not items:
            raise NotFound("Nothing to delete.")
        self.check_writable(items)
        eid = secrets.token_hex(6)
        cache_dir = self.cache / "trash" / eid
        with self._lock:
            thumb = self._thumb(cache_dir, items)
            done: list[dict[str, Any]] = []
            error: Exception | None = None
            for it in items:
                try:
                    done.append(self._move_in(eid, it))
                except Exception as e:  # noqa: BLE001 - keep what moved, report the rest
                    log.exception("moving %s to the trash failed", it["path"])
                    error = e
                    break
            if not done:
                shutil.rmtree(cache_dir, ignore_errors=True)
                raise Invalid(f"Couldn't move it to the trash: {error}")
            total = sum((d["size"] or 0) + (d["disk"] or 0) for d in done)
            row = {"id": eid, "kind": kind, "title": title[:200], "subtitle": subtitle[:200], "items": jdump(done),
                   "user_id": user_id, "deleted": now(), "purge_at": now() + self.days * DAY, "bytes": total,
                   "thumb": thumb}
            self.db.x("INSERT INTO trash(id, kind, title, subtitle, items, user_id, deleted, purge_at, bytes, thumb) "
                      "VALUES(:id,:kind,:title,:subtitle,:items,:user_id,:deleted,:purge_at,:bytes,:thumb)", row)
        out = self.out(row)
        if error:
            out["partial"] = f"{len(done)} of {len(items)} moved; the rest failed: {error}"
        return out

    def _move_in(self, eid: str, it: dict[str, Any]) -> dict[str, Any]:
        iid = it["id"]
        jobs = self.db.q("SELECT stage, state FROM jobs WHERE item_id=? AND state IN ('queued','running','waiting') "
                         "ORDER BY id", (iid,))
        resume = jobs[0]["stage"] if jobs else None
        # Hide it first, so the queue and the catalogue stop touching it while files move.
        self.db.x("UPDATE items SET missing=? WHERE id=?", (TRASHED, iid))
        self.db.x("DELETE FROM jobs WHERE item_id=? AND state<>'running'", (iid,))
        rec = {"id": iid, "title": it["title"], "kind": it["kind"], "library_id": it["library_id"],
               "path": it["path"], "rel": it["rel"], "trash": None, "cache": None, "resume": resume,
               "size": it["size"] or 0, "disk": it["disk"] or 0, "was_missing": it["missing"]}
        src = Path(it["path"])
        moved_file: Path | None = None
        try:
            lib = self._lib(it["library_id"])
            if src.exists():
                root = Path(lib["path"]) if lib else src.parent
                dest = root / TRASH_DIR / eid / iid / src.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                moved_file = dest
                rec["trash"] = str(dest)
                _prune_empty(src.parent, root)
            cdir = self.cache / "items" / iid
            if cdir.exists():
                cdest = self.cache / "trash" / eid / iid
                cdest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(cdir), str(cdest))
                rec["cache"] = str(cdest)
        except Exception:
            if moved_file and moved_file.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(moved_file), str(src))
            self.db.x("UPDATE items SET missing=? WHERE id=?", (it["missing"], iid))
            raise
        if moved_file:
            self.db.x("UPDATE items SET path=? WHERE id=?", (str(moved_file), iid))
        self.db.x("DELETE FROM fts_items WHERE item_id=?", (iid,))
        return rec

    # ------------------------------------------------------------------ moving out

    def restore(self, eid: str) -> dict[str, Any]:
        with self._lock:
            e = self.db.one("SELECT * FROM trash WHERE id=?", (eid,))
            if not e:
                raise NotFound("That's no longer in the trash.")
            back, renamed, failed = 0, [], []
            for rec in jload(e["items"], []):
                try:
                    name = self._move_out(rec)
                    back += 1
                    if name:
                        renamed.append(name)
                except Exception as x:  # noqa: BLE001
                    log.exception("restoring %s failed", rec["path"])
                    failed.append(f"{rec['title']}: {x}")
            if failed and not back:
                raise Invalid("Couldn't put it back. " + "; ".join(failed))
            self.db.x("DELETE FROM trash WHERE id=?", (eid,))
            self._clean_dirs(e)
        return {"restored": back, "renamed": renamed, "failed": failed}

    def _move_out(self, rec: dict[str, Any]) -> str | None:
        iid = rec["id"]
        it = self.db.one("SELECT * FROM items WHERE id=?", (iid,))
        if not it:
            raise NotFound("its library was removed")
        renamed = None
        path = Path(it["path"])
        if rec.get("trash") and Path(rec["trash"]).exists():
            target = _free_path(self.db, Path(rec["path"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(rec["trash"], str(target))
            path = target
            if target != Path(rec["path"]):
                renamed = target.name
        cdir = self.cache / "items" / iid
        if rec.get("cache") and Path(rec["cache"]).exists():
            if cdir.exists():  # a job that was running when it was deleted made a fresh one
                shutil.rmtree(cdir, ignore_errors=True)
            cdir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(rec["cache"], str(cdir))
        rel = rec.get("rel") or it["rel"]
        if renamed:
            rel = str(Path(rel).with_name(renamed))
        missing = 0 if path.exists() else 1
        self.db.x("UPDATE items SET path=?, rel=?, missing=? WHERE id=?", (str(path), rel, missing, iid))
        self.on_index(iid)
        if self.queue and (rec.get("resume") or it["status"] in ("new", "processing")):
            self.queue.process(iid, rec.get("resume"))
        try:
            self.measure(iid)
        except Exception:  # noqa: BLE001 - only the storage figure would be stale
            pass
        return renamed

    # ------------------------------------------------------------------ deleting for good

    def purge(self, eid: str) -> dict[str, Any]:
        with self._lock:
            e = self.db.one("SELECT * FROM trash WHERE id=?", (eid,))
            if not e:
                raise NotFound("That's no longer in the trash.")
            freed = 0
            for rec in jload(e["items"], []):
                if rec.get("trash") and Path(rec["trash"]).exists():
                    freed += Path(rec["trash"]).stat().st_size
                    Path(rec["trash"]).unlink()
                if rec.get("cache"):
                    from .media import tree_size
                    freed += tree_size(Path(rec["cache"])) if Path(rec["cache"]).exists() else 0
                    shutil.rmtree(rec["cache"], ignore_errors=True)
                # only the row this entry hid: a file put back in the same place later is a different item
                if self.db.val("SELECT missing FROM items WHERE id=?", (rec["id"],)) == TRASHED:
                    self.db.x("DELETE FROM fts_items WHERE item_id=?", (rec["id"],))
                    self.db.x("DELETE FROM fts_lines WHERE item_id=?", (rec["id"],))
                    self.db.x("DELETE FROM items WHERE id=?", (rec["id"],))
            self.db.x("DELETE FROM trash WHERE id=?", (eid,))
            self._clean_dirs(e)
        log.info("deleted for good: %s (%d bytes)", e["title"], freed)
        return {"freed": freed, "title": e["title"]}

    def purge_due(self) -> int:
        n = 0
        for e in self.db.q("SELECT id FROM trash WHERE purge_at <= ?", (now(),)):
            try:
                self.purge(e["id"])
                n += 1
            except Exception:  # noqa: BLE001 - try the others, and this one again next time
                log.exception("emptying trash entry %s failed", e["id"])
        return n

    def _clean_dirs(self, e: dict[str, Any]) -> None:
        shutil.rmtree(self.cache / "trash" / e["id"], ignore_errors=True)
        roots = set()
        for rec in jload(e["items"], []):
            if rec.get("trash"):
                p = Path(rec["trash"])
                # <root>/.surflex-trash/<entry>/<item>/<file>
                roots.add(p.parent.parent.parent)
        for t in roots:
            if t.name == TRASH_DIR:
                shutil.rmtree(t / e["id"], ignore_errors=True)
                try:
                    t.rmdir()  # only when nothing else is in the trash
                except OSError:
                    pass

    # ------------------------------------------------------------------ views

    def out(self, e: dict[str, Any]) -> dict[str, Any]:
        recs = jload(e["items"], [])
        left = max(0.0, (e["purge_at"] - now()) / DAY)
        return {"id": e["id"], "kind": e["kind"], "title": e["title"], "subtitle": e["subtitle"],
                "count": len(recs), "deleted": e["deleted"], "purge_at": e["purge_at"], "days_left": int(left + 0.999),
                "bytes": e["bytes"], "thumb": f"trash/{e['id']}/{e['thumb']}" if e["thumb"] else None,
                "files": [Path(r["path"]).name for r in recs]}

    def list(self) -> list[dict[str, Any]]:
        rows = self.db.q("SELECT t.*, u.name by_name FROM trash t LEFT JOIN users u ON u.id=t.user_id "
                         "ORDER BY t.deleted DESC")
        out = []
        for r in rows:
            o = self.out(r)
            o["by"] = r["by_name"] or ""
            out.append(o)
        return out

    def summary(self) -> dict[str, int]:
        r = self.db.one("SELECT COUNT(*) n, COALESCE(SUM(bytes),0) b FROM trash") or {}
        return {"count": r.get("n") or 0, "bytes": r.get("b") or 0, "days": self.days}
