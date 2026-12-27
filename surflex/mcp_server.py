"""MCP server at /mcp, so coding agents and assistants can use the library.

Every tool goes through the REST API inside this process with the caller's own key. That way library access, admin
rights and read-only keys count here exactly as they do everywhere else. Deleting, accounts, keys and server settings
are left out on purpose: those stay with people, in the web app.
"""

from __future__ import annotations

import contextvars
import json
import logging
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx
from fastapi import FastAPI
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .mcp_from import By, From, RANGE_SENTENCE, Server, To

INSTRUCTIONS = f"""Surflex is the user's own streaming server: their films, TV shows, home videos and photos.

- {RANGE_SENTENCE}
- To find something, use `search`: it looks at titles, people and genres, at the lines spoken in the films, and at what is
  on screen ("a car at night"). With `title_id` it searches inside one title and gives the moments.
- `home` has what the user is in the middle of, their list and what fits their taste. `list_titles` browses by kind and
  genre; `get_title` and `get_show` have the details.
- Give the user the `link` of a title or a moment: it opens Surflex right there. You can't play anything for them.
- `set_my_list`, `rate_title` and `set_watched` change the user's own list and history, `edit_title` a title's details.
  Only change what the user asked for. Nothing can be deleted from here; the user does that in Surflex.
"""

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
Kind = Literal["movie", "show", "video", "photo"]
TitleId = Annotated[str, Field(description="The id of a movie, episode, home video or photo.")]


@dataclass(frozen=True)
class Caller:
    key: str
    ip: str
    base: str       # where the user opens Surflex, for links


