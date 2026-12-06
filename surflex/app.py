"""The Surflex server: REST API (/api/v1), signed media (/m/…), and the web app (/)."""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .auth import Auth, MediaSigner
from .catalog import Catalog
from .config import Settings
from .db import DB, Forbidden, Invalid, NotFound, SurflexError, Unauthorized, jdump, jload, now
from .jobs import Queue
from .ml import TMDB, Speech, Vision, Writer
from .pipeline import Pipeline
from .scanner import Scanner, access_value, new_library_row

log = logging.getLogger("surflex")
WEB_DIR = Path(__file__).resolve().parent / "web"
SAFE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
MEDIA_TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".m4s": "video/iso.segment", ".mp4": "video/mp4",
               ".vtt": "text/vtt; charset=utf-8", ".jpg": "image/jpeg", ".webp": "image/webp"}


# ---------------------------------------------------------------------- request bodies

class RegisterIn(BaseModel):
    email: str
    password: str
    name: str = ""


class LoginIn(BaseModel):
    email: str
    password: str
    code: str | None = None
    device: str = ""


class LinkIn(BaseModel):
    password: str
    name: str = ""
    email: str | None = None
    device: str = ""


class MeIn(BaseModel):
    name: str | None = None
    email: str | None = None
    prefs: dict[str, Any] | None = None


class PasswordIn(BaseModel):
    current: str
    new: str


class CodeIn(BaseModel):
    code: str


class PasswordOnly(BaseModel):
    password: str


class KeyIn(BaseModel):
    name: str
    scope: str = "full"


class ProgressIn(BaseModel):
    position: float = Field(ge=0)
    duration: float | None = None
    started: bool = False


class RatingIn(BaseModel):
    value: int = Field(ge=-1, le=1)


class ItemPatch(BaseModel):
    title: str | None = None
    year: int | None = None
    overview: str | None = None
    genres: list[str] | None = None
    kind: str | None = None
    unlock: list[str] | None = None


class ReprocessIn(BaseModel):
    stage: str | None = None


class LibraryIn(BaseModel):
    name: str
    path: str
    kind: str = "auto"
    access: Any = "everyone"


class LibraryPatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    access: Any = None


class InviteIn(BaseModel):
    email: str | None = None
    role: str = "member"


class UserPatch(BaseModel):
    name: str | None = None
    role: str | None = None
    disabled: bool | None = None


class UploadIn(BaseModel):
    name: str
    size: int = Field(gt=0)


