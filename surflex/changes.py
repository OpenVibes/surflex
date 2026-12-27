"""`changes`: what happened in the media libraries, in the words of docs/CHANGES.md.

Records added, edited, removed/trashed/purged titles, library changes, and finished metadata runs.
Watch history, progress, ratings, and My List are private and never appear here or in alerts.
File paths never appear here or in alerts.
"""

from __future__ import annotations

import posixpath
import re
import time
from typing import TYPE_CHECKING, Any, Iterable

from . import timewords
from .db import DB, SYSTEM, Actor, Invalid, jload, now

if TYPE_CHECKING:
    from .catalog import Catalog
    from .notify import Notifier

APP = "surflex"
KEPT_DAYS = 30
CHUNK = 300


def _clean(text: str, limit: int = 200) -> str:
    return " ".join((text or "").split())[:limit]


def wanted(kinds: str | Iterable[str] | None) -> list[str]:
    names = kinds.split(",") if isinstance(kinds, str) else kinds or []
    clean = [k.strip().lower().removeprefix(APP + ".") for k in names if k and k.strip()]
    return [f"{APP}.{k}" for k in clean if k != APP]


def title_for(it: dict[str, Any]) -> str:
    if it.get("kind") == "episode" and it.get("series"):
        s, e = it.get("season") or 1, it.get("episode") or 0
        ep = f"S{s:02d}E{e:02d}"
        return f"{it['series']} {ep} {it['title']}".strip()
    return str(it.get("title") or "")


def edited_summary(old: dict[str, Any], new: dict[str, Any]) -> str:
    """Short description of what a metadata edit changed, or '' if nothing changed."""
    said: list[str] = []
    if "title" in new and new["title"] != old.get("title"):
        said.append(f"Renamed, was {old.get('title') or ''}")
    labels = {
        "year": "year", "overview": "synopsis", "genres": "genres",
        "kind": "kind", "series": "series", "season": "season", "episode": "episode",
    }
    rest = [label for k, label in labels.items() if k in new and new[k] != old.get(k)]
    if rest:
        said.append("Changed " + ", ".join(rest))
    if not said and "locked" in new and new["locked"] != old.get("locked"):
        said.append("Updated locked fields")
    return ", ".join(said)


def library_summary(old: dict[str, Any], new: dict[str, Any]) -> str:
    said: list[str] = []
    if "name" in new and new["name"] != old.get("name"):
        said.append(f"Renamed, was {old.get('name') or ''}")
    rest = [k for k in ("kind", "access") if k in new and new[k] != old.get(k)]
    if rest:
        said.append("Changed " + ", ".join(rest))
    return ", ".join(said)