# These two would write every request into the server's log, search words included.
for noisy in ("httpx", "mcp"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

_caller: contextvars.ContextVar[Caller | None] = contextvars.ContextVar("surflex_mcp", default=None)


def _clock(t: float) -> str:
    h, rest = divmod(int(t), 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def _short(text: str | None, n: int) -> str:
    text = (text or "").strip() if n else ""
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "…"


def _tidy(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v not in (None, "", [], {}, False)}


def _row(c: dict[str, Any], base: str, about: int = 160) -> dict[str, Any]:
    """A card without the parts only a screen needs."""
    if c["kind"] == "show":
        nxt = c.get("next") or {}
        return _tidy({"show": c["show"], "kind": "show", "title": c["title"], "year": c["year"], "genres": c["genres"],
                      "seasons": c["seasons"], "episodes": c["episodes"],
                      "up_next": f"S{nxt['season']}E{nxt['episode']} {nxt['title']}" if nxt else "",
                      "about": _short(c["overview"], about), "link": f"{base}/#/show/{quote(c['show'], safe='')}",
                      "created_at": c.get("created_at"), "updated_at": c.get("updated_at")})
    return _tidy({"id": c["id"], "kind": c["kind"], "title": c["title"], "year": c["year"], "edition": c["edition"],
                  "series": c["series"], "show": c["show"], "season": c["season"], "episode": c["episode"],
                  "genres": c["genres"], "mood": c["mood"], "minutes": round((c["duration"] or 0) / 60), "quality": c["res"],
                  "watched": c["finished"], "watched_percent": 0 if c["finished"] else round((c["progress"] or 0) * 100),
                  "about": _short(c["overview"], about), "link": f"{base}/#/title/{c['id']}",
                  "note": "" if c["playable"] or c["kind"] == "photo" else "Not ready to play yet.",
                  "created_at": c.get("created_at"), "updated_at": c.get("updated_at")})


class McpDoor:
    """Turns away callers without a valid key before MCP sees them, and remembers the key for the tools."""

    def __init__(self, app: FastAPI, mcp_app: ASGIApp, public_url: str):
        self.app, self.mcp_app, self.public_url = app, mcp_app, public_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        h = headers.get("authorization", "")
        key = h[7:].strip() if h.lower().startswith("bearer ") else headers.get("x-api-key", "")
        ip = (scope.get("client") or ("",))[0]
        if not self.app.state.auth.check(key, ip):
            refusal = JSONResponse({"error": "unauthorized", "message": "Send an API key: Authorization: Bearer sfk_…"}, status_code=401)
            await refusal(scope, receive, send)
            return
        base = self.public_url or f"{scope.get('scheme', 'http')}://{headers.get('host', 'localhost')}"
        reset = _caller.set(Caller(key, ip, base))
        try:
            await self.mcp_app(dict(scope, path="/", raw_path=b"/", root_path=""), receive, send)
        finally:
            _caller.reset(reset)


def create_mcp(app: FastAPI, public_url: str = "", mcp_secret: str = "") -> tuple[Server, ASGIApp]:
    # Any host name is fine: every request needs a key, which a page in somebody's browser doesn't have.
    mcp = Server(name="Surflex", instructions=INSTRUCTIONS, stateless_http=True, json_response=True, streamable_http_path="/",
                 transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    def caller() -> Caller:
        c = _caller.get()
        if c is None:
            raise ToolError("Not signed in.")
        return c

    async def api(method: str, path: str, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None) -> Any:
        c = caller()
        headers = {"Authorization": f"Bearer {c.key}"}
        if mcp_secret:
            headers["X-Surflex-Mcp"] = mcp_secret
        door = httpx.ASGITransport(app=app, client=(c.ip or "127.0.0.1", 0))
        async with httpx.AsyncClient(transport=door, base_url="http://surflex/api/v1", timeout=None) as client:
            r = await client.request(method, path, params=params, json=body, headers=headers)
        if r.status_code >= 400:
            try:
                why = r.json().get("message") or r.json().get("detail") or "Some of the values aren't valid."
            except ValueError:
                why = "Surflex failed on this one. Its log says why."
            raise ToolError(why)
        return r.json()

    def rows(cards: list[dict[str, Any]], about: int = 160) -> list[dict[str, Any]]:
        return [_row(c, caller().base, about) for c in cards]

    def moment(item_id: str, t: float) -> dict[str, str]:
        return {"at": _clock(t), "link": f"{caller().base}/#/watch/{item_id}?t={int(t)}"}

    def out(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    def item(item_id: str) -> str:
        return f"/items/{quote(item_id, safe='')}"

    def range_params(from_: str, to: str, by: str) -> dict[str, str]:
        p: dict[str, str] = {}
        if from_:
            p["from"] = from_
        if to:
            p["to"] = to
        if by:
            p["by"] = by
        return p

    # ---------------------------------------------------------------- looking

    @mcp.tool(annotations=READ, description="Find films, shows, home videos and photos: by title, person, genre or mood, by a line somebody says, "
              "or by what is on screen. With title_id it looks inside that one title only and gives the moments.")
    async def search(query: Annotated[str, Field(min_length=1, max_length=200)], title_id: str = "",
                     limit: Annotated[int, Field(ge=1, le=50)] = 10,
                     from_: From = "", to: To = "", by: By = "") -> str:
        params: dict[str, Any] = {"q": query, **range_params(from_, to, by)}
        if title_id:
            params["item"] = title_id
        got = await api("GET", "/search", params)
        return out(_tidy({
            "titles": rows(got["titles"][:limit]),
            "spoken": [{"title": x["item"]["title"], "id": x["item"]["id"], "lines": [{"text": h["text"], **moment(x["item"]["id"], h["t"])} for h in x["hits"]]}
                       for x in got["lines"][:limit]],
            "on_screen": [{"title": s["title"], "id": s["item_id"], **moment(s["item_id"], s["t"])} for s in got["scenes"][:limit]],
            "photos": rows(got["photos"][:limit]),
        }) or {"found": "Nothing matches."})

    @mcp.tool(annotations=READ, description="The user's home page: what they are in the middle of, their list, what is new and what fits their taste. "
              "Six titles a row; list_titles has the rest.")
    async def home() -> str:
        got = await api("GET", "/home")
        return out([{"row": r["title"], "titles": rows(r["items"][:6], 0)} for r in got["rows"]] or "The library is empty.")

    @mcp.tool(annotations=READ, description="Browse one kind of thing, newest first. For movies there are genres (see list_genres). "
              "max_minutes and unwatched help to pick something for tonight.")
    async def list_titles(kind: Kind = "movie", genre: str = "", sort: Literal["added", "title", "year", "length"] = "added",
                          unwatched: bool = False, max_minutes: Annotated[int, Field(ge=0)] = 0,
                          limit: Annotated[int, Field(ge=1, le=100)] = 30, offset: Annotated[int, Field(ge=0)] = 0,
                          from_: From = "", to: To = "", by: By = "") -> str:
        params: dict[str, Any] = {"kind": kind, "sort": sort, **range_params(from_, to, by)}
        if genre:
            params["genre"] = genre
        cards = await api("GET", "/browse", params)
        if unwatched:
            cards = [c for c in cards if not c["finished"]]
        if max_minutes:
            cards = [c for c in cards if c["duration"] and c["duration"] <= max_minutes * 60]
        return out({"total": len(cards), "titles": rows(cards[offset:offset + limit], 100)})

    @mcp.tool(annotations=READ, description="The genres of the films in the library, with how many there are of each.")
    async def list_genres(from_: From = "", to: To = "", by: By = "") -> str:
        return out(await api("GET", "/genres", range_params(from_, to, by)))

    @mcp.tool(annotations=READ, description="What was added, edited, removed or enriched in a time range, newest first. "
              "Watch history and file paths are never included.")
    async def changes(from_: From = "", to: To = "",
                      kinds: Annotated[str | list[str], Field(description="Filter by whole kind parts, e.g. title.created, library.")] = "",
                      actor: Annotated[str, Field(description="Filter by actor type (me, agent, app) or name.")] = "",
                      limit: Annotated[int, Field(ge=1, le=200)] = 50,
                      cursor: Annotated[str, Field(description="Page cursor from a previous call.")] = "") -> str:
        params: dict[str, Any] = {"limit": limit}
        if from_:
            params["from"] = from_
        if to:
            params["to"] = to
        if kinds:
            params["kinds"] = ",".join(kinds) if isinstance(kinds, list) else kinds
        if actor:
            params["actor"] = actor
        if cursor:
            params["cursor"] = cursor
        return out(await api("GET", "/changes", params))

    @mcp.tool(annotations=READ, description="Everything about one title: plot, people, languages, subtitles, versions, how far the user got, and similar ones.")
    async def get_title(id: TitleId) -> str:
        d = await api("GET", item(id))
        nxt = d["next_episode"]
        return out({**_row(d, caller().base, 2000), **_tidy({
            "people": [_tidy({"name": p["name"], "role": p.get("role")}) for p in d["people"]], "keywords": d["keywords"],
            "audio": list(dict.fromkeys(a["label"] for a in d["audio"])), "subtitles": list(dict.fromkeys(s["label"] for s in d["subs"])),
            "stopped_at": moment(d["id"], d["position"]) if d["position"] and not d["finished"] else None, "in_my_list": d["in_list"],
            "rating": {1: "like", -1: "dislike"}.get(d["rating"], ""), "gigabytes": round((d["size"] or 0) / 1e9, 2), "problem": d["error"],
            "versions": [_tidy({"id": v["id"], "edition": v["edition"], "quality": v["res"]}) for v in d["versions"]] if len(d["versions"]) > 1 else [],
            "next_episode": {"id": nxt["id"], "title": f"S{nxt['season']}E{nxt['episode']} {nxt['title']}"} if nxt else None,
            "similar": [_tidy({"id": s["id"], "title": s["title"], "year": s["year"]}) for s in d["similar"][:6]]})})

    @mcp.tool(annotations=READ, description="A TV show with its seasons and episodes, and which one is up next. `show` is the key from a search or a list.")
    async def get_show(show: str) -> str:
        d = await api("GET", f"/shows/{quote(show, safe='')}")
        return out({**_row(d, caller().base, 2000), "season_list": [{"season": s["season"], "episodes": [
            _tidy({"id": e["id"], "episode": e["episode"], "title": e["title"], "minutes": round((e["duration"] or 0) / 60), "watched": e["finished"],
                   "link": f"{caller().base}/#/title/{e['id']}"}) for e in s["episodes"]]} for s in d["season_list"]]})

    @mcp.tool(annotations=READ, description="Admins only: what the server is still preparing (new files, subtitles, pictures) and what failed.")
    async def processing_status() -> str:
        got = await api("GET", "/admin/jobs")
        now = [_tidy({"title": j.get("title"), "step": j.get("label") or j.get("stage"), "state": j["state"], "note": j.get("note"), "error": j.get("error")})
               for j in got["jobs"] if j["state"] in ("running", "failed", "waiting")]
        return out({"paused": got["paused"], "counts": got["counts"], "now": now[:30]})

    # ---------------------------------------------------------------- changing

    @mcp.tool(annotations=WRITE, description="Put a title on the user's list, or take it off.")
    async def set_my_list(id: TitleId, on: bool = True) -> str:
        await api("PUT" if on else "DELETE", f"{item(id)}/mylist")
        return "It's on the list." if on else "It's off the list."

    @mcp.tool(annotations=WRITE, description="Save whether the user likes a title. It shapes what Surflex picks for them. `none` takes the rating away.")
    async def rate_title(id: TitleId, rating: Literal["like", "dislike", "none"]) -> str:
        await api("PUT", f"{item(id)}/rating", body={"value": {"like": 1, "dislike": -1, "none": 0}[rating]})
        return "Saved."

    @mcp.tool(annotations=WRITE, description="Mark a title as watched, or as not watched (that also forgets where the user stopped).")
    async def set_watched(id: TitleId, watched: bool = True) -> str:
        await api("POST", f"{item(id)}/watched", {"finished": watched})
        return "Marked as watched." if watched else "Marked as not watched."

    @mcp.tool(annotations=WRITE, description="Admins only: correct a title's details, for everybody. Leave out what stays. An episode needs series, season and episode.")
    async def edit_title(id: TitleId, title: str | None = None, year: int | None = None, overview: str | None = None, genres: list[str] | None = None,
                         kind: Literal["movie", "episode", "video"] | None = None, series: str | None = None, season: int | None = None,
                         episode: int | None = None) -> str:
        new = {"title": title, "year": year, "overview": overview, "genres": genres, "kind": kind, "series": series, "season": season, "episode": episode}
        body = {k: v for k, v in new.items() if v is not None}
        if not body:
            raise ToolError("Say what to change.")
        return out(_row(await api("PATCH", item(id), body=body), caller().base))

    @mcp.tool(annotations=WRITE, description="Admins only: look through the media folders for new files now, instead of waiting for the hourly look.")
    async def scan_libraries() -> str:
        await api("POST", "/admin/scan")
        return "Looking for new files. processing_status shows what it found."

    return mcp, McpDoor(app, mcp.streamable_http_app(), public_url.rstrip("/"))