class Ctx:
    def __init__(self, user: dict[str, Any], token: dict[str, Any] | None):
        self.user = user
        self.token = token

    @property
    def admin(self) -> bool:
        return self.user["role"] in ("owner", "admin")


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings.from_env()
    s.ensure_dirs()
    db = DB(s.data / "surflex.db")
    auth = Auth(db, s.registration, s.session_days)
    key_file = s.data / "secret.key"
    if not key_file.exists():
        key_file.write_bytes(secrets.token_bytes(32))
        key_file.chmod(0o600)
    signer = MediaSigner(key_file.read_bytes(), db)
    vision, speech, writer, tmdb = Vision(s), Speech(s), Writer(s), TMDB(s)
    catalog = Catalog(db, vision)
    pipeline = Pipeline(db, s, vision, speech, writer, tmdb, on_index=catalog.index)
    queue = Queue(db, pipeline)
    scanner = Scanner(db, s.cache, on_new=queue.process, on_index=catalog.index)
    stop = threading.Event()

    def ensure_libraries() -> None:
        up = str(s.uploads)
        if not db.one("SELECT id FROM libraries WHERE path=?", (up,)):
            row = new_library_row("Uploads", up, "auto", "admins")
            db.x("INSERT INTO libraries(id, name, path, kind, access, created) VALUES(:id,:name,:path,:kind,:access,:created)", row)
        # SURFLEX_LIBRARIES="Movies=/media/Videos/Movies:movies;Photos=/media/Pictures:photos"
        for part in filter(None, (os.environ.get("SURFLEX_LIBRARIES") or "").split(";")):
            try:
                name, rest = part.split("=", 1)
                path, _, kind = rest.rpartition(":") if rest.count(":") else (rest, "", "auto")
                path = path or rest
                kind = kind if kind in ("auto", "movies", "videos", "photos") else "auto"
            except ValueError:
                continue
            if not db.one("SELECT id FROM libraries WHERE path=?", (path.strip(),)):
                row = new_library_row(name.strip(), path.strip(), kind, "everyone")
                db.x("INSERT INTO libraries(id, name, path, kind, access, created) VALUES(:id,:name,:path,:kind,:access,:created)", row)

    def reidentify() -> None:
        """Re-title items when the filename rules change (never touches edited or TMDB-matched items)."""
        from . import identify
        if db.get_meta("identify") == str(identify.VERSION):
            return
        for it in db.q("SELECT i.id, i.path, i.rel, i.kind, i.locked, i.tmdb, l.kind lkind FROM items i "
                       "JOIN libraries l ON l.id=i.library_id WHERE i.kind<>'photo'"):
            if it["tmdb"] or jload(it["locked"], []):
                continue
            info = identify.parse(it["rel"] or it["path"], it["lkind"])
            kind = "movie" if it["lkind"] == "movies" else info["kind"]
            db.x("UPDATE items SET title=?, sort_title=?, year=?, title_key=?, edition=?, quality=?, kind=?, "
                 "taken=COALESCE(?, taken) WHERE id=?",
                 (info["title"], identify.sort_title(info["title"]), info["year"], info["title_key"], info["edition"],
                  info["quality"], kind, info["taken"], it["id"]))
            catalog.index(it["id"])
        db.set_meta("identify", str(identify.VERSION))

    def scan_all() -> None:
        for lib in db.q("SELECT * FROM libraries"):
            try:
                scanner.scan(lib)
            except Exception:
                log.exception("scan of %s failed", lib["name"])

    def scan_loop() -> None:
        stop.wait(3)
        while not stop.is_set():
            scan_all()
            if s.scan_interval <= 0:
                return
            stop.wait(s.scan_interval)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ensure_libraries()
        reidentify()
        if s.workers:
            queue.start()
            threading.Thread(target=scan_loop, name="surflex-scan", daemon=True).start()
        yield
        stop.set()
        queue.shutdown()

    app = FastAPI(title="Surflex", version=__version__, lifespan=lifespan, docs_url="/api/docs",
                  openapi_url="/api/openapi.json", redoc_url=None)
    app.state.settings, app.state.db, app.state.auth, app.state.queue = s, db, auth, queue
    app.state.scanner, app.state.catalog, app.state.pipeline = scanner, catalog, pipeline

    @app.exception_handler(SurflexError)
    async def _err(request: Request, exc: SurflexError) -> JSONResponse:
        return JSONResponse({"error": exc.code, "message": exc.message, **exc.extra}, status_code=exc.status)

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        p = request.url.path
        if not p.startswith(("/api/", "/m/")):
            resp.headers.setdefault("Content-Security-Policy",
                                    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                                    "script-src 'self'; style-src 'self' 'unsafe-inline'; worker-src 'self' blob:; "
                                    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            resp.headers.setdefault("X-Frame-Options", "DENY")
            if p in ("/", "/index.html") or p.endswith((".js", ".css")):
                resp.headers["Cache-Control"] = "no-cache"
        return resp

    # ------------------------------------------------------------------ auth helpers

    def ip_of(request: Request) -> str:
        return request.client.host if request.client else ""

    def who(request: Request) -> Ctx:
        h = request.headers.get("authorization") or ""
        raw = h[7:].strip() if h.lower().startswith("bearer ") else request.headers.get("x-api-key")
        found = auth.check(raw, ip_of(request))
        if not found:
            raise Unauthorized("Sign in to continue.")
        user, token = found
        if token["scope"] == "read" and request.method not in ("GET", "HEAD"):
            raise Forbidden("This API key can only read.")
        return Ctx(user, token)

    def admin(ctx: Ctx = Depends(who)) -> Ctx:
        if not ctx.admin:
            raise Forbidden("Only admins can do that.")
        return ctx

    def session_out(raw: str, user: dict[str, Any]) -> dict[str, Any]:
        return {"token": raw, "user": auth.user_out(user)}

    def device_name(request: Request, given: str) -> str:
        if given:
            return given[:60]
        ua = request.headers.get("user-agent", "")
        if "SurflexMac" in ua:
            return "Surflex for Mac"
        for k, v in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari")):
            if k in ua:
                os_name = "Mac" if "Mac OS" in ua else "Windows" if "Windows" in ua else "Android" if "Android" in ua \
                    else "iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Linux" if "Linux" in ua else ""
                return f"{v} on {os_name}".strip().removesuffix(" on")
        return "Browser"

    # ------------------------------------------------------------------ public

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        return {"app": "surflex", "version": __version__, "ok": True}

    @app.get("/api/v1/auth/state")
    def auth_state() -> dict[str, Any]:
        return {"setup": not auth.has_users(), "registration": auth.registration_open(), "version": __version__}

    @app.post("/api/v1/auth/register")
    def register(body: RegisterIn, request: Request) -> dict[str, Any]:
        user = auth.register(body.email, body.password, body.name)
        raw, _ = auth.issue(user["id"], "session", device_name(request, ""), ip=ip_of(request),
                            agent=request.headers.get("user-agent", ""))
        auth.log(user["id"], "created the account" + (" (owner)" if user["role"] == "owner" else ""), "", ip_of(request))
        return session_out(raw, user)

    @app.post("/api/v1/auth/login")
    def login(body: LoginIn, request: Request) -> dict[str, Any]:
        user = auth.login(body.email, body.password, body.code, ip_of(request))
        name = device_name(request, body.device)
        raw, _ = auth.issue(user["id"], "session", name, ip=ip_of(request), agent=request.headers.get("user-agent", ""))
        auth.log(user["id"], "signed in", name, ip_of(request))
        return session_out(raw, user)

    @app.post("/api/v1/auth/logout")
    def logout(ctx: Ctx = Depends(who)) -> dict[str, Any]:
        if ctx.token and ctx.token["kind"] == "session":
            auth.revoke(ctx.user["id"], ctx.token["id"])
        return {"ok": True}

    @app.get("/api/v1/auth/link/{raw}")
    def link_info(raw: str) -> dict[str, Any]:
        row = auth.get_link(raw)
        name = ""
        if row["user_id"]:
            name = auth.get_user(row["user_id"])["name"]
        return {"kind": row["kind"], "email": row["email"], "role": row["role"], "name": name, "expires": row["expires"]}

    @app.post("/api/v1/auth/link/{raw}")
    def link_use(raw: str, body: LinkIn, request: Request) -> dict[str, Any]:
        row = auth.get_link(raw)
        user = auth.use_link(raw, body.password, body.name, body.email)
        auth.log(user["id"], "joined from an invite" if row["kind"] == "invite" else "reset the password with a link",
                 "", ip_of(request))
        tok, _ = auth.issue(user["id"], "session", device_name(request, body.device), ip=ip_of(request),
                            agent=request.headers.get("user-agent", ""))
        return session_out(tok, user)

    # ------------------------------------------------------------------ me

    @app.get("/api/v1/me")
    def me(ctx: Ctx = Depends(who)) -> dict[str, Any]:
        out = auth.user_out(ctx.user)
        out["token"] = {"id": ctx.token["id"], "kind": ctx.token["kind"], "scope": ctx.token["scope"]}
        return out

    @app.patch("/api/v1/me")
    def me_patch(body: MeIn, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        u = auth.update_user(ctx.user["id"], name=body.name, email=body.email, prefs=body.prefs)
        if body.email:
            auth.log(ctx.user["id"], "changed the email", body.email)
        return auth.user_out(u)

    @app.post("/api/v1/me/password")
    def me_password(body: PasswordIn, request: Request, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        auth.change_password(ctx.user["id"], body.current, body.new, ctx.token["id"])
        auth.log(ctx.user["id"], "changed the password", "other devices signed out", ip_of(request))
        return {"ok": True}

    @app.get("/api/v1/me/sessions")
    def me_sessions(ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        rows = auth.tokens(ctx.user["id"], "session")
        for r in rows:
            r["current"] = r["id"] == ctx.token["id"]
        return rows

    @app.delete("/api/v1/me/sessions/{token_id}")
    def me_session_end(token_id: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        if not auth.revoke(ctx.user["id"], token_id):
            raise NotFound("No such session.")
        return {"ok": True}

    @app.post("/api/v1/me/sessions/sign-out-others")
    def me_sign_out_others(ctx: Ctx = Depends(who)) -> dict[str, Any]:
        n = auth.sign_out_everywhere(ctx.user["id"], ctx.token["id"])
        auth.log(ctx.user["id"], "signed out other devices", f"{n} sessions")
        return {"ended": n}

    @app.get("/api/v1/me/keys")
    def me_keys(ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        return auth.tokens(ctx.user["id"], "key")

    @app.post("/api/v1/me/keys")
    def me_key_new(body: KeyIn, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        if ctx.token["kind"] != "session":
            raise Forbidden("Make new API keys from a signed-in app, not with another key.")
        raw, row = auth.issue(ctx.user["id"], "key", body.name, body.scope)
        auth.log(ctx.user["id"], "made an API key", f"{row['name']} ({row['scope']})")
        return {"key": raw, "id": row["id"], "name": row["name"], "scope": row["scope"], "prefix": row["prefix"]}

    @app.delete("/api/v1/me/keys/{key_id}")
    def me_key_delete(key_id: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        if not auth.revoke(ctx.user["id"], key_id):
            raise NotFound("No such key.")
        auth.log(ctx.user["id"], "deleted an API key", key_id)
        return {"ok": True}

    @app.post("/api/v1/me/totp/setup")
    def totp_setup(ctx: Ctx = Depends(who)) -> dict[str, Any]:
        import io
        import segno  # type: ignore
        out = auth.totp_begin(ctx.user["id"])
        buf = io.BytesIO()
        segno.make(out["uri"], error="m").save(buf, kind="svg", scale=5, border=2, dark="#06070c", light="#ffffff")
        out["qr"] = buf.getvalue().decode()
        return out

    @app.post("/api/v1/me/totp/enable")
    def totp_enable(body: CodeIn, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        codes = auth.totp_enable(ctx.user["id"], body.code)
        auth.log(ctx.user["id"], "turned on two-step sign-in")
        return {"recovery": codes}

    @app.post("/api/v1/me/totp/disable")
    def totp_disable(body: PasswordOnly, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        auth.totp_disable(ctx.user["id"], body.password)
        auth.log(ctx.user["id"], "turned off two-step sign-in")
        return {"ok": True}

    @app.get("/api/v1/me/activity")
    def me_activity(ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        return auth.activity(50, ctx.user["id"])

    @app.get("/api/v1/media-token")
    def media_token(ctx: Ctx = Depends(who)) -> dict[str, Any]:
        tok, exp = signer.token(ctx.user)
        return {"token": tok, "expires": exp, "base": f"/m/{tok}/"}

    # ------------------------------------------------------------------ catalogue

    @app.get("/api/v1/home")
    def home(ctx: Ctx = Depends(who)) -> dict[str, Any]:
        return catalog.home(ctx.user)

    @app.get("/api/v1/browse")
    def browse(kind: str = "movie", genre: str | None = None, sort: str = "added",
               ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        if kind not in ("movie", "video", "photo"):
            raise Invalid("kind must be movie, video or photo")
        return catalog.browse(ctx.user, kind, genre, sort)

    @app.get("/api/v1/genres")
    def genres(ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        return catalog.genres(ctx.user)

    @app.get("/api/v1/mylist")
    def mylist(ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        rows = db.q("SELECT i.* FROM mylist m JOIN items i ON i.id=m.item_id WHERE m.user_id=? AND i.missing=0 "
                    "ORDER BY m.added DESC", (ctx.user["id"],))
        return catalog.cards(ctx.user, [r for r in rows if catalog.can_see(ctx.user, r["id"])])

    @app.get("/api/v1/search")
    def search(q: str = Query("", max_length=200), item: str | None = None, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        if item:
            catalog.get(ctx.user, item)
        return catalog.search(ctx.user, q, item)

    @app.get("/api/v1/items/{item_id}")
    def item(item_id: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        out = catalog.detail(ctx.user, item_id)
        if not ctx.admin:
            out.pop("path_name", None)
        return out

    @app.get("/api/v1/items/{item_id}/play")
    def play(item_id: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        it = catalog.get(ctx.user, item_id)
        if it["kind"] == "photo":
            raise Invalid("Photos don't play.")
        if not it["playable"]:
            raise Invalid("This one is still being prepared. Check back in a few minutes.", status=it["status"])
        tok, exp = signer.token(ctx.user)
        base = f"/m/{tok}/items/{it['id']}/"
        art = jload(it["art"], {})
        trick = art.get("trick")
        p = db.one("SELECT position, finished FROM progress WHERE user_id=? AND item_id=?", (ctx.user["id"], item_id)) or {}
        stages = jload(it["stages"], {})
        return {
            "id": it["id"], "title": it["title"], "year": it["year"], "kind": it["kind"],
            "duration": it["duration"], "hls": base + "hls/master.m3u8", "expires": exp,
            "codec": it["vcodec"], "video": (stages.get("package") or {}).get("video"), "hdr": bool(it["hdr"]),
            "audio": jload(it["audio"], []),
            "subs": [{**sb, "url": base + "subs/" + sb["file"]} for sb in jload(it["subs"], [])],
            "trick": ({**trick, "base": base + "trick/"} if trick else None),
            "resume": 0 if p.get("finished") else (p.get("position") or 0),
            "backdrop": catalog.card(it)["backdrop"], "accent": it["accent"],
        }

    @app.post("/api/v1/items/{item_id}/progress")
    def progress(item_id: str, body: ProgressIn, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        return catalog.save_progress(ctx.user, item_id, body.position, body.duration, body.started)

    @app.post("/api/v1/items/{item_id}/watched")
    def watched(item_id: str, finished: bool = True, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        it = catalog.get(ctx.user, item_id)
        if finished:
            catalog.save_progress(ctx.user, item_id, it["duration"] or 0, it["duration"], False)
        else:
            db.x("DELETE FROM progress WHERE user_id=? AND item_id=?", (ctx.user["id"], item_id))
        return {"ok": True}

    @app.put("/api/v1/items/{item_id}/mylist")
    def list_add(item_id: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        catalog.get(ctx.user, item_id)
        db.x("INSERT OR IGNORE INTO mylist(user_id, item_id, added) VALUES(?,?,?)", (ctx.user["id"], item_id, now()))
        return {"in_list": True}

    @app.delete("/api/v1/items/{item_id}/mylist")
    def list_remove(item_id: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        db.x("DELETE FROM mylist WHERE user_id=? AND item_id=?", (ctx.user["id"], item_id))
        return {"in_list": False}

    @app.put("/api/v1/items/{item_id}/rating")
    def rate(item_id: str, body: RatingIn, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        catalog.get(ctx.user, item_id)
        if body.value == 0:
            db.x("DELETE FROM ratings WHERE user_id=? AND item_id=?", (ctx.user["id"], item_id))
        else:
            db.x("INSERT INTO ratings(user_id, item_id, value, updated) VALUES(?,?,?,?) ON CONFLICT(user_id, item_id) "
                 "DO UPDATE SET value=excluded.value, updated=excluded.updated", (ctx.user["id"], item_id, body.value, now()))
        return {"rating": body.value}

    @app.patch("/api/v1/items/{item_id}")
    def item_edit(item_id: str, body: ItemPatch, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        it = catalog.get(ctx.user, item_id)
        locked = set(jload(it["locked"], []))
        fields: dict[str, Any] = {}
        if body.title is not None and body.title.strip():
            fields["title"] = body.title.strip()[:200]
            from .identify import sort_title, title_key
            fields["sort_title"] = sort_title(fields["title"])
            if it["kind"] == "movie":
                fields["title_key"] = title_key(fields["title"], body.year if body.year is not None else it["year"])
        if body.year is not None:
            fields["year"] = body.year or None
        if body.overview is not None:
            fields["overview"] = body.overview.strip()[:2000]
            fields["overview_src"] = "user"
        if body.genres is not None:
            fields["genres"] = jdump([g.strip()[:30] for g in body.genres if g.strip()][:5])
        if body.kind is not None:
            if body.kind not in ("movie", "video") or it["kind"] == "photo":
                raise Invalid("kind must be movie or video")
            fields["kind"] = body.kind
            if body.kind == "movie" and not it["title_key"]:
                from .identify import title_key
                fields["title_key"] = title_key(fields.get("title", it["title"]), fields.get("year", it["year"]))
        locked |= {k for k in fields if k in ("title", "year", "overview", "genres", "kind")}
        locked -= set(body.unlock or [])
        fields["locked"] = jdump(sorted(locked))
        fields["updated"] = now()
        cols = ", ".join(f"{k}=?" for k in fields)
        db.x(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))
        catalog.index(item_id)
        auth.log(ctx.user["id"], "edited details", it["title"])
        return catalog.detail(ctx.user, item_id)

    @app.post("/api/v1/items/{item_id}/reprocess")
    def item_reprocess(item_id: str, body: ReprocessIn, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        it = catalog.get(ctx.user, item_id)
        queue.process(item_id, body.stage)
        auth.log(ctx.user["id"], "reprocessed", f"{it['title']} from {body.stage or 'the start'}")
        return {"ok": True}

    # ------------------------------------------------------------------ uploads (admins)

    def upload_path(up: dict[str, Any]) -> Path:
        return s.uploads / ".incoming" / up["id"]

    @app.post("/api/v1/uploads")
    def upload_start(body: UploadIn, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        from .identify import kind_for_ext
        name = Path(body.name).name.strip()
        if not name or not kind_for_ext(name):
            raise Invalid("Only video and photo files can be uploaded.")
        free = shutil.disk_usage(s.uploads).free
        if body.size > free - 2 * 1024**3:
            raise Invalid("There isn't enough free space on the server for this file.")
        uid = secrets.token_hex(8)
        db.x("INSERT INTO uploads(id, user_id, name, size, created) VALUES(?,?,?,?,?)",
             (uid, ctx.user["id"], name[:200], body.size, now()))
        (s.uploads / ".incoming").mkdir(parents=True, exist_ok=True)
        upload_path({"id": uid}).touch()
        return {"id": uid, "received": 0, "chunk": 16 * 1024 * 1024}

    @app.get("/api/v1/uploads/{upload_id}")
    def upload_status(upload_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        up = db.one("SELECT * FROM uploads WHERE id=? AND user_id=?", (upload_id, ctx.user["id"]))
        if not up:
            raise NotFound("No such upload.")
        f = upload_path(up)
        return {"id": up["id"], "received": f.stat().st_size if f.exists() else 0, "size": up["size"], "done": bool(up["done"])}

    @app.put("/api/v1/uploads/{upload_id}")
    async def upload_chunk(upload_id: str, request: Request, offset: int = Query(ge=0),
                           ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        up = db.one("SELECT * FROM uploads WHERE id=? AND user_id=?", (upload_id, ctx.user["id"]))
        if not up or up["done"]:
            raise NotFound("No such upload.")
        f = upload_path(up)
        have = f.stat().st_size if f.exists() else 0
        if offset != have:
            raise Invalid("Offset doesn't match what the server has.", received=have)
        written = 0
        with open(f, "ab") as fh:
            async for chunk in request.stream():
                written += len(chunk)
                if have + written > up["size"] or written > 64 * 1024 * 1024:
                    raise Invalid("Chunk is larger than the file.")
                fh.write(chunk)
        db.x("UPDATE uploads SET received=? WHERE id=?", (have + written, upload_id))
        return {"received": have + written}

    @app.post("/api/v1/uploads/{upload_id}/complete")
    def upload_done(upload_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        up = db.one("SELECT * FROM uploads WHERE id=? AND user_id=?", (upload_id, ctx.user["id"]))
        if not up:
            raise NotFound("No such upload.")
        f = upload_path(up)
        if not f.exists() or f.stat().st_size != up["size"]:
            raise Invalid("The upload isn't complete yet.")
        folder = s.uploads / time.strftime("%Y-%m")
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / up["name"]
        n = 1
        while dest.exists():
            dest = folder / f"{Path(up['name']).stem} ({n}){Path(up['name']).suffix}"
            n += 1
        f.rename(dest)
        db.x("UPDATE uploads SET done=? WHERE id=?", (now(), upload_id))
        lib = db.one("SELECT * FROM libraries WHERE path=?", (str(s.uploads),))
        from .identify import kind_for_ext
        iid = scanner.add(lib, dest) if lib and kind_for_ext(dest) else None
        auth.log(ctx.user["id"], "uploaded", dest.name)
        return {"ok": True, "item": iid, "name": dest.name}

    # ------------------------------------------------------------------ server management (admins)

    @app.get("/api/v1/admin/overview")
    def overview(ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        counts = {r["kind"]: r["n"] for r in db.q("SELECT kind, COUNT(*) n FROM items WHERE missing=0 GROUP BY kind")}
        titles = db.val("SELECT COUNT(DISTINCT CASE WHEN title_key<>'' THEN title_key ELSE id END) FROM items "
                        "WHERE kind='movie' AND missing=0", default=0)
        hours = (db.val("SELECT SUM(duration) FROM items WHERE missing=0 AND kind<>'photo'", default=0) or 0) / 3600
        media_bytes = db.val("SELECT SUM(size) FROM items WHERE missing=0", default=0) or 0
        du = shutil.disk_usage(s.cache)
        watching = db.q("SELECT p.position, p.duration, p.updated, u.name, u.email, i.title, i.id item_id FROM progress p "
                        "JOIN users u ON u.id=p.user_id JOIN items i ON i.id=p.item_id WHERE p.updated > ? "
                        "ORDER BY p.updated DESC", (now() - 75,))
        load = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
        return {
            "version": __version__, "counts": {"movies": titles, "movie_files": counts.get("movie", 0),
                                               "videos": counts.get("video", 0), "photos": counts.get("photo", 0)},
            "hours": round(hours, 1), "media_bytes": media_bytes, "cache_bytes": cache_size(),
            "disk": {"total": du.total, "free": du.free}, "load": [round(x, 2) for x in load],
            "cpus": os.cpu_count(), "memory": meminfo(), "gpu": gpu_info(),
            "jobs": queue.counts(), "watching": watching,
            "users": db.val("SELECT COUNT(*) FROM users", default=0),
            "sessions": db.val("SELECT COUNT(*) FROM tokens WHERE kind='session' AND last_used > ?", (now() - 86400,), 0),
            "ml": {"enabled": s.ml, "clip": vision.enabled, "clip_device": vision.device if vision.loaded else None,
                   "whisper": speech.enabled, "llm": s.llm if writer.enabled else None, "llm_ok": writer.ping(),
                   "tmdb": tmdb.enabled, "device_pref": s.device},
            "issues": db.val("SELECT COUNT(*) FROM items WHERE status='error' AND missing=0", default=0),
            "missing": db.val("SELECT COUNT(*) FROM items WHERE missing=1", default=0),
        }

    _cache_size: dict[str, Any] = {"t": 0, "v": 0}

    def cache_size() -> int:
        if time.time() - _cache_size["t"] > 300:
            total = 0
            for root, _, files in os.walk(s.cache):
                for f in files:
                    try:
                        total += os.lstat(os.path.join(root, f)).st_size
                    except OSError:
                        pass
            _cache_size.update(t=time.time(), v=total)
        return _cache_size["v"]

    def meminfo() -> dict[str, int]:
        try:
            info = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0]) * 1024
            return {"total": info.get("MemTotal", 0), "available": info.get("MemAvailable", 0)}
        except Exception:
            return {}

    def gpu_info() -> dict[str, Any] | None:
        if not shutil.which("nvidia-smi"):
            return None
        import subprocess
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                                  "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
            name, util, used, total = [x.strip() for x in out.splitlines()[0].split(",")]
            return {"name": name, "util": int(util), "used_mb": int(used), "total_mb": int(total)}
        except Exception:
            return None

    @app.get("/api/v1/admin/libraries")
    def libs(ctx: Ctx = Depends(admin)) -> list[dict[str, Any]]:
        rows = db.q("SELECT l.*, (SELECT COUNT(*) FROM items i WHERE i.library_id=l.id AND i.missing=0) items, "
                    "(SELECT SUM(size) FROM items i WHERE i.library_id=l.id AND i.missing=0) bytes FROM libraries l "
                    "ORDER BY l.created")
        for r in rows:
            r["access"] = r["access"] if r["access"] in ("everyone", "admins") else jload(r["access"], [])
            r["scanning"] = r["id"] in scanner.running
            r["uploads"] = r["path"] == str(s.uploads)
        return rows

    def check_lib_path(path: str) -> str:
        p = Path(path).resolve()
        root = s.media_root.resolve()
        if p != root and root not in p.parents:
            raise Invalid(f"Libraries must be inside {root} (the folders the server can see).")
        if not p.is_dir():
            raise Invalid("That folder doesn't exist on the server.")
        return str(p)

    @app.post("/api/v1/admin/libraries")
    def lib_add(body: LibraryIn, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        path = check_lib_path(body.path)
        if body.kind not in ("auto", "movies", "videos", "photos"):
            raise Invalid("Unknown library kind.")
        for other in db.q("SELECT name, path FROM libraries"):
            a, b = Path(path), Path(other["path"])
            if a == b or b in a.parents or a in b.parents:
                raise Invalid(f"That folder overlaps the “{other['name']}” library. Pick a folder that isn't inside it.")
        row = new_library_row(body.name, path, body.kind, access_value(body.access))
        db.x("INSERT INTO libraries(id, name, path, kind, access, created) VALUES(:id,:name,:path,:kind,:access,:created)", row)
        threading.Thread(target=scanner.scan, args=(db.one("SELECT * FROM libraries WHERE id=?", (row["id"],)),),
                         daemon=True).start()
        auth.log(ctx.user["id"], "added a library", f"{row['name']} ({path})")
        return row

    @app.patch("/api/v1/admin/libraries/{lib_id}")
    def lib_edit(lib_id: str, body: LibraryPatch, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        lib = db.one("SELECT * FROM libraries WHERE id=?", (lib_id,))
        if not lib:
            raise NotFound("No such library.")
        if body.name is not None:
            db.x("UPDATE libraries SET name=? WHERE id=?", (body.name.strip()[:60] or lib["name"], lib_id))
        if body.kind is not None and body.kind in ("auto", "movies", "videos", "photos"):
            db.x("UPDATE libraries SET kind=? WHERE id=?", (body.kind, lib_id))
        if body.access is not None:
            db.x("UPDATE libraries SET access=? WHERE id=?", (access_value(body.access), lib_id))
        auth.log(ctx.user["id"], "changed a library", lib["name"])
        return db.one("SELECT * FROM libraries WHERE id=?", (lib_id,)) or {}

    @app.delete("/api/v1/admin/libraries/{lib_id}")
    def lib_delete(lib_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        lib = db.one("SELECT * FROM libraries WHERE id=?", (lib_id,))
        if not lib:
            raise NotFound("No such library.")
        if lib["path"] == str(s.uploads):
            raise Invalid("The Uploads library can't be removed.")
        scanner.forget_library(lib_id)
        auth.log(ctx.user["id"], "removed a library", f"{lib['name']} (files on disk untouched)")
        return {"ok": True}

    @app.post("/api/v1/admin/libraries/{lib_id}/scan")
    def lib_scan(lib_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        lib = db.one("SELECT * FROM libraries WHERE id=?", (lib_id,))
        if not lib:
            raise NotFound("No such library.")
        threading.Thread(target=scanner.scan, args=(lib,), daemon=True).start()
        return {"ok": True}

    @app.post("/api/v1/admin/scan")
    def scan_now(ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        threading.Thread(target=scan_all, daemon=True).start()
        return {"ok": True}

    @app.get("/api/v1/admin/folders")
    def folders(path: str = "", ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        root = s.media_root.resolve()
        p = (root / path).resolve() if path else root
        if p != root and root not in p.parents:
            raise Invalid("Outside the media folder.")
        if not p.is_dir():
            raise NotFound("No such folder.")
        dirs = []
        for d in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if d.is_dir() and not d.name.startswith("."):
                dirs.append({"name": d.name, "path": str(d.relative_to(root))})
        return {"root": str(root), "path": str(p.relative_to(root)) if p != root else "", "abs": str(p), "dirs": dirs[:500]}

    @app.post("/api/v1/admin/cleanup")
    def cleanup(ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        n = scanner.forget_missing()
        m = queue.clear_finished()
        auth.log(ctx.user["id"], "cleaned up", f"{n} missing files forgotten")
        return {"forgotten": n, "jobs_cleared": m}

    @app.get("/api/v1/admin/jobs")
    def jobs(state: str | None = None, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        return {"jobs": queue.list(state), "counts": queue.counts(), "paused": queue.paused}

    @app.post("/api/v1/admin/jobs/{job_id}/retry")
    def job_retry(job_id: int, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        queue.retry(job_id)
        return {"ok": True}

    @app.post("/api/v1/admin/jobs/retry-failed")
    def jobs_retry(ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        return {"retried": queue.retry_failed()}

    @app.post("/api/v1/admin/jobs/pause")
    def jobs_pause(paused: bool = True, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        queue.paused = paused
        if not paused:
            for e in queue.wake.values():
                e.set()
        auth.log(ctx.user["id"], "paused processing" if paused else "resumed processing")
        return {"paused": queue.paused}

    @app.get("/api/v1/admin/users")
    def users(ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        out = []
        for u in auth.users():
            row = auth.user_out(u)
            row["sessions"] = db.val("SELECT COUNT(*) FROM tokens WHERE user_id=? AND kind='session'", (u["id"],), 0)
            row["keys"] = db.val("SELECT COUNT(*) FROM tokens WHERE user_id=? AND kind='key'", (u["id"],), 0)
            row["watched"] = db.val("SELECT COUNT(*) FROM progress WHERE user_id=? AND finished=1", (u["id"],), 0)
            out.append(row)
        return {"users": out, "links": auth.links()}

    @app.post("/api/v1/admin/invites")
    def invite(body: InviteIn, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        raw, row = auth.create_link("invite", ctx.user["id"], email=body.email, role=body.role)
        auth.log(ctx.user["id"], "made an invite link", f"{body.email or 'anyone'} as {body.role}")
        return {"link": f"#/join/{raw}", "id": row["id"], "expires": row["expires"]}

    @app.delete("/api/v1/admin/invites/{link_id}")
    def invite_delete(link_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        auth.delete_link(link_id)
        return {"ok": True}

    @app.patch("/api/v1/admin/users/{user_id}")
    def user_edit(user_id: str, body: UserPatch, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        if user_id == ctx.user["id"] and (body.disabled or (body.role and body.role != ctx.user["role"])):
            raise Invalid("You can't change your own role or turn off your own account.")
        target = auth.get_user(user_id)
        if target["role"] == "owner" and ctx.user["role"] != "owner":
            raise Forbidden("Only an owner can change an owner.")
        u = auth.update_user(user_id, name=body.name, role=body.role, disabled=body.disabled, acting=ctx.user)
        auth.log(ctx.user["id"], "changed an account", f"{u['email']}: {body.model_dump(exclude_none=True)}")
        return auth.user_out(u)

    @app.delete("/api/v1/admin/users/{user_id}")
    def user_delete(user_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        u = auth.get_user(user_id)
        if u["role"] == "admin" and ctx.user["role"] != "owner":
            raise Forbidden("Only an owner can delete an admin.")
        auth.delete_user(user_id, ctx.user)
        auth.log(ctx.user["id"], "deleted an account", u["email"])
        return {"ok": True}

    @app.post("/api/v1/admin/users/{user_id}/reset")
    def user_reset(user_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        u = auth.get_user(user_id)
        if u["role"] == "owner" and ctx.user["role"] != "owner":
            raise Forbidden("Only an owner can reset an owner's password.")
        raw, row = auth.create_link("reset", ctx.user["id"], user_id=user_id)
        auth.log(ctx.user["id"], "made a password reset link", u["email"])
        return {"link": f"#/reset/{raw}", "expires": row["expires"]}

    @app.post("/api/v1/admin/users/{user_id}/sign-out")
    def user_signout(user_id: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        u = auth.get_user(user_id)
        n = auth.sign_out_everywhere(user_id)
        auth.log(ctx.user["id"], "signed someone out everywhere", u["email"])
        return {"ended": n}

    @app.get("/api/v1/admin/activity")
    def activity(ctx: Ctx = Depends(admin)) -> list[dict[str, Any]]:
        return auth.activity(300)

    # ------------------------------------------------------------------ signed media

    FOLDERS = {"hls": "hls", "art": "art", "trick": "frames/trick", "frames": "frames/cand", "subs": "subs",
               "photo": "photo"}

    @app.get("/m/{tok}/items/{item_id}/{kind}/{rest:path}")
    def media_file(tok: str, item_id: str, kind: str, rest: str, request: Request):
        user = signer.verify(tok)
        if not user:
            return Response("Link expired", status_code=403)
        if not SAFE.match(item_id) or not catalog.can_see(user, item_id):
            return Response("Not found", status_code=404)
        if kind == "file":
            it = db.one("SELECT path, rel FROM items WHERE id=?", (item_id,))
            p = Path(it["path"]) if it else None
            if not p or not p.is_file():
                return Response("Not found", status_code=404)
            return FileResponse(p, filename=Path(it["rel"]).name, content_disposition_type="inline")
        sub = FOLDERS.get(kind)
        parts = rest.split("/")
        if not sub or len(parts) > 2 or not all(SAFE.match(x) and x not in (".", "..") for x in parts):
            return Response("Not found", status_code=404)
        p = s.cache / "items" / item_id / sub / rest
        if not p.is_file():
            return Response("Not found", status_code=404)
        ext = p.suffix.lower()
        headers = {"Cache-Control": "private, no-cache" if ext == ".m3u8" else "private, max-age=86400"}
        return FileResponse(p, media_type=MEDIA_TYPES.get(ext), headers=headers)

    # ------------------------------------------------------------------ web app

    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")

    return app
