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
from typing import TYPE_CHECKING, Any

from . import timewords
from .db import DB, SYSTEM, Actor, Invalid, NotFound, jdump, jload, now

if TYPE_CHECKING:
    from .changes import Changes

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
                 measure: Any = None, tz: str = "UTC", changes: "Changes | None" = None):
        self.db = db
        self.cache = Path(cache)
        self.days = days
        self.queue = queue
        self.on_index = on_index or (lambda _id: None)
        self.measure = measure or (lambda _id: None)
        self.tz = timewords.zone(tz)
        self.changes = changes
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
            user_id: str | None = None, actor: Actor | None = None, audit_detail: str | None = None) -> dict[str, Any]:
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
                    done.append(self._move_files_in(eid, it))
                except Exception as e:  # noqa: BLE001 - keep what moved, report the rest
                    log.exception("moving %s to the trash failed", it["path"])
                    error = e
                    break
            if not done:
                shutil.rmtree(cache_dir, ignore_errors=True)
                raise Invalid(f"Couldn't move it to the trash: {error}")
            total = sum((d["size"] or 0) + (d["disk"] or 0) for d in done)
            ts = now()
            row = {"id": eid, "kind": kind, "title": title[:200], "subtitle": subtitle[:200], "items": jdump(done),
                   "user_id": user_id, "deleted": ts, "purge_at": ts + self.days * DAY, "bytes": total,
                   "thumb": thumb}
            try:
                with self.db.tx():
                    for rec in done:
                        if rec["trash"]:
                            self.db.x("UPDATE items SET missing=?, path=? WHERE id=?", (TRASHED, rec["trash"], rec["id"]))
                        else:
                            self.db.x("UPDATE items SET missing=? WHERE id=?", (TRASHED, rec["id"]))
                        self.db.x("DELETE FROM jobs WHERE item_id=? AND state<>'running'", (rec["id"],))
                        self.db.x("DELETE FROM fts_items WHERE item_id=?", (rec["id"],))
                    self.db.x("INSERT INTO trash(id, kind, title, subtitle, items, user_id, deleted, purge_at, bytes, thumb) "
                              "VALUES(:id,:kind,:title,:subtitle,:items,:user_id,:deleted,:purge_at,:bytes,:thumb)", row)
                    if user_id and audit_detail is not None:
                        self.db.x("INSERT INTO audit(at, user_id, action, detail, ip, seen) VALUES(?,?,?,?,?,1)",
                                  (ts, user_id, "moved to the trash", audit_detail[:300], ""))
                    if self.changes:
                        libs = {d["library_id"] for d in done if d.get("library_id")}
                        lib_id = next(iter(libs)) if len(libs) == 1 else None
                        obj = (f"show:{items[0]['series_key']}" if kind == "show" and items[0].get("series_key")
                               else f"title:{done[0]['id']}")
                        ckind = "show.deleted" if kind == "show" else "title.deleted"
                        summary = f"Moved to the trash ({subtitle})" if kind == "show" and subtitle else "Moved to the trash"
                        self.changes.record(ckind, object=obj, title=row["title"], summary=summary,
                                            actor=actor or SYSTEM, library_id=lib_id, admin_only=lib_id is None,
                                            fetch=None, at=ts)
            except BaseException:
                for rec in done:
                    if rec.get("trash") and Path(rec["trash"]).exists():
                        Path(rec["path"]).parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(rec["trash"], rec["path"])
                    if rec.get("cache") and Path(rec["cache"]).exists():
                        cdir = self.cache / "items" / rec["id"]
                        cdir.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(rec["cache"], str(cdir))
                    self.db.x("UPDATE items SET missing=? WHERE id=?", (rec["was_missing"], rec["id"]))
                self._clean_dirs(row)
                raise
        out = self.out(row)
        if error:
            out["partial"] = f"{len(done)} of {len(items)} moved; the rest failed: {error}"
        return out

    def _move_files_in(self, eid: str, it: dict[str, Any]) -> dict[str, Any]:
        iid = it["id"]
        jobs = self.db.q("SELECT stage, state FROM jobs WHERE item_id=? AND state IN ('queued','running','waiting') "
                         "ORDER BY id", (iid,))
        resume = jobs[0]["stage"] if jobs else None
        rec = {"id": iid, "title": it["title"], "kind": it["kind"], "library_id": it["library_id"],
               "path": it["path"], "rel": it["rel"], "trash": None, "cache": None, "resume": resume,
               "size": it["size"] or 0, "disk": it["disk"] or 0, "was_missing": it["missing"]}
        src = Path(it["path"])
        moved_file: Path | None = None
        # Hide it first, so the queue and the catalogue stop touching it while files move.
        self.db.x("UPDATE items SET missing=? WHERE id=?", (TRASHED, iid))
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
        return rec

    # ------------------------------------------------------------------ moving out

    def restore(self, eid: str, user_id: str | None = None, actor: Actor | None = None) -> dict[str, Any]:
        with self._lock:
            e = self.db.one("SELECT * FROM trash WHERE id=?", (eid,))
            if not e:
                raise NotFound("That's no longer in the trash.")
            recs = jload(e["items"], [])
            moved: list[tuple[dict[str, Any], Path, str, str | None, bool, Path | None, Path | None]] = []
            renamed: list[str] = []
            failed: list[str] = []
            for rec in recs:
                try:
                    moved.append(self._move_files_out(rec))
                    if moved[-1][3]:
                        renamed.append(moved[-1][3])
                except Exception as x:  # noqa: BLE001
                    log.exception("restoring %s failed", rec["path"])
                    failed.append(f"{rec['title']}: {x}")
            if failed and not moved:
                raise Invalid("Couldn't put it back. " + "; ".join(failed))
            ts = now()
            try:
                with self.db.tx():
                    to_process: list[tuple[str, str | None]] = []
                    restored_ids: list[str] = []
                    for rec, path, rel, _ren, _c, _src_t, _src_c in moved:
                        iid = rec["id"]
                        it = self.db.one("SELECT status FROM items WHERE id=?", (iid,))
                        missing = 0 if path.exists() else 1
                        self.db.x("UPDATE items SET path=?, rel=?, missing=?, updated=? WHERE id=?",
                                  (str(path), rel, missing, ts, iid))
                        self.on_index(iid)
                        restored_ids.append(iid)
                        if self.queue and (rec.get("resume") or (it and it["status"] in ("new", "processing"))):
                            to_process.append((iid, rec.get("resume")))
                    self.db.x("DELETE FROM trash WHERE id=?", (eid,))
                    if user_id:
                        self.db.x("INSERT INTO audit(at, user_id, action, detail, ip, seen) VALUES(?,?,?,?,?,1)",
                                  (ts, user_id, "restored from the trash", e["title"][:300], ""))
                    if self.changes:
                        libs = {rec["library_id"] for rec, *_ in moved if rec.get("library_id")}
                        lib_id = next(iter(libs)) if len(libs) == 1 else None
                        first_id = restored_ids[0] if restored_ids else ""
                        if e["kind"] == "show":
                            sk = self.db.val("SELECT series_key FROM items WHERE id=?", (first_id,)) if first_id else ""
                            obj = f"show:{sk}" if sk else ""
                            fetch = {"tool": "get_show", "arguments": {"show": sk}} if sk else None
                            ckind = "show.restored"
                        else:
                            obj = f"title:{first_id}" if first_id else ""
                            fetch = {"tool": "get_title", "arguments": {"id": first_id}} if first_id else None
                            ckind = "title.restored"
                        self.changes.record(ckind, object=obj, title=e["title"], summary="Restored from the trash",
                                            actor=actor or SYSTEM, library_id=lib_id, admin_only=lib_id is None,
                                            fetch=fetch, at=ts)

                    def _post_restore() -> None:
                        self._clean_dirs(e)
                        for iid, stage in to_process:
                            self.queue.process(iid, stage)
                        for iid in restored_ids:
                            try:
                                self.measure(iid)
                            except Exception:  # noqa: BLE001 - only the storage figure would be stale
                                pass

                    self.db.after(_post_restore)
            except BaseException:
                for rec, path, _rel, _ren, moved_cache, src_t, src_c in moved:
                    if src_t and path.exists():
                        src_t.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(path), str(src_t))
                    if moved_cache and src_c:
                        cdir = self.cache / "items" / rec["id"]
                        if cdir.exists():
                            src_c.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(cdir), str(src_c))
                raise
        return {"restored": len(moved), "renamed": renamed, "failed": failed}

    def _move_files_out(self, rec: dict[str, Any]) -> tuple[dict[str, Any], Path, str, str | None, bool, Path | None, Path | None]:
        iid = rec["id"]
        it = self.db.one("SELECT * FROM items WHERE id=?", (iid,))
        if not it:
            raise NotFound("its library was removed")
        renamed = None
        path = Path(it["path"])
        src_trash: Path | None = None
        if rec.get("trash") and Path(rec["trash"]).exists():
            target = _free_path(self.db, Path(rec["path"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(rec["trash"], str(target))
            src_trash = Path(rec["trash"])
            path = target
            if target != Path(rec["path"]):
                renamed = target.name
        cdir = self.cache / "items" / iid
        moved_cache = False
        src_cache: Path | None = None
        if rec.get("cache") and Path(rec["cache"]).exists():
            if cdir.exists():  # a job that was running when it was deleted made a fresh one
                shutil.rmtree(cdir, ignore_errors=True)
            cdir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(rec["cache"], str(cdir))
            moved_cache = True
            src_cache = Path(rec["cache"])
        rel = rec.get("rel") or it["rel"]
        if renamed:
            rel = str(Path(rel).with_name(renamed))
        return rec, path, rel, renamed, moved_cache, src_trash, src_cache

    # ------------------------------------------------------------------ deleting for good

    def purge(self, eid: str, user_id: str | None = None, actor: Actor | None = None, alert: bool = True) -> dict[str, Any]:
        with self._lock:
            return self._purge_locked(eid, user_id=user_id, actor=actor, alert=alert)

    def _purge_locked(self, eid: str, user_id: str | None = None, actor: Actor | None = None,
                      alert: bool = True) -> dict[str, Any]:
        e = self.db.one("SELECT * FROM trash WHERE id=?", (eid,))
        if not e:
            raise NotFound("That's no longer in the trash.")
        recs = jload(e["items"], [])
        from .media import tree_size
        freed = 0
        files_to_unlink: list[Path] = []
        caches_to_rm: list[Path] = []
        for rec in recs:
            if rec.get("trash") and Path(rec["trash"]).exists():
                p = Path(rec["trash"])
                freed += p.stat().st_size
                files_to_unlink.append(p)
            if rec.get("cache"):
                cp = Path(rec["cache"])
                if cp.exists():
                    freed += tree_size(cp)
                    caches_to_rm.append(cp)
        ts = now()
        with self.db.tx():
            for rec in recs:
                # only the row this entry hid: a file put back in the same place later is a different item
                if self.db.val("SELECT missing FROM items WHERE id=?", (rec["id"],)) == TRASHED:
                    self.db.x("DELETE FROM fts_items WHERE item_id=?", (rec["id"],))
                    self.db.x("DELETE FROM fts_lines WHERE item_id=?", (rec["id"],))
                    self.db.x("DELETE FROM items WHERE id=?", (rec["id"],))
            self.db.x("DELETE FROM trash WHERE id=?", (eid,))
            if user_id:
                self.db.x("INSERT INTO audit(at, user_id, action, detail, ip, seen) VALUES(?,?,?,?,?,1)",
                          (ts, user_id, "deleted for good", e["title"][:300], ""))
            if self.changes:
                libs = {rec.get("library_id") for rec in recs if rec.get("library_id")}
                lib_id = next(iter(libs)) if len(libs) == 1 else None
                obj = f"title:{recs[0]['id']}" if recs and e["kind"] != "show" else ""
                ckind = "show.purged" if e["kind"] == "show" else "title.purged"
                self.changes.record(ckind, object=obj, title=e["title"], summary="Deleted for good",
                                    actor=actor or SYSTEM, library_id=lib_id, admin_only=lib_id is None,
                                    tombstone=True, alert=alert, fetch=None, at=ts)

            def _remove_files() -> None:
                for p in files_to_unlink:
                    p.unlink(missing_ok=True)
                for cp in caches_to_rm:
                    shutil.rmtree(cp, ignore_errors=True)
                self._clean_dirs(e)

            self.db.after(_remove_files)
        log.info("deleted for good: %s (%d bytes)", e["title"], freed)
        return {"freed": freed, "title": e["title"]}

    def empty(self, user_id: str | None = None, actor: Actor | None = None) -> dict[str, int]:
        with self._lock:
            n, freed = 0, 0
            ts = now()
            with self.db.tx():
                entries = self.db.q("SELECT id, title FROM trash")
                for e in entries:
                    freed += self._purge_locked(e["id"], user_id=None, actor=actor, alert=False)["freed"]
                    n += 1
                if user_id:
                    self.db.x("INSERT INTO audit(at, user_id, action, detail, ip, seen) VALUES(?,?,?,?,?,1)",
                              (ts, user_id, "emptied the trash", f"{n} titles", ""))
                if self.changes and n > 0:
                    if n == 1:
                        self.changes.notify("title.purged", title=entries[0]["title"],
                                            summary="Deleted for good", actor=actor or SYSTEM, at=ts)
                    else:
                        self.changes.notify("title.purged", title=f"{n} titles",
                                            summary=f"Emptied the trash ({n} titles)", actor=actor or SYSTEM, at=ts)
        return {"deleted": n, "freed": freed}

    def purge_due(self) -> int:
        due = self.db.q("SELECT id, title FROM trash WHERE purge_at <= ?", (now(),))
        n = 0
        single = len(due) == 1
        for e in due:
            try:
                self.purge(e["id"], actor=SYSTEM, alert=single)
                n += 1
            except Exception:  # noqa: BLE001 - try the others, and this one again next time
                log.exception("emptying trash entry %s failed", e["id"])
        if self.changes and n > 1:
            with self.db.tx():
                self.changes.notify("title.purged", title=f"{n} titles",
                                    summary=f"Removed {n} expired trash entries", actor=SYSTEM)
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
                "count": len(recs), "deleted": e["deleted"], "deleted_at": timewords.iso(e["deleted"], self.tz),
                "purge_at": e["purge_at"], "days_left": int(left + 0.999),
                "bytes": e["bytes"], "thumb": f"trash/{e['id']}/{e['thumb']}" if e["thumb"] else None,
                "files": [Path(r["path"]).name for r in recs]}

    def list(self, from_: str | None = None, to: str | None = None, by: str | None = None) -> list[dict[str, Any]]:
        conds, targs = timewords.within(from_, to, by, self.tz, created="t.deleted", updated="t.deleted")
        where = f"WHERE {' AND '.join(conds)} " if conds else ""
        rows = self.db.q(f"SELECT t.*, u.name by_name FROM trash t LEFT JOIN users u ON u.id=t.user_id "
                         f"{where}ORDER BY t.deleted DESC", tuple(targs))
        out = []
        for r in rows:
            o = self.out(r)
            o["by"] = r["by_name"] or ""
            out.append(o)
        return out

    def summary(self) -> dict[str, int]:
        r = self.db.one("SELECT COUNT(*) n, COALESCE(SUM(bytes),0) b FROM trash") or {}
        return {"count": r.get("n") or 0, "bytes": r.get("b") or 0, "days": self.days}