class Changes:
    def __init__(self, db: DB, tz: str = "UTC", notifier: "Notifier | None" = None) -> None:
        self.db = db
        self.tz = timewords.zone(tz)
        self.notifier = notifier

    def record(
        self,
        kind: str,
        *,
        object: str = "",  # noqa: A002
        title: str = "",
        summary: str = "",
        actor: Actor = SYSTEM,
        library_id: str | None = None,
        admin_only: bool = False,
        tombstone: bool = False,
        alert: bool = True,
        fetch: dict[str, Any] | None = None,
        at: float | None = None,
    ) -> int:
        ts = now() if at is None else at
        full = kind if kind.startswith(APP + ".") else f"{APP}.{kind}"
        clean_title = _clean(title, 200)
        clean_summary = _clean(summary, 200)
        cur = self.db.x(
            "INSERT INTO changes(at, kind, object, title, summary, actor_type, actor_name, actor_via, "
            "library_id, admin_only, tombstone) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                ts, full, (object or "")[:128], clean_title, clean_summary,
                actor.type, (actor.name or "")[:80], actor.via,
                library_id, 1 if admin_only else 0, 1 if tombstone else 0,
            ),
        )
        cid = int(cur.lastrowid)
        if alert:
            self.notify(full, object=object, title=clean_title, summary=clean_summary,
                        actor=actor, fetch=fetch, at=ts)
        return cid

    def notify(
        self,
        kind: str,
        *,
        object: str = "",  # noqa: A002
        title: str = "",
        summary: str = "",
        actor: Actor = SYSTEM,
        fetch: dict[str, Any] | None = None,
        at: float | None = None,
    ) -> None:
        if not self.notifier or not self.notifier.enabled:
            return
        ts = now() if at is None else at
        full = kind if kind.startswith(APP + ".") else f"{APP}.{kind}"
        if title and summary and not summary.lower().startswith(title.lower()):
            line = f"{title}: {summary}"
        else:
            line = summary or title or full
        self.notifier.enqueue(
            self.db.conn(),
            kind=full,
            object=object,
            summary=_clean(line, 200),
            actor={"type": actor.type, "name": actor.name, "via": actor.via},
            needs="info",
            fetch=fetch,
            at=timewords.iso(ts, self.tz),
        )
        self.db.after(self.notifier.wake)

    # ------------------------------------------------------------------ import from older versions

    def fill(self) -> None:
        """Import media-related rows from `audit` written by an older version (`seen IS NULL`)."""
        with self.db.tx():
            rows = self.db.q(
                "SELECT a.*, u.name u_name, u.email u_email FROM audit a "
                "LEFT JOIN users u ON u.id=a.user_id WHERE a.seen IS NULL ORDER BY a.id"
            )
            for r in rows:
                self._from_audit(r)
            if rows:
                self.db.x("UPDATE audit SET seen=1 WHERE seen IS NULL")

    def _lib_for_title(self, title: str) -> tuple[str | None, bool, str]:
        """Find library_id and object for a unique matching item title; admin-only if ambiguous or gone."""
        hits = self.db.q("SELECT id, library_id FROM items WHERE title=? AND missing<>2", (title,))
        if len(hits) == 1:
            return hits[0]["library_id"], False, f"title:{hits[0]['id']}"
        thits = self.db.q("SELECT items, kind FROM trash WHERE title=?", (title,))
        if len(thits) == 1:
            recs = jload(thits[0]["items"], [])
            libs = {rec.get("library_id") for rec in recs if rec.get("library_id")}
            if len(libs) == 1:
                obj = f"title:{recs[0]['id']}" if len(recs) == 1 and recs[0].get("id") else ""
                return next(iter(libs)), False, obj
        return None, True, ""

    def _from_audit(self, r: dict[str, Any]) -> None:
        action = r["action"] or ""
        detail = r["detail"] or ""
        who_name = (r.get("u_name") or (r.get("u_email") or "").split("@")[0]) if r.get("user_id") else ""
        act = Actor("me" if r.get("user_id") else "app", who_name or ("Surflex" if not r.get("user_id") else ""), "")
        at = r["at"]

        if action == "edited details":
            lib_id, adm, obj = self._lib_for_title(detail)
            self.record("title.updated", object=obj, title=detail, summary="Edited details",
                        actor=act, library_id=lib_id, admin_only=adm, alert=False, at=at)
        elif action == "moved to the trash":
            m = re.match(r"^(.*?) \((\d+) (files?|episodes?)\)$", detail)
            title = m[1] if m else detail
            is_show = bool(m and m[3].startswith("episode"))
            lib_id, adm, obj = self._lib_for_title(title)
            self.record("show.deleted" if is_show else "title.deleted", object=obj, title=title,
                        summary="Moved to the trash", actor=act, library_id=lib_id, admin_only=adm, alert=False, at=at)
        elif action == "restored from the trash":
            lib_id, adm, obj = self._lib_for_title(detail)
            self.record("title.restored", object=obj, title=detail, summary="Restored from the trash",
                        actor=act, library_id=lib_id, admin_only=adm, alert=False, at=at)
        elif action == "deleted for good":
            self.record("title.purged", title=detail, summary="Deleted for good",
                        actor=act, admin_only=True, tombstone=True, alert=False, at=at)
        elif action == "emptied the trash":
            self.record("title.purged", title=detail or "Trash", summary="Emptied the trash",
                        actor=act, admin_only=True, tombstone=True, alert=False, at=at)
        elif action == "uploaded":
            fname, _, lib_name = detail.rpartition(" to ")
            stem = posixpath.splitext(posixpath.basename(fname or detail))[0]
            lib = self.db.one("SELECT id FROM libraries WHERE name=?", (lib_name,)) if lib_name else None
            self.record("title.created", title=stem or "Upload", summary=f"Uploaded to {lib_name}" if lib_name else "Uploaded",
                        actor=act, library_id=lib["id"] if lib else None, admin_only=lib is None, alert=False, at=at)
        elif action == "added a library":
            name = detail.split(" (", 1)[0].strip()
            lib = self.db.one("SELECT id FROM libraries WHERE name=?", (name,))
            self.record("library.created", object=f"library:{lib['id']}" if lib else "", title=name,
                        summary="Added library", actor=act, admin_only=True, alert=False, at=at)
        elif action == "changed a library":
            lib = self.db.one("SELECT id FROM libraries WHERE name=?", (detail,))
            self.record("library.updated", object=f"library:{lib['id']}" if lib else "", title=detail,
                        summary="Changed library", actor=act, admin_only=True, alert=False, at=at)
        elif action == "removed a library":
            name = detail.split(" (", 1)[0].strip()
            self.record("library.deleted", title=name, summary="Removed library",
                        actor=act, admin_only=True, tombstone=True, alert=False, at=at)
        elif action == "cleaned up":
            m = re.match(r"^(\d+) missing", detail)
            if m and int(m[1]) > 0:
                self.record("title.purged", title=f"{m[1]} missing files", summary="Removed missing files from catalog",
                            actor=act, admin_only=True, tombstone=True, alert=False, at=at)

    # ------------------------------------------------------------------ pruning and reading

    def prune(self) -> int:
        return self.db.x("DELETE FROM changes WHERE tombstone=1 AND at<?", (now() - KEPT_DAYS * 86400,)).rowcount

    def _out(self, r: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": r["id"],
            "at": timewords.iso(r["at"], self.tz),
            "kind": r["kind"],
            "object": r["object"],
            "title": r["title"],
            "actor": {"type": r["actor_type"], "name": r["actor_name"], "via": r["actor_via"]},
            "summary": r["summary"],
        }

    def list(
        self,
        user: dict[str, Any],
        catalog: "Catalog",
        start: str | None = None,
        end: str | None = None,
        kinds: str | Iterable[str] | None = None,
        who: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        where, args = timewords.within(start, end, tz=self.tz, created="at")
        where.append("NOT (tombstone=1 AND at<?)")
        args.append(time.time() - KEPT_DAYS * 86400)

        is_admin = user["role"] in ("owner", "admin")
        if not is_admin:
            libs = catalog.libraries_for(user)
            if not libs:
                return {"changes": [], "next_cursor": None}
            marks = ",".join("?" * len(libs))
            where.append(f"admin_only=0 AND library_id IN ({marks})")
            args.extend(libs)

        below_at, below_id = float("inf"), 0
        if cursor:
            row = self.db.one("SELECT at, id FROM changes WHERE id=?", (int(cursor),)) if str(cursor).isdigit() else None
            if not row:
                raise Invalid("That cursor isn't one of ours. Start from the first page.")
            below_at, below_id = row["at"], row["id"]

        limit = max(1, min(200, int(limit)))
        names = wanted(kinds)
        who_clean = (who or "").strip().lower()
        found: list[dict[str, Any]] = []
        while len(found) <= limit:
            if below_at == float("inf"):
                rows = self.db.q(
                    f"SELECT * FROM changes WHERE {' AND '.join(where)} ORDER BY at DESC, id DESC LIMIT ?",
                    (*args, CHUNK),
                )
            else:
                rows = self.db.q(
                    f"SELECT * FROM changes WHERE {' AND '.join(where)} AND (at<? OR (at=? AND id<?)) "
                    "ORDER BY at DESC, id DESC LIMIT ?",
                    (*args, below_at, below_at, below_id, CHUNK),
                )
            for r in rows:
                c = self._out(r)
                if names and not any(c["kind"] == k or c["kind"].startswith(k + ".") for k in names):
                    continue
                if who_clean and who_clean not in (c["actor"]["type"].lower(), c["actor"]["name"].lower()):
                    continue
                found.append(c)
            if len(rows) < CHUNK:
                break
            below_at, below_id = rows[-1]["at"], rows[-1]["id"]
        page = found[:limit]
        return {"changes": page, "next_cursor": str(page[-1]["id"]) if len(found) > limit else None}
