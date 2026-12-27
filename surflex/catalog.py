"""What a person sees: who may see which library, cards and rows for the home page, title pages,
recommendations and search (titles, spoken lines and what's on screen)."""

from __future__ import annotations

import hashlib
import random
import re
import threading
import time
from datetime import timezone, tzinfo
from typing import Any

import numpy as np

from . import timewords
from .db import DB, NotFound, jload, now
from .ml import Vision
from .pipeline import FILMS, LABELS, from_blob, stages_for

RES = [(2000, "4K"), (1400, "1440p"), (1000, "1080p"), (700, "720p"), (0, "SD")]


def res_label(w: int | None, h: int | None) -> str:
    if not w or not h:
        return ""
    long = max(w, h * 16 / 9)  # letterboxed 1920x800 is still 1080p
    for edge, label in ((3200, "4K"), (2200, "1440p"), (1700, "1080p"), (1100, "720p")):
        if long >= edge:
            return label
    return "SD"


class Catalog:
    def __init__(self, db: DB, vision: Vision, cache_dir: Any = None, tz: str = "UTC"):
        self.db = db
        self.cache_dir = cache_dir
        self.vision = vision
        self.tz: tzinfo = timewords.zone(tz)
        self._vec_lock = threading.Lock()
        self._frames: tuple[float, np.ndarray, list[tuple[str, float, str]]] | None = None

    # ------------------------------------------------------------------ who sees what

    def libraries_for(self, user: dict[str, Any]) -> list[str]:
        out = []
        admin = user["role"] in ("owner", "admin")
        for lib in self.db.q("SELECT id, access FROM libraries"):
            a = lib["access"]
            if admin or a == "everyone" or (a not in ("admins", "everyone") and user["id"] in (jload(a, []) or [])):
                out.append(lib["id"])
        return out

    def _libs_sql(self, user: dict[str, Any]) -> tuple[str, list[str]]:
        libs = self.libraries_for(user) or ["-"]
        return f"library_id IN ({','.join('?' * len(libs))})", libs

    def get(self, user: dict[str, Any], item_id: str) -> dict[str, Any]:
        it = self.db.one("SELECT * FROM items WHERE id=?", (item_id,))
        if not it or it["missing"] == 2 or it["library_id"] not in self.libraries_for(user):
            raise NotFound("Not found.")
        return it

    def can_see(self, user: dict[str, Any], item_id: str) -> bool:
        lib = self.db.val("SELECT library_id FROM items WHERE id=? AND missing<>2", (item_id,))
        return bool(lib) and lib in self.libraries_for(user)

    # ------------------------------------------------------------------ search index

    def index(self, item_id: str) -> None:
        it = self.db.one("SELECT * FROM items WHERE id=?", (item_id,))
        self.db.x("DELETE FROM fts_items WHERE item_id=?", (item_id,))
        if not it:
            return
        words = jload(it["tags"], []) + jload(it["genres"], []) + jload(it["keywords"], []) + \
            [p["name"] for p in jload(it["people"], [])] + [it["mood"] or "", it["edition"] or ""]
        title = f"{it['title']} {it['year'] or ''}"
        if it["kind"] == "episode":
            title = f"{it['series']} {it['title']} S{it['season']}E{it['episode']} {it['year'] or ''}"
        self.db.x("INSERT INTO fts_items(item_id, title, overview, tags) VALUES(?,?,?,?)",
                  (item_id, title, it["overview"] or "", " ".join(words)))

    # ------------------------------------------------------------------ cards

    def card(self, it: dict[str, Any], prog: dict[str, Any] | None = None, versions: int = 1) -> dict[str, Any]:
        art = jload(it["art"], {})
        v = int(it["updated"] or 0)
        base = f"items/{it['id']}/art/"
        if art.get("backdrop"):
            card, back = base + "backdrop-card.jpg", base + "backdrop.jpg"
        elif art.get("still"):
            card, back = base + "still-card.jpg", base + "still.jpg"
        elif it["kind"] == "photo":
            card = back = f"items/{it['id']}/photo/thumb.webp"
        else:
            card = back = None
        trick = art.get("trick")
        position = (prog or {}).get("position") or 0
        dur = it["duration"] or (prog or {}).get("duration") or 0
        return {
            "id": it["id"], "kind": it["kind"], "title": it["title"], "year": it["year"],
            "edition": it["edition"], "duration": it["duration"], "res": res_label(it["width"], it["height"]),
            "hdr": bool(it["hdr"]), "genres": jload(it["genres"], [])[:3], "tags": jload(it["tags"], [])[:4],
            "accent": it["accent"], "overview": it["overview"], "overview_src": it["overview_src"],
            "mood": it["mood"], "maturity": it["maturity"],
            "card": f"{card}?v={v}" if card else None, "backdrop": f"{back}?v={v}" if back else None,
            "poster": f"{base}poster.jpg?v={v}" if art.get("poster") else None,
            "trick": ({"sprite": f"items/{it['id']}/trick/{trick['sprites'][0]}", "cols": trick["cols"],
                       "rows": trick["rows"], "count": min(trick["count"], trick["cols"] * trick["rows"]),
                       "w": trick["w"], "h": trick["h"]} if trick and trick.get("sprites") else None),
            "best_t": it["best_t"], "playable": bool(it["playable"]), "status": it["status"],
            "progress": round(position / dur, 4) if dur and position else 0,
            "finished": bool((prog or {}).get("finished")), "versions": versions,
            "taken": it["taken"], "width": it["width"], "height": it["height"], "added": it["added"],
            "created_at": timewords.iso(it["added"], self.tz),
            "updated_at": timewords.iso(it["updated"] or it["added"], self.tz),
            "series": it["series"], "show": it["series_key"] or None, "season": it["season"], "episode": it["episode"],
            "disk": it["disk"],
        }

    def _progress_map(self, user: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {r["item_id"]: r for r in self.db.q("SELECT * FROM progress WHERE user_id=?", (user["id"],))}

    def _items(self, user: dict[str, Any], where: str = "1", args: tuple | list = (), order: str = "added DESC",
               limit: int = 500) -> list[dict[str, Any]]:
        lw, la = self._libs_sql(user)
        return self.db.q(f"SELECT * FROM items WHERE missing=0 AND {lw} AND ({where}) ORDER BY {order} LIMIT ?",
                         (*la, *args, limit))

    @staticmethod
    def group(items: list[dict[str, Any]]) -> list[tuple[dict[str, Any], int]]:
        """One entry per movie: the best playable version, and how many versions there are."""
        out: list[tuple[dict[str, Any], int]] = []
        groups: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        for it in items:
            key = it["title_key"] if it["kind"] in FILMS and it["title_key"] else it["id"]
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(it)
        for key in order:
            g = groups[key]
            best = sorted(g, key=lambda x: (-x["playable"], -(x["quality"] or 0), -(x["height"] or 0)))[0]
            out.append((best, len(g)))
        return out

    def cards(self, user: dict[str, Any], items: list[dict[str, Any]], prog: dict | None = None,
              grouped: bool = True) -> list[dict[str, Any]]:
        prog = prog if prog is not None else self._progress_map(user)
        pairs = self.group(items) if grouped else [(i, 1) for i in items]
        return [self.card(it, prog.get(it["id"]), n) for it, n in pairs]

    # ------------------------------------------------------------------ shows (episodes grouped by series)

    def show_card(self, user: dict[str, Any], key: str, eps: list[dict[str, Any]], prog: dict) -> dict[str, Any]:
        """One card for a whole series. Its picture comes from the newest episode that has one."""
        eps = [e for e, _ in self.group(eps)]
        newest = max(eps, key=lambda e: e["added"] or 0)
        art_ep = next((e for e in sorted(eps, key=lambda e: -(e["added"] or 0))
                       if jload(e["art"], {}).get("still") or jload(e["art"], {}).get("backdrop")), newest)
        c = self.card(art_ep, None)
        nxt = self.up_next(eps, prog)
        seasons = sorted({e["season"] or 1 for e in eps})
        genres: dict[str, int] = {}
        for e in eps:
            for g in jload(e["genres"], []):
                genres[g] = genres.get(g, 0) + 1
        c.update({
            "id": nxt["id"] if nxt else art_ep["id"], "kind": "show", "show": key, "title": art_ep["series"],
            "series": art_ep["series"], "episodes": len(eps), "seasons": len(seasons),
            "year": min((e["year"] for e in eps if e["year"]), default=None),
            "genres": [g for g, _ in sorted(genres.items(), key=lambda x: -x[1])][:3],
            "added": newest["added"],
            "created_at": timewords.iso(newest["added"], self.tz),
            "updated_at": timewords.iso(max(((e["updated"] or e["added"] or 0) for e in eps), default=0) or None, self.tz),
            "new_episode": (now() - (newest["added"] or 0)) < 7 * 86400 and len(eps) > 1,
            "progress": 0, "finished": False, "edition": "", "duration": None,
            "next": {"id": nxt["id"], "season": nxt["season"], "episode": nxt["episode"], "title": nxt["title"]}
            if nxt else None,
            "disk": sum(e["disk"] or 0 for e in eps),
        })
        return c

    def up_next(self, eps: list[dict[str, Any]], prog: dict) -> dict[str, Any] | None:
        """The episode to play: the one in progress, else the one after the last watched, else the first."""
        order = sorted(eps, key=lambda e: (e["season"] or 0, e["episode"] or 0))
        playable = [e for e in order if e["playable"]] or order
        if not playable:
            return None
        touched = [(prog[e["id"]]["updated"] or 0, i, e) for i, e in enumerate(playable) if e["id"] in prog]
        if not touched:
            return playable[0]
        _, i, last = max(touched, key=lambda x: x[0])
        if not prog[last["id"]]["finished"]:
            return last
        return playable[i + 1] if i + 1 < len(playable) else playable[0]

    def _range(self, from_: str | None, to: str | None, by: str | None) -> tuple[float | None, float | None, str]:
        mode = (by or "created").strip().lower()
        if mode not in ("created", "updated"):
            raise timewords.BadTime("`by` is created or updated.")
        a, b = timewords.span(from_, to, self.tz)
        return a, b, mode

    def shows(self, user: dict[str, Any], sort: str = "added", prog: dict | None = None,
              from_: str | None = None, to: str | None = None, by: str | None = None) -> list[dict[str, Any]]:
        a, b, mode = self._range(from_, to, by)
        prog = prog if prog is not None else self._progress_map(user)
        by_key: dict[str, list[dict[str, Any]]] = {}
        for e in self._items(user, "kind='episode' AND series_key<>''", limit=20000):
            by_key.setdefault(e["series_key"], []).append(e)
        cards = []
        for k, v in by_key.items():
            if a is not None or b is not None:
                ts = max((e["added"] or 0) for e in v) if mode == "created" else max((e["updated"] or e["added"] or 0) for e in v)
                if (a is not None and ts < a) or (b is not None and ts >= b):
                    continue
            cards.append(self.show_card(user, k, v, prog))
        if sort == "title":
            cards.sort(key=lambda c: (c["title"] or "").lower())
        elif sort == "year":
            cards.sort(key=lambda c: -(c["year"] or 0))
        else:
            cards.sort(key=lambda c: -(c["added"] or 0))
        return cards

    def show(self, user: dict[str, Any], key: str) -> dict[str, Any]:
        prog = self._progress_map(user)
        eps = self._items(user, "kind='episode' AND series_key=?", (key,), order="season, episode, quality DESC",
                          limit=5000)
        if not eps:
            raise NotFound("No such show.")
        out = self.show_card(user, key, eps, prog)
        seasons: dict[int, list[dict[str, Any]]] = {}
        for e, n in self.group(eps):
            c = self.card(e, prog.get(e["id"]), n)
            c["position"] = (prog.get(e["id"]) or {}).get("position") or 0
            seasons.setdefault(e["season"] or 1, []).append(c)
        out["season_list"] = [{"season": k, "episodes": sorted(v, key=lambda c: c["episode"] or 0)}
                              for k, v in sorted(seasons.items())]
        out["overview"] = next((e["overview"] for e in eps if e["overview"]), "")
        return out

    # ------------------------------------------------------------------ home

    def home(self, user: dict[str, Any]) -> dict[str, Any]:
        prog = self._progress_map(user)
        movies = self._items(user, "kind='movie'")
        videos = self._items(user, "kind='video'", order="COALESCE(taken, added) DESC", limit=60)
        rows: list[dict[str, Any]] = []

        cont_ids = [p["item_id"] for p in sorted(prog.values(), key=lambda p: -(p["updated"] or 0))
                    if not p["finished"] and p["position"] > 30 and p["duration"]
                    and p["position"] < 0.95 * p["duration"]]
        cont = [self.db.one("SELECT * FROM items WHERE id=? AND missing=0", (i,)) for i in cont_ids[:20]]
        cont = [c for c in cont if c and self.can_see(user, c["id"])]
        if cont:
            rows.append({"id": "continue", "title": "Continue watching", "items": self.cards(user, cont, prog, False)})

        ml = self.db.q("SELECT i.* FROM mylist m JOIN items i ON i.id=m.item_id WHERE m.user_id=? AND i.missing=0 "
                       "ORDER BY m.added DESC", (user["id"],))
        ml = [m for m in ml if self.can_see(user, m["id"])]
        if ml:
            rows.append({"id": "mylist", "title": "My list", "items": self.cards(user, ml, prog)})

        if movies:
            rows.append({"id": "new", "title": "New on Surflex", "items": self.cards(user, movies[:24], prog)})

        shows = self.shows(user, prog=prog)
        if shows:
            rows.append({"id": "shows", "title": "TV shows", "items": shows[:24]})

        picks = self.for_you(user, movies, prog)
        if picks:
            rows.append({"id": "picks", "title": f"Picked for {(user.get('name') or 'you').split(' ')[0]}",
                         "items": self.cards(user, picks, prog)})

        because = self.because(user, prog)
        if because:
            rows.append(because)

        if videos:
            rows.append({"id": "home-videos", "title": "Home videos", "items": self.cards(user, videos, prog, False)})

        counts: dict[str, int] = {}
        for it, _ in self.group(movies):
            for g in jload(it["genres"], []):
                counts[g] = counts.get(g, 0) + 1
        seed = int(hashlib.sha1(f"{user['id']}{time.strftime('%Y%m%d')}".encode()).hexdigest()[:8], 16)
        rnd = random.Random(seed)
        genres = [g for g, n in sorted(counts.items(), key=lambda x: -x[1]) if n >= 2][:5]
        for g in genres:
            items = [m for m in movies if g in jload(m["genres"], [])]
            rnd.shuffle(items)
            rows.append({"id": f"genre-{g.lower()}", "title": g, "genre": g, "items": self.cards(user, items, prog)})

        quick = [m for m in movies if m["duration"] and m["duration"] < 100 * 60]
        if len(self.group(quick)) >= 3:
            rows.append({"id": "quick", "title": "Under 100 minutes", "items": self.cards(user, quick, prog)})

        photos = self._items(user, "kind='photo'", order="COALESCE(taken, added) DESC", limit=30)
        if photos:
            rows.append({"id": "photos", "title": "Recent photos", "kind": "photo",
                         "items": self.cards(user, photos, prog, False)})

        return {"hero": self.hero(user, movies or videos, prog, rnd), "rows": rows}

    def hero(self, user, items, prog, rnd) -> dict[str, Any] | None:
        pool = [it for it, _ in self.group(items) if it["playable"] and (jload(it["art"], {}).get("still")
                                                                        or jload(it["art"], {}).get("backdrop"))]
        if not pool:
            return None
        fresh = [it for it in pool if not (prog.get(it["id"]) or {}).get("finished")] or pool
        fresh.sort(key=lambda x: -(x["added"] or 0))
        pick = rnd.choice(fresh[:6])
        return self.card(pick, prog.get(pick["id"]))

    def _vec(self, it: dict[str, Any]) -> np.ndarray | None:
        return from_blob(it.get("emb"))

    def for_you(self, user, movies, prog) -> list[dict[str, Any]]:
        liked = {r["item_id"]: r["value"] for r in self.db.q("SELECT item_id, value FROM ratings WHERE user_id=?",
                                                             (user["id"],))}
        watched = {i for i, p in prog.items() if p["finished"] or (p["duration"] and p["position"] > 0.2 * p["duration"])}
        pos = [i for i in watched if liked.get(i, 0) >= 0] + [i for i, v in liked.items() if v > 0]
        neg = [i for i, v in liked.items() if v < 0]
        vecs = {m["id"]: self._vec(m) for m in movies}
        if not pos:
            return []
        P = [vecs[i] if i in vecs else self._vec(self.db.one("SELECT emb FROM items WHERE id=?", (i,)) or {}) for i in pos]
        P = [p for p in P if p is not None]
        if not P:
            return []
        taste = np.mean(P, 0)
        N = [vecs.get(i) for i in neg if vecs.get(i) is not None]
        if N:
            taste = taste - 0.5 * np.mean(N, 0)
        scored = []
        for it, _ in self.group(movies):
            v = vecs.get(it["id"])
            if v is None or it["id"] in watched or liked.get(it["id"], 0) < 0:
                continue
            scored.append((float(v @ taste), it))
        scored.sort(key=lambda x: -x[0])
        return [it for _, it in scored[:15]]

    def because(self, user, prog) -> dict[str, Any] | None:
        recent = sorted((p for p in prog.values() if p["position"] > 120), key=lambda p: -(p["updated"] or 0))
        for p in recent[:5]:
            it = self.db.one("SELECT * FROM items WHERE id=? AND kind='movie'", (p["item_id"],))
            if not it or it["emb"] is None or not self.can_see(user, it["id"]):
                continue
            sim = self.similar(user, it, 12)
            if sim:
                return {"id": "because", "title": f"Because you watched {it['title']}",
                        "items": self.cards(user, sim, prog)}
        return None

    def similar(self, user, it: dict[str, Any], n: int = 12) -> list[dict[str, Any]]:
        v = self._vec(it)
        if it["kind"] == "episode":
            return []
        pool = self._items(user, "kind=? AND id<>? AND title_key<>?", (it["kind"], it["id"], it["title_key"] or "-"))
        genres = set(jload(it["genres"], []))
        scored = []
        for other, _ in self.group(pool):
            s = 0.0
            ov = self._vec(other)
            if v is not None and ov is not None:
                s += float(v @ ov)
            s += 0.06 * len(genres & set(jload(other["genres"], [])))
            scored.append((s, other))
        scored.sort(key=lambda x: -x[0])
        return [o for _, o in scored[:n]]

    # ------------------------------------------------------------------ browse and details

    def browse(self, user, kind: str, genre: str | None = None, sort: str = "added", q: str | None = None,
               from_: str | None = None, to: str | None = None, by: str | None = None) -> list[dict[str, Any]]:
        order = {"added": "added DESC", "title": "sort_title ASC", "year": "COALESCE(year,0) DESC, sort_title",
                 "taken": "COALESCE(taken, added) DESC", "length": "COALESCE(duration,0) DESC"}.get(sort, "added DESC")
        if kind == "show":
            return self.shows(user, sort, from_=from_, to=to, by=by)
        conds, targs = timewords.within(from_, to, by, self.tz, created="added", updated="COALESCE(updated, added)")
        where = " AND ".join(["kind=?", *conds])
        items = self._items(user, where, (kind, *targs), order=order, limit=5000)
        if genre:
            items = [i for i in items if genre in jload(i["genres"], [])]
        return self.cards(user, items, grouped=kind == "movie")

    def genres(self, user, from_: str | None = None, to: str | None = None, by: str | None = None) -> list[dict[str, Any]]:
        conds, targs = timewords.within(from_, to, by, self.tz, created="added", updated="COALESCE(updated, added)")
        where = " AND ".join(["kind='movie'", *conds])
        counts: dict[str, int] = {}
        for it, _ in self.group(self._items(user, where, tuple(targs), limit=5000)):
            for g in jload(it["genres"], []):
                counts[g] = counts.get(g, 0) + 1
        return [{"name": g, "count": n} for g, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]

    def detail(self, user: dict[str, Any], item_id: str) -> dict[str, Any]:
        it = self.get(user, item_id)
        prog = self._progress_map(user)
        out = self.card(it, prog.get(it["id"]))
        p = prog.get(it["id"]) or {}
        versions = []
        if it["kind"] in FILMS and it["title_key"]:
            for v in self.db.q("SELECT * FROM items WHERE title_key=? AND missing=0 ORDER BY quality DESC", (it["title_key"],)):
                if self.can_see(user, v["id"]):
                    versions.append({"id": v["id"], "edition": v["edition"] or "Original",
                                     "res": res_label(v["width"], v["height"]), "size": v["size"],
                                     "playable": bool(v["playable"]), "current": v["id"] == it["id"],
                                     "vcodec": v["vcodec"]})
        frames = self.db.q("SELECT t, file, score FROM frames WHERE item_id=? AND score > -1 ORDER BY score DESC LIMIT 18",
                           (it["id"],))
        scenes = sorted(_spread(frames, (it["duration"] or 0) / 30, 10), key=lambda f: f["t"])
        stages = jload(it["stages"], {})
        jobs = self.db.q("SELECT stage, state, progress, note, error FROM jobs WHERE item_id=? ORDER BY id", (it["id"],))
        rating = self.db.val("SELECT value FROM ratings WHERE user_id=? AND item_id=?", (user["id"], it["id"]), 0)
        out.update({
            "path_name": it["rel"], "size": it["size"], "vcodec": it["vcodec"],
            "audio": jload(it["audio"], []), "subs": jload(it["subs"], []),
            "people": jload(it["people"], []), "keywords": jload(it["keywords"], []),
            "versions": versions, "position": p.get("position") or 0, "in_list": bool(self.db.val(
                "SELECT 1 FROM mylist WHERE user_id=? AND item_id=?", (user["id"], it["id"]))),
            "rating": rating, "error": it["error"],
            "scenes": [{"t": f["t"], "thumb": f"items/{it['id']}/frames/{f['file']}"} for f in scenes],
            "tmdb": jload(it["tmdb"], None), "locked": jload(it["locked"], []),
            "camera": (stages.get("photo") or {}).get("camera", ""),
            "pipeline": [{"stage": s, "label": LABELS.get(s, s),
                          **(next((j for j in reversed(jobs) if j["stage"] == s), {"state": "waiting"}))}
                         for s in stages_for(it["kind"])],
            "similar": self.cards(user, self.similar(user, it, 12), prog) if it["kind"] != "photo" else [],
            "storage": self.item_storage(it),
            "next_episode": self.next_episode(user, it),
        })
        return out

    def next_episode(self, user: dict[str, Any], it: dict[str, Any]) -> dict[str, Any] | None:
        if it["kind"] != "episode" or not it["series_key"]:
            return None
        rows = self._items(user, "kind='episode' AND series_key=? AND playable=1 AND "
                                 "(season > ? OR (season = ? AND episode > ?))",
                           (it["series_key"], it["season"] or 0, it["season"] or 0, it["episode"] or 0),
                           order="season, episode, quality DESC", limit=1)
        if not rows:
            return None
        n = rows[0]
        return {"id": n["id"], "season": n["season"], "episode": n["episode"], "title": n["title"],
                "card": self.card(n)["card"]}

    def item_storage(self, it: dict[str, Any]) -> dict[str, Any]:
        """What this title takes on the server: the original file, plus Surflex's own copies."""
        from .media import tree_size
        from pathlib import Path
        d = Path(self.cache_dir) / "items" / it["id"] if self.cache_dir else None
        parts = {"streams": 0, "ladder": 0, "pictures": 0, "subtitles": 0}
        if d and d.exists():
            for sub in d.iterdir():
                if sub.name == "hls" and sub.is_dir():
                    for v in sub.iterdir():
                        n = tree_size(v) if v.is_dir() else v.stat().st_size
                        parts["ladder" if re.match(r"q\d+$", v.name) else "streams"] += n
                elif sub.name == "subs":
                    parts["subtitles"] += tree_size(sub)
                else:
                    parts["pictures"] += tree_size(sub) if sub.is_dir() else sub.stat().st_size
        rungs = (jload(it["stages"], {}).get("ladder") or {}).get("rungs") or []
        return {"original": it["size"] or 0, **parts, "surflex": sum(parts.values()),
                "total": (it["size"] or 0) + sum(parts.values()),
                "versions": [{"name": r["name"], "bytes": r["bytes"], "kbps": round((r.get("average") or r.get("bandwidth") or 0) / 1000)}
                             for r in rungs]}

    # ------------------------------------------------------------------ search

    def _fts_query(self, q: str) -> str:
        words = re.findall(r"\w+", q.lower())[:8]
        return " ".join(f'"{w}"*' for w in words)

    def search(self, user: dict[str, Any], q: str, item_id: str | None = None,
               from_: str | None = None, to: str | None = None, by: str | None = None) -> dict[str, Any]:
        a, b, mode = self._range(from_, to, by)
        has_range = a is not None or b is not None

        def in_range(it: dict[str, Any]) -> bool:
            if not has_range:
                return True
            ts = it["added"] if mode == "created" else (it["updated"] or it["added"])
            if ts is None:
                return False
            return (a is None or ts >= a) and (b is None or ts < b)

        q = (q or "").strip()
        out: dict[str, Any] = {"q": q, "titles": [], "lines": [], "scenes": [], "photos": []}
        if not q:
            return out
        allowed = set(self.libraries_for(user))
        prog = self._progress_map(user)
        fq = self._fts_query(q)
        if not fq:
            return out
        if not item_id:
            ids = [r["item_id"] for r in self.db.q(
                "SELECT item_id FROM fts_items WHERE fts_items MATCH ? ORDER BY bm25(fts_items, 0, 6, 1, 2) LIMIT 80", (fq,))]
            items = [self.db.one("SELECT * FROM items WHERE id=? AND missing=0", (i,)) for i in ids]
            items = [i for i in items if i and i["library_id"] in allowed and in_range(i)]
            titles, seen = [], set()
            for c in self.cards(user, [i for i in items if i["kind"] != "photo"], prog):
                if c["kind"] == "episode" and c["show"]:
                    if c["show"] in seen:
                        continue
                    seen.add(c["show"])
                    eps = self._items(user, "kind='episode' AND series_key=?", (c["show"],), limit=5000)
                    c = self.show_card(user, c["show"], eps, prog)
                titles.append(c)
            out["titles"] = titles
            out["photos"] = self.cards(user, [i for i in items if i["kind"] == "photo"], prog, False)[:40]
        # spoken lines: match the words in order when the query has several
        words = re.findall(r"\w+", q.lower())[:8]
        line_q = f'"{" ".join(words)}"' if len(words) > 1 else fq
        rows = self.db.q("SELECT item_id, t, text FROM fts_lines WHERE fts_lines MATCH ? "
                         + ("AND item_id=? " if item_id else "") + "ORDER BY rank LIMIT 200",
                         (line_q, item_id) if item_id else (line_q,))
        by_item: dict[str, list] = {}
        for r in rows:
            by_item.setdefault(r["item_id"], []).append(r)
        for iid, hits in list(by_item.items())[:12]:
            it = self.db.one("SELECT * FROM items WHERE id=? AND missing=0", (iid,))
            if not it or it["library_id"] not in allowed or not in_range(it):
                continue
            out["lines"].append({"item": self.card(it, prog.get(iid)),
                                 "hits": [{"t": h["t"], "text": h["text"]} for h in sorted(hits, key=lambda h: h["t"])[:6]]})
        scenes = self.scene_search(user, q, item_id)
        if has_range and scenes:
            item_cache: dict[str, bool] = {}
            kept = []
            for sc in scenes:
                iid = sc["item_id"]
                if iid not in item_cache:
                    it = self.db.one("SELECT added, updated FROM items WHERE id=? AND missing=0", (iid,))
                    item_cache[iid] = bool(it and in_range(it))
                if item_cache[iid]:
                    kept.append(sc)
            scenes = kept
        out["scenes"] = scenes
        if not item_id and self.vision.enabled and len(q) > 2:
            extra_photos = self.photo_search(user, q, prog)
            if has_range:
                extra_photos = [p for p in extra_photos if in_range(self.db.one("SELECT added, updated FROM items WHERE id=?", (p["id"],)) or {"added": None, "updated": None})]
            out["photos"] = _merge_photos(out["photos"], extra_photos)
        return out

    def _frame_matrix(self) -> tuple[np.ndarray, list[tuple[str, float, str]]]:
        stamp = self.db.val("SELECT COUNT(*) || ':' || COALESCE(MAX(updated),0) || ':' || SUM(missing) FROM items WHERE emb IS NOT NULL", default="0")
        with self._vec_lock:
            if self._frames and self._frames[0] == stamp:
                return self._frames[1], self._frames[2]
            rows = self.db.q("SELECT f.item_id, f.t, f.file, f.emb FROM frames f JOIN items i ON i.id=f.item_id "
                             "WHERE f.emb IS NOT NULL AND f.score > -1 AND i.missing=0")
            meta = [(r["item_id"], r["t"], r["file"]) for r in rows]
            M = np.stack([from_blob(r["emb"]) for r in rows]) if rows else np.zeros((0, 512), np.float32)
            self._frames = (stamp, M, meta)
            return M, meta

    def scene_search(self, user, q: str, item_id: str | None = None, n: int = 24) -> list[dict[str, Any]]:
        if not self.vision.enabled or len(q) < 3:
            return []
        try:
            M, meta = self._frame_matrix()
            if not len(M):
                return []
            t = self.vision.texts([f"a photo of {q}"])[0]
        except Exception:
            return []
        sims = M @ t
        allowed = set(self.libraries_for(user))
        lib_of = {r["id"]: r["library_id"] for r in self.db.q("SELECT id, library_id FROM items")}
        order = np.argsort(-sims)
        picked: list[dict[str, Any]] = []
        last: dict[str, list[float]] = {}
        for i in order[:2000]:
            s = float(sims[i])
            if s < 0.2 or len(picked) >= n:
                break
            iid, tt, f = meta[i]
            if (item_id and iid != item_id) or lib_of.get(iid) not in allowed:
                continue
            if any(abs(tt - x) < 45 for x in last.get(iid, [])) or len(last.get(iid, [])) >= 4:
                continue
            last.setdefault(iid, []).append(tt)
            title = self.db.val("SELECT title FROM items WHERE id=?", (iid,), "")
            picked.append({"item_id": iid, "title": title, "t": tt, "score": round(s, 3),
                           "thumb": f"items/{iid}/frames/{f}"})
        return picked

    def photo_search(self, user, q: str, prog) -> list[dict[str, Any]]:
        try:
            t = self.vision.texts([f"a photo of {q}"])[0]
        except Exception:
            return []
        items = self._items(user, "kind='photo' AND emb IS NOT NULL", limit=20000)
        scored = [(float(from_blob(i["emb"]) @ t), i) for i in items]
        scored = [x for x in scored if x[0] > 0.22]
        scored.sort(key=lambda x: -x[0])
        return self.cards(user, [i for _, i in scored[:60]], prog, False)

    # ------------------------------------------------------------------ viewing state

    def save_progress(self, user, item_id: str, position: float, duration: float | None, started: bool) -> dict:
        it = self.get(user, item_id)
        dur = duration or it["duration"] or 0
        finished = 0
        if dur:
            left = dur - position
            finished = 1 if position / dur > 0.95 or (it["kind"] in FILMS and dur > 1500 and left < 180) else 0
        self.db.x("INSERT INTO progress(user_id, item_id, position, duration, finished, plays, updated) "
                  "VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id, item_id) DO UPDATE SET position=excluded.position, "
                  "duration=excluded.duration, finished=MAX(progress.finished * (excluded.position > 30), excluded.finished), "
                  "plays=progress.plays + ?, updated=excluded.updated",
                  (user["id"], item_id, position, dur, finished, 1 if started else 0, now(), 1 if started else 0))
        return {"finished": bool(finished)}


def _spread(frames: list[dict[str, Any]], gap: float, n: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in frames:
        if all(abs(f["t"] - o["t"]) >= gap for o in out):
            out.append(f)
        if len(out) >= n:
            break
    return out


def _merge_photos(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = {x["id"] for x in a}
    return a + [x for x in b if x["id"] not in seen]
