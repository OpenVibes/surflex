"""The Surflex server: REST API (/api/v1), signed media (/m/…), MCP for agents (/mcp), and the web app (/)."""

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
from starlette.routing import Route

from . import __version__, gpu, media, timewords
from .auth import Auth, MediaSigner
from .catalog import Catalog
from .changes import Changes, edited_summary, library_summary, title_for
from .config import Settings
from .db import DB, SYSTEM, Actor, Forbidden, Invalid, NotFound, SurflexError, Unauthorized, jdump, jload, now
from .jobs import Queue
from .mcp_server import create_mcp
from .ml import TMDB, Speech, Vision, Writer
from .notify import Notifier
from .pipeline import Pipeline
from .scanner import Scanner, access_value, new_library_row
from .trash import Trash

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
    series: str | None = None
    season: int | None = None
    episode: int | None = None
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
    library: str | None = None   # library id; none = the Uploads library
    folder: str = ""             # a folder inside that library
    force: bool = False          # upload even if the server already has a file with this name


class UploadFileIn(BaseModel):
    name: str
    size: int = Field(ge=0)


class UploadCheckIn(BaseModel):
    files: list[UploadFileIn] = Field(max_length=1000)


class ModelsIn(BaseModel):
    clip: bool | None = None
    whisper: bool | None = None
    llm: bool | None = None
    tmdb: bool | None = None
    tmdb_key: str | None = None   # "" removes the saved key


class TrashIn(BaseModel):
    scope: str = "title"         # title: every version of a movie or episode; item: just this file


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
    tz_obj = timewords.zone(s.tz)
    db = DB(s.data / "surflex.db")
    notifier = Notifier("surflex", db.path, s.notify_url, s.notify_key, tz=s.tz)
    changes = Changes(db, s.tz, notifier)
    changes.fill()
    auth = Auth(db, s.registration, s.session_days, s.tz)
    key_file = s.data / "secret.key"
    if not key_file.exists():
        key_file.write_bytes(secrets.token_bytes(32))
        key_file.chmod(0o600)
    signer = MediaSigner(key_file.read_bytes(), db)
    vision, speech, writer, tmdb = Vision(s), Speech(s), Writer(s), TMDB(s)
    catalog = Catalog(db, vision, s.cache, s.tz)
    pipeline = Pipeline(db, s, vision, speech, writer, tmdb, on_index=catalog.index)
    queue = Queue(db, pipeline, s.tz, changes)
    scanner = Scanner(db, s.cache, on_new=queue.process, on_index=catalog.index, changes=changes)
    trash = Trash(db, s.cache, s.trash_days, queue=queue, on_index=catalog.index, measure=pipeline.measure,
                  tz=s.tz, changes=changes)
    mcp_secret = secrets.token_hex(16)

    # Model switches and the TMDB key, changed on the Server page. Stored in the database, so they outlast
    # restarts; the environment only gives the starting values (and SURFLEX_ML=off still means not installed).
    _cfg: dict[str, Any] = {"v": None}
    cfg_lock = threading.Lock()

    def cfg() -> dict[str, Any]:
        v = _cfg["v"]
        if v is None:
            v = {"clip": True, "whisper": True, "llm": True, "tmdb": True, "tmdb_key": "",
                 **(jload(db.get_meta("models"), {}) or {})}
            _cfg["v"] = v
        return v

    def cfg_save(**changes: Any) -> dict[str, Any]:
        with cfg_lock:
            v = {**cfg(), **changes}
            db.set_meta("models", jdump(v))
            _cfg["v"] = v
            return v

    vision.on = lambda: cfg()["clip"]
    speech.on = lambda: cfg()["whisper"]
    writer.on = lambda: cfg()["llm"]
    tmdb.on = lambda: cfg()["tmdb"]
    tmdb.key_fn = lambda: cfg()["tmdb_key"]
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
            f = identify.fields(info)
            db.x(f"UPDATE items SET {', '.join(k + '=?' for k in f)}, taken=COALESCE(?, taken) WHERE id=?",
                 (*f.values(), info["taken"], it["id"]))
            catalog.index(it["id"])
        db.set_meta("identify", str(identify.VERSION))

    def backfill() -> None:
        """Bring items made by an older version up to date: low-speed versions and disk figures."""
        stop.wait(5)
        for it in db.q("SELECT id, kind, stages, disk FROM items WHERE missing=0"):
            if stop.is_set():
                return
            if it["kind"] != "photo" and s.ladder and "package" in jload(it["stages"], {}) \
                    and "ladder" not in jload(it["stages"], {}) \
                    and not db.val("SELECT 1 FROM jobs WHERE item_id=? AND stage='ladder'", (it["id"],)):
                queue.enqueue(it["id"], "ladder")
            if not it["disk"]:
                try:
                    pipeline.measure(it["id"])
                except Exception:  # noqa: BLE001
                    pass

    def scan_all(actor: Actor = SYSTEM) -> None:
        for lib in db.q("SELECT * FROM libraries"):
            try:
                scanner.scan(lib, actor=actor)
            except Exception:
                log.exception("scan of %s failed", lib["name"])

    def trash_loop() -> None:
        """Delete for good what has been in the trash longer than SURFLEX_TRASH_DAYS."""
        stop.wait(20)
        while not stop.is_set():
            try:
                n = trash.purge_due()
                if n:
                    log.info("emptied %d old trash entries", n)
                changes.prune()
            except Exception:
                log.exception("emptying the trash failed")
            stop.wait(3600)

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
        changes.fill()
        if s.workers:
            if changes.notifier:
                changes.notifier.start()
            queue.start()
            threading.Thread(target=backfill, name="surflex-backfill", daemon=True).start()
            threading.Thread(target=scan_loop, name="surflex-scan", daemon=True).start()
            threading.Thread(target=trash_loop, name="surflex-trash", daemon=True).start()
        async with mcp.session_manager.run():
            yield
        stop.set()
        queue.shutdown()
        if changes.notifier:
            changes.notifier.stop()

    app = FastAPI(title="Surflex", version=__version__, lifespan=lifespan, docs_url="/api/docs",
                  openapi_url="/api/openapi.json", redoc_url=None)
    app.state.settings, app.state.db, app.state.auth, app.state.queue = s, db, auth, queue
    app.state.scanner, app.state.catalog, app.state.pipeline = scanner, catalog, pipeline
    app.state.trash, app.state.changes, app.state.notifier = trash, changes, notifier

    @app.exception_handler(SurflexError)
    async def _err(request: Request, exc: SurflexError) -> JSONResponse:
        return JSONResponse({"error": exc.code, "message": exc.message, **exc.extra}, status_code=exc.status)

    @app.exception_handler(timewords.BadTime)
    async def _bad_time(request: Request, exc: timewords.BadTime) -> JSONResponse:
        return JSONResponse({"error": "invalid", "message": str(exc), "detail": str(exc)}, status_code=400)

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

    def actor_of(ctx: Ctx, request: Request) -> Actor:
        if ctx.token and ctx.token["kind"] == "key":
            via = "mcp" if request.headers.get("x-surflex-mcp") == mcp_secret else "api"
            return Actor("agent", ctx.token.get("name") or "API key", via)
        ua = request.headers.get("user-agent", "")
        via = "phone" if "SurflexMobile" in ua else "web"
        return Actor("me", ctx.user.get("name") or ctx.user["email"].split("@")[0], via)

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
    def me_activity(from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
                    ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        return auth.activity(50, ctx.user["id"], from_=from_, to=to, by=by)

    @app.get("/api/v1/changes")
    def list_changes(from_: str | None = Query(None, alias="from"), to: str | None = None,
                     kinds: str | None = None, actor: str | None = None,
                     limit: int = 50, cursor: str | None = None, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        return changes.list(ctx.user, catalog, from_, to, kinds, actor, limit, cursor)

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
               from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
               ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        if kind not in ("movie", "show", "video", "photo"):
            raise Invalid("kind must be movie, show, video or photo")
        return catalog.browse(ctx.user, kind, genre, sort, from_=from_, to=to, by=by)

    @app.get("/api/v1/shows/{key}")
    def show(key: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        out = catalog.show(ctx.user, key)
        if ctx.admin:
            out["trash_days"] = s.trash_days
        return out

    @app.get("/api/v1/genres")
    def genres(from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
               ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        return catalog.genres(ctx.user, from_=from_, to=to, by=by)

    @app.get("/api/v1/mylist")
    def mylist(from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
               ctx: Ctx = Depends(who)) -> list[dict[str, Any]]:
        conds, targs = timewords.within(from_, to, by, tz_obj, created="m.added", updated="COALESCE(i.updated, m.added)")
        where = " AND ".join(["m.user_id=?", "i.missing=0", *conds])
        rows = db.q(f"SELECT i.* FROM mylist m JOIN items i ON i.id=m.item_id WHERE {where} "
                    "ORDER BY m.added DESC", (ctx.user["id"], *targs))
        return catalog.cards(ctx.user, [r for r in rows if catalog.can_see(ctx.user, r["id"])])

    @app.get("/api/v1/search")
    def search(q: str = Query("", max_length=200), item: str | None = None,
               from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
               ctx: Ctx = Depends(who)) -> dict[str, Any]:
        if item:
            catalog.get(ctx.user, item)
        return catalog.search(ctx.user, q, item, from_=from_, to=to, by=by)

    @app.get("/api/v1/items/{item_id}")
    def item(item_id: str, ctx: Ctx = Depends(who)) -> dict[str, Any]:
        out = catalog.detail(ctx.user, item_id)
        if not ctx.admin:
            out.pop("path_name", None)
        else:
            out["trash_days"] = s.trash_days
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
            "series": it["series"], "show": it["series_key"] or None, "season": it["season"], "episode": it["episode"],
            "next": catalog.next_episode(ctx.user, it),
            "versions": [{"height": r["height"], "name": r["name"]}
                         for r in (stages.get("ladder") or {}).get("rungs") or []],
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
    def item_edit(item_id: str, body: ItemPatch, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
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
        if body.kind is not None and body.kind != it["kind"]:
            if body.kind not in ("movie", "episode", "video") or it["kind"] == "photo":
                raise Invalid("kind must be movie, episode or video")
            fields["kind"] = body.kind
            if body.kind == "movie":
                from .identify import title_key
                fields["title_key"] = title_key(fields.get("title", it["title"]), fields.get("year", it["year"]))
        kind = fields.get("kind", it["kind"])
        if kind == "episode":
            from .identify import title_key
            series = (body.series if body.series is not None else it["series"]).strip()[:200]
            if not series:
                raise Invalid("An episode needs the name of its series.")
            season = body.season if body.season is not None else (it["season"] or 1)
            episode = body.episode if body.episode is not None else (it["episode"] or 1)
            if season < 0 or episode < 0:
                raise Invalid("Season and episode can't be negative.")
            key = title_key(series, None).rstrip("|")
            fields.update(series=series, series_key=key, season=season, episode=episode,
                          title_key=f"{key}|s{season}e{episode}")
        elif it["kind"] == "episode":
            fields.update(series="", series_key="", season=None, episode=None)
        locked |= {k for k in fields if k in ("title", "year", "overview", "genres", "kind", "series", "season",
                                              "episode")}
        locked -= set(body.unlock or [])
        fields["locked"] = jdump(sorted(locked))
        summary = edited_summary(it, fields)
        if summary:
            ts = now()
            fields["updated"] = ts
            cols = ", ".join(f"{k}=?" for k in fields)
            with db.tx():
                db.x(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))
                catalog.index(item_id)
                auth.log(ctx.user["id"], "edited details", it["title"])
                updated_it = db.one("SELECT * FROM items WHERE id=?", (item_id,)) or it
                changes.record("title.updated", object=f"title:{item_id}", title=title_for(updated_it),
                               summary=summary, actor=actor_of(ctx, request), library_id=it["library_id"],
                               fetch={"tool": "get_title", "arguments": {"id": item_id}}, at=ts)
        return catalog.detail(ctx.user, item_id)

    @app.post("/api/v1/items/{item_id}/reprocess")
    def item_reprocess(item_id: str, body: ReprocessIn, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        it = catalog.get(ctx.user, item_id)
        queue.process(item_id, body.stage)
        auth.log(ctx.user["id"], "reprocessed", f"{it['title']} from {body.stage or 'the start'}")
        return {"ok": True}

    # ------------------------------------------------------------------ trash (admins)

    def trash_label(it: dict[str, Any]) -> tuple[str, str]:
        if it["kind"] == "episode":
            return it["series"] or it["title"], f"S{it['season'] or 1} E{it['episode'] or '?'} · {it['title']}"
        return it["title"], str(it["year"] or "")

    @app.post("/api/v1/items/{item_id}/trash")
    def item_trash(item_id: str, request: Request, body: TrashIn | None = None, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        it = catalog.get(ctx.user, item_id)
        items = [it]
        if (body is None or body.scope == "title") and it["kind"] in ("movie", "episode") and it["title_key"]:
            items = [v for v in db.q("SELECT * FROM items WHERE title_key=? AND missing=0 AND kind=?",
                                     (it["title_key"], it["kind"])) if catalog.can_see(ctx.user, v["id"])] or [it]
        title, sub_ = trash_label(it)
        detail = f"{title} ({len(items)} file{'s' if len(items) > 1 else ''})"
        return trash.put(items, it["kind"], title, sub_, ctx.user["id"], actor=actor_of(ctx, request), audit_detail=detail)

    @app.post("/api/v1/shows/{key}/trash")
    def show_trash(key: str, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        lw, la = catalog._libs_sql(ctx.user)
        eps = db.q(f"SELECT * FROM items WHERE kind='episode' AND series_key=? AND missing=0 AND {lw}", (key, *la))
        if not eps:
            raise NotFound("No such show.")
        seasons = sorted({e["season"] or 1 for e in eps})
        sub_ = f"{len(eps)} episode{'s' if len(eps) > 1 else ''}" + \
            (f" · {len(seasons)} seasons" if len(seasons) > 1 else f" · season {seasons[0]}")
        detail = f"{eps[0]['series']} ({len(eps)} episodes)"
        return trash.put(eps, "show", eps[0]["series"], sub_, ctx.user["id"], actor=actor_of(ctx, request), audit_detail=detail)

    @app.get("/api/v1/admin/trash")
    def trash_list(from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
                   ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        return {"entries": trash.list(from_=from_, to=to, by=by), **trash.summary()}

    @app.post("/api/v1/admin/trash/{entry_id}/restore")
    def trash_restore(entry_id: str, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        return trash.restore(entry_id, user_id=ctx.user["id"], actor=actor_of(ctx, request))

    @app.delete("/api/v1/admin/trash/{entry_id}")
    def trash_purge(entry_id: str, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        return trash.purge(entry_id, user_id=ctx.user["id"], actor=actor_of(ctx, request))

    @app.delete("/api/v1/admin/trash")
    def trash_empty(request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        return trash.empty(user_id=ctx.user["id"], actor=actor_of(ctx, request))

    # ------------------------------------------------------------------ uploads (admins)

    def upload_lib(library_id: str | None) -> dict[str, Any] | None:
        if library_id:
            return db.one("SELECT * FROM libraries WHERE id=?", (library_id,))
        return db.one("SELECT * FROM libraries WHERE path=?", (str(s.uploads),))

    def upload_path(up: dict[str, Any]) -> Path:
        # Half-uploaded files sit in a hidden folder inside the library they go to, so finishing is a rename.
        lib = upload_lib(up.get("library_id"))
        if up.get("library_id") and lib:
            return Path(lib["path"]) / ".surflex-incoming" / up["id"]
        return s.uploads / ".incoming" / up["id"]

    def upload_folder(lib: dict[str, Any], folder: str) -> Path:
        root = Path(lib["path"]).resolve()
        p = (root / folder).resolve() if folder else root
        if p != root and root not in p.parents:
            raise Invalid("That folder isn't inside the library.")
        if any(part.startswith(".") for part in p.relative_to(root).parts):
            raise Invalid("Pick a folder that isn't hidden.")
        return p

    def already_have(name: str, size: int) -> dict[str, Any] | None:
        """The item the server already has under this file name, if any (any library, case ignored).
        Photos only count with the same size too: camera names like IMG_0001.JPG repeat."""
        name = Path(name).name.strip()
        if not name:
            return None
        pat = "%/" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = db.q("SELECT i.id, i.path, i.rel, i.kind, i.title, i.year, i.series, i.season, i.episode, i.size, "
                    "l.name lib FROM items i JOIN libraries l ON l.id=i.library_id "
                    "WHERE i.missing=0 AND i.path LIKE ? ESCAPE '\\'", (pat,))
        low = name.lower()
        hits = [r for r in rows if Path(r["path"]).name.lower() == low and (r["kind"] != "photo" or r["size"] == size)]
        if not hits:
            return None
        r = next((h for h in hits if h["size"] == size), hits[0])
        if r["kind"] == "episode" and r["series"]:
            title = f"{r['series']} S{r['season'] or 0:02d}E{r['episode'] or 0:02d}"
        else:
            title = f"{r['title']} ({r['year']})" if r["year"] else (r["title"] or name)
        return {"item": r["id"], "title": title, "kind": r["kind"], "library": r["lib"], "file": r["rel"] or name,
                "same_size": r["size"] == size}

    @app.post("/api/v1/uploads/check")
    def upload_check(body: UploadCheckIn, ctx: Ctx = Depends(admin)) -> list[dict[str, Any] | None]:
        """For each file about to be uploaded: what the server already has under that name, or null."""
        return [already_have(f.name, f.size) for f in body.files]

    @app.get("/api/v1/uploads/targets")
    def upload_targets(ctx: Ctx = Depends(admin)) -> list[dict[str, Any]]:
        """Where an upload can go: each library the server can write to, and its folders one level down."""
        out = []
        for lib in db.q("SELECT * FROM libraries ORDER BY created"):
            root = Path(lib["path"])
            is_up = lib["path"] == str(s.uploads)
            if not root.is_dir() or not os.access(root, os.W_OK):
                continue
            access = lib["access"] if lib["access"] in ("everyone", "admins") else "some"
            out.append({"library": None if is_up else lib["id"], "folder": "", "label": lib["name"],
                        "access": access, "uploads": is_up})
            if is_up:
                continue
            try:
                subs = sorted((d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")
                               and os.access(d, os.W_OK)), key=lambda d: d.name.lower())
            except OSError:
                subs = []
            for d in subs[:60]:
                out.append({"library": lib["id"], "folder": d.name, "label": f"{lib['name']} / {d.name}",
                            "access": access, "uploads": False})
        return out

    @app.post("/api/v1/uploads")
    def upload_start(body: UploadIn, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        from .identify import kind_for_ext
        name = Path(body.name).name.strip()
        if not name or name.startswith(".") or not kind_for_ext(name):
            raise Invalid("Only video and photo files can be uploaded.")
        if not body.force and (have := already_have(name, body.size)):
            return {"skipped": True, **have}
        lib = upload_lib(body.library)
        if body.library and not lib:
            raise NotFound("No such library.")
        if body.library:
            dest = upload_folder(lib, body.folder)
            if not dest.is_dir() or not os.access(dest, os.W_OK):
                raise Invalid("Surflex can't write to that folder. Pick another, or make the library writable.")
        where = Path(lib["path"]) if body.library else s.uploads
        free = shutil.disk_usage(where).free
        if body.size > free - 2 * 1024**3:
            raise Invalid("There isn't enough free space on the server for this file.")
        uid = secrets.token_hex(8)
        row = {"id": uid, "library_id": body.library or None}
        db.x("INSERT INTO uploads(id, user_id, name, size, created, library_id, folder) VALUES(?,?,?,?,?,?,?)",
             (uid, ctx.user["id"], name[:200], body.size, now(), body.library or None,
              body.folder.strip("/") if body.library else ""))
        upload_path(row).parent.mkdir(parents=True, exist_ok=True)
        upload_path(row).touch()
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
    def upload_done(upload_id: str, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        up = db.one("SELECT * FROM uploads WHERE id=? AND user_id=?", (upload_id, ctx.user["id"]))
        if not up:
            raise NotFound("No such upload.")
        f = upload_path(up)
        if not f.exists() or f.stat().st_size != up["size"]:
            raise Invalid("The upload isn't complete yet.")
        lib = upload_lib(up["library_id"])
        if up["library_id"] and lib:
            folder = upload_folder(lib, up["folder"])
        else:
            folder = s.uploads / time.strftime("%Y-%m")
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / up["name"]
        n = 1
        while dest.exists():
            dest = folder / f"{Path(up['name']).stem} ({n}){Path(up['name']).suffix}"
            n += 1
        f.rename(dest)
        ts = now()
        from .identify import kind_for_ext
        try:
            with db.tx():
                db.x("UPDATE uploads SET done=? WHERE id=?", (ts, upload_id))
                iid = scanner.add(lib, dest) if lib and kind_for_ext(dest) else None
                lib_name = lib["name"] if lib else "Uploads"
                auth.log(ctx.user["id"], "uploaded", f"{dest.name} to {lib_name}")
                if iid:
                    it = db.one("SELECT title, kind, series, season, episode, library_id FROM items WHERE id=?", (iid,))
                    changes.record("title.created", object=f"title:{iid}",
                                   title=title_for(it) if it else dest.stem,
                                   summary=f"Uploaded to {lib_name}", actor=actor_of(ctx, request),
                                   library_id=it["library_id"] if it else (lib["id"] if lib else None),
                                   fetch={"tool": "get_title", "arguments": {"id": iid}}, at=ts)
        except BaseException:
            if dest.exists():
                f.parent.mkdir(parents=True, exist_ok=True)
                dest.rename(f)
            raise
        try:
            f.parent.rmdir()  # the hidden incoming folder, once nothing else is arriving
        except OSError:
            pass
        return {"ok": True, "item": iid, "name": dest.name, "library": lib["name"] if lib else "Uploads"}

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
                                               "episodes": counts.get("episode", 0),
                                               "shows": db.val("SELECT COUNT(DISTINCT series_key) FROM items WHERE "
                                                               "kind='episode' AND missing=0", default=0),
                                               "videos": counts.get("video", 0), "photos": counts.get("photo", 0)},
            "hours": round(hours, 1), "media_bytes": media_bytes, "cache_bytes": cache_size(),
            "storage": storage(media_bytes),
            "disk": {"total": du.total, "free": du.free}, "load": [round(x, 2) for x in load],
            "cpus": os.cpu_count(), "memory": meminfo(), "gpu": gpu_info(),
            "jobs": queue.counts(), "watching": watching,
            "users": db.val("SELECT COUNT(*) FROM users", default=0),
            "sessions": db.val("SELECT COUNT(*) FROM tokens WHERE kind='session' AND last_used > ?", (now() - 86400,), 0),
            "models": models_out(),
            "ml": {"enabled": s.ml, "gpu_only": s.gpu_only, "gpu": gpu.cuda_ok(),
                   "clip": vision.enabled, "clip_device": vision.device if vision.loaded else None,
                   "whisper": speech.enabled, "llm": s.llm if writer.enabled else None, "llm_ok": writer.ping(),
                   "tmdb": tmdb.enabled, "device_pref": s.device},
            "issues": db.val("SELECT COUNT(*) FROM items WHERE status='error' AND missing=0", default=0),
            "missing": db.val("SELECT COUNT(*) FROM items WHERE missing=1", default=0),
            "trash": trash.summary(),
        }

    CATCH_UP = {"clip": "vision", "whisper": "speech", "llm": "summary", "tmdb": "tmdb"}

    def pending(stage: str) -> list[str]:
        """Titles that never got this step (it was off or skipped), and could get it now."""
        live = "missing=0 AND (playable=1 OR kind='photo')"
        busy = "id NOT IN (SELECT item_id FROM jobs WHERE stage=? AND state IN ('queued','running','waiting'))"
        where = {
            # a TMDB match leaves its record; a search that found nothing is tried again
            "tmdb": "kind='movie' AND tmdb IS NULL",
            # pictures read leave a vector
            "vision": "emb IS NULL",
            # a transcript (from subtitles or from listening); files with no sound don't count
            "speech": "kind<>'photo' AND audio<>'[]' AND id NOT IN (SELECT item_id FROM transcripts)",
            # a written synopsis, unless TMDB or a person already wrote one
            "summary": "kind<>'photo' AND overview_src=''",
        }[stage]
        return [r["id"] for r in db.q(f"SELECT id FROM items WHERE {live} AND {where} AND {busy}", (stage,))]

    def models_out() -> dict[str, Any]:
        c = cfg()
        key = tmdb.key
        src = "app" if c["tmdb_key"] else "env" if tmdb.env_key else None
        return {
            "clip": {"installed": vision.available, "on": c["clip"], "pending": len(pending("vision")) if vision.enabled else 0},
            "whisper": {"installed": speech.available, "on": c["whisper"], "pending": len(pending("speech")) if speech.enabled else 0},
            "llm": {"installed": writer.available, "on": c["llm"], "model": s.llm,
                    "pending": len(pending("summary")) if writer.enabled else 0},
            "tmdb": {"installed": True, "on": c["tmdb"], "has_key": bool(key),
                     "key_hint": ("…" + key[-4:]) if key else "", "key_from": src,
                     "pending": len(pending("tmdb")) if tmdb.enabled else 0},
        }

    _storage: dict[str, Any] = {"t": 0, "v": None}

    def storage(media_bytes: int) -> dict[str, Any]:
        """Where Surflex's disk space goes, by kind of file (walked at most every 5 minutes)."""
        from .media import tree_size
        if _storage["v"] is None or time.time() - _storage["t"] > 300:
            parts = {"streams": 0, "ladder": 0, "pictures": 0, "subtitles": 0, "working": 0}
            items_dir = s.cache / "items"
            for d in (items_dir.iterdir() if items_dir.exists() else []):
                if not d.is_dir():
                    continue
                for sub in d.iterdir():
                    if sub.name == "hls" and sub.is_dir():
                        for v in sub.iterdir():
                            n = tree_size(v) if v.is_dir() else v.stat().st_size
                            parts["ladder" if re.match(r"q\d+$", v.name) else "streams"] += n
                    elif sub.name == "subs":
                        parts["subtitles"] += tree_size(sub)
                    else:
                        parts["pictures"] += tree_size(sub) if sub.is_dir() else sub.stat().st_size
            parts["working"] = tree_size(s.cache / "tmp")
            data = tree_size(s.data)
            models = tree_size(s.data / "models")
            _storage.update(t=time.time(), v={**parts, "models": models, "database": data - models})
        v = dict(_storage["v"])
        v["originals"] = media_bytes
        v["surflex"] = sum(v[k] for k in ("streams", "ladder", "pictures", "subtitles", "working", "models", "database"))
        v["total"] = v["surflex"] + media_bytes
        v["measured"] = _storage["t"]
        return v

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

    @app.patch("/api/v1/admin/models")
    def models_edit(body: ModelsIn, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        changes: dict[str, Any] = {k: v for k, v in body.model_dump(exclude_none=True).items() if k != "tmdb_key"}
        if body.tmdb_key is not None:
            key = body.tmdb_key.strip()
            if key:
                if len(key) < 16 or len(key) > 400 or any(ch.isspace() for ch in key):
                    raise Invalid("That doesn't look like a TMDB key.")
                try:
                    tmdb.check(key)
                except ValueError as e:
                    raise Invalid(str(e)) from None
                changes["tmdb"] = True
            changes["tmdb_key"] = key
        cfg_save(**changes)
        if changes.get("clip") is False:
            vision.unload()
        said = ", ".join(f"{k} {'on' if v else 'off'}" for k, v in changes.items() if isinstance(v, bool))
        if "tmdb_key" in changes:
            said = (said + ", " if said else "") + ("saved a TMDB key" if changes["tmdb_key"] else "removed the TMDB key")
        auth.log(ctx.user["id"], "changed the models", said)
        return models_out()

    @app.post("/api/v1/admin/models/{name}/catch-up")
    def models_catch_up(name: str, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        stage = CATCH_UP.get(name)
        if not stage:
            raise NotFound("No such model.")
        if not {"vision": vision, "speech": speech, "summary": writer, "tmdb": tmdb}[stage].enabled:
            raise Invalid("Switch it on first.")
        ids = pending(stage)
        if ids:
            db.set_meta(f"catchup:{stage}", jdump({"total": len(ids), "done": 0, "libs": [], "last_id": "", "last_title": ""}))
        for iid in ids:
            queue.enqueue(iid, stage, only=True)
        auth.log(ctx.user["id"], "ran a model on existing titles", f"{name}: {len(ids)}")
        return {"queued": len(ids)}

    @app.get("/api/v1/admin/libraries")
    def libs(from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
             ctx: Ctx = Depends(admin)) -> list[dict[str, Any]]:
        conds, targs = timewords.within(from_, to, by, tz_obj, created="l.created",
                                        updated="COALESCE(l.updated_at, l.created)")
        where = f"WHERE {' AND '.join(conds)} " if conds else ""
        rows = db.q(f"SELECT l.*, (SELECT COUNT(*) FROM items i WHERE i.library_id=l.id AND i.missing=0) items, "
                    f"(SELECT SUM(size) FROM items i WHERE i.library_id=l.id AND i.missing=0) bytes FROM libraries l "
                    f"{where}ORDER BY l.created", tuple(targs))
        for r in rows:
            upd = r.pop("updated_at", None)
            r["access"] = r["access"] if r["access"] in ("everyone", "admins") else jload(r["access"], [])
            r["scanning"] = r["id"] in scanner.running
            r["uploads"] = r["path"] == str(s.uploads)
            r["writable"] = os.access(r["path"], os.W_OK)
            r["created_at"] = timewords.iso(r["created"], tz_obj)
            r["updated_at"] = timewords.iso(upd or r["created"], tz_obj)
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
    def lib_add(body: LibraryIn, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        path = check_lib_path(body.path)
        if body.kind not in ("auto", "movies", "videos", "photos"):
            raise Invalid("Unknown library kind.")
        for other in db.q("SELECT name, path FROM libraries"):
            a, b = Path(path), Path(other["path"])
            if a == b or b in a.parents or a in b.parents:
                raise Invalid(f"That folder overlaps the “{other['name']}” library. Pick a folder that isn't inside it.")
        row = new_library_row(body.name, path, body.kind, access_value(body.access))
        act = actor_of(ctx, request)
        with db.tx():
            db.x("INSERT INTO libraries(id, name, path, kind, access, created, updated_at) "
                 "VALUES(:id,:name,:path,:kind,:access,:created,:created)", row)
            auth.log(ctx.user["id"], "added a library", f"{row['name']} ({path})")
            changes.record("library.created", object=f"library:{row['id']}", title=row["name"],
                           summary="Added library", actor=act, admin_only=True, at=row["created"])
            saved = db.one("SELECT * FROM libraries WHERE id=?", (row["id"],))
            db.after(lambda lib_row=saved: threading.Thread(target=scanner.scan, args=(lib_row, act), daemon=True).start())
        return {**row, "created_at": timewords.iso(row["created"], tz_obj),
                "updated_at": timewords.iso(row["created"], tz_obj)}

    @app.patch("/api/v1/admin/libraries/{lib_id}")
    def lib_edit(lib_id: str, body: LibraryPatch, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        lib = db.one("SELECT * FROM libraries WHERE id=?", (lib_id,))
        if not lib:
            raise NotFound("No such library.")
        updates: dict[str, Any] = {}
        if body.name is not None:
            updates["name"] = body.name.strip()[:60] or lib["name"]
        if body.kind is not None and body.kind in ("auto", "movies", "videos", "photos"):
            updates["kind"] = body.kind
        if body.access is not None:
            updates["access"] = access_value(body.access)
        summary = library_summary(lib, updates)
        if summary:
            ts = now()
            updates["updated_at"] = ts
            cols = ", ".join(f"{k}=?" for k in updates)
            with db.tx():
                db.x(f"UPDATE libraries SET {cols} WHERE id=?", (*updates.values(), lib_id))
                auth.log(ctx.user["id"], "changed a library", lib["name"])
                changes.record("library.updated", object=f"library:{lib_id}",
                               title=updates.get("name", lib["name"]), summary=summary,
                               actor=actor_of(ctx, request), admin_only=True, at=ts)
        out = db.one("SELECT * FROM libraries WHERE id=?", (lib_id,)) or {}
        if out:
            upd = out.pop("updated_at", None)
            out["created_at"] = timewords.iso(out["created"], tz_obj)
            out["updated_at"] = timewords.iso(upd or out["created"], tz_obj)
        return out

    @app.delete("/api/v1/admin/libraries/{lib_id}")
    def lib_delete(lib_id: str, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        lib = db.one("SELECT * FROM libraries WHERE id=?", (lib_id,))
        if not lib:
            raise NotFound("No such library.")
        if lib["path"] == str(s.uploads):
            raise Invalid("The Uploads library can't be removed.")
        with db.tx():
            scanner.forget_library(lib_id, actor=actor_of(ctx, request))
            auth.log(ctx.user["id"], "removed a library", f"{lib['name']} (files on disk untouched)")
        return {"ok": True}

    @app.post("/api/v1/admin/libraries/{lib_id}/scan")
    def lib_scan(lib_id: str, request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        lib = db.one("SELECT * FROM libraries WHERE id=?", (lib_id,))
        if not lib:
            raise NotFound("No such library.")
        act = actor_of(ctx, request)
        threading.Thread(target=scanner.scan, args=(lib, act), daemon=True).start()
        return {"ok": True}

    @app.post("/api/v1/admin/scan")
    def scan_now(request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        act = actor_of(ctx, request)
        threading.Thread(target=scan_all, args=(act,), daemon=True).start()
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
    def cleanup(request: Request, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        with db.tx():
            n = scanner.forget_missing(actor=actor_of(ctx, request))
            m = queue.clear_finished()
            auth.log(ctx.user["id"], "cleaned up", f"{n} missing files forgotten")
        return {"forgotten": n, "jobs_cleared": m}

    @app.get("/api/v1/admin/jobs")
    def jobs(state: str | None = None, from_: str | None = Query(None, alias="from"),
             to: str | None = None, by: str | None = None, ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        return {"jobs": queue.list(state, from_=from_, to=to, by=by), "counts": queue.counts(), "paused": queue.paused}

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
    def users(from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
              ctx: Ctx = Depends(admin)) -> dict[str, Any]:
        conds, targs = timewords.within(from_, to, by, tz_obj, created="created",
                                        updated="COALESCE(last_login, created)")
        where = f"WHERE {' AND '.join(conds)} " if conds else ""
        out = []
        for u in db.q(f"SELECT * FROM users {where}ORDER BY created", tuple(targs)):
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
    def activity(from_: str | None = Query(None, alias="from"), to: str | None = None, by: str | None = None,
                 ctx: Ctx = Depends(admin)) -> list[dict[str, Any]]:
        return auth.activity(300, from_=from_, to=to, by=by)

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
        if kind == "hls" and rest == "master.m3u8":
            only = request.query_params.get("v")
            if only and not re.match(r"^(orig|q\d{3,4})$", only):
                return Response("Not found", status_code=404)
            return Response(media.master_for(p.read_text(), only), media_type=MEDIA_TYPES.get(ext), headers=headers)
        return FileResponse(p, media_type=MEDIA_TYPES.get(ext), headers=headers)

    @app.get("/m/{tok}/trash/{entry_id}/{name}")
    def trash_thumb(tok: str, entry_id: str, name: str):
        user = signer.verify(tok)
        if not user or user["role"] not in ("owner", "admin"):
            return Response("Not found", status_code=404)
        if not SAFE.match(entry_id) or name not in ("thumb.jpg", "thumb.webp"):
            return Response("Not found", status_code=404)
        p = s.cache / "trash" / entry_id / name
        if not p.is_file():
            return Response("Not found", status_code=404)
        return FileResponse(p, media_type=MEDIA_TYPES.get(p.suffix), headers={"Cache-Control": "private, max-age=86400"})

    # ------------------------------------------------------------------ agents

    mcp, mcp_door = create_mcp(app, s.public_url, mcp_secret)
    for path in ("/mcp", "/mcp/"):
        app.router.routes.append(Route(path, endpoint=mcp_door, methods=["GET", "POST", "DELETE"], include_in_schema=False))

    # ------------------------------------------------------------------ web app

    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")

    return app
