"""Times, ranges, `changes`, tombstones, visibility, transactions and alerts for Surflex (docs/CHANGES.md)."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import surflex.db as s_db
from surflex.app import create_app
from surflex.config import Settings
from surflex.notify import Notifier
from surflex.scanner import MIN_VIDEO

DATA = Path(__file__).parent / "data"
OLD_CODE = Path(os.environ.get("OLD_CODE", "/no/old/code"))          # a checkout of the release before `changes`, to run its real code too
DAY = 86400
SAVED = 1796169600.0  # 2026-12-02T00:00:00Z
NEW_FIELDS = {"created_at", "updated_at", "deleted_at"}
PW = "correct horse battery"


@pytest.fixture(scope="module")
def was() -> dict[str, Any]:
    return json.loads((DATA / "surflex-0.1.0-answers.json").read_text())


def mcp_rpc(c: TestClient, key: str, method: str, params: dict | None = None, status: int = 200) -> dict:
    r = c.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={"Accept": "application/json, text/event-stream", **({"Authorization": f"Bearer {key}"} if key else {})},
    )
    assert r.status_code == status, r.text
    return r.json().get("result") if status == 200 else r.json()


def film(folder: Path, name: str, size: int = MIN_VIDEO) -> Path:
    p = folder / name
    with open(p, "wb") as f:
        f.truncate(size)
    return p


class Old:
    """The v0.1.0 database opened by the new version."""

    def __init__(self, tmp: Path, **settings: Any):
        (tmp / "data").mkdir(parents=True, exist_ok=True)
        self.file = tmp / "data" / "surflex.db"
        shutil.copyfile(DATA / "surflex-0.1.0.db", self.file)
        self.settings = Settings(
            data=tmp / "data",
            cache=tmp / "cache",
            media_root=tmp / "media",
            uploads=tmp / "uploads",
            ml=False,
            llm="",
            scan_interval=0,
            workers=False,
            **settings,
        )
        self.app = create_app(self.settings)
        self.db = self.app.state.db
        self.http = TestClient(self.app)
        ids = json.loads((DATA / "surflex-0.1.0-answers.json").read_text())["ids"]
        self.ada_id, self.sam_id = ids["ada"], ids["sam"]
        self.ada, _ = self.app.state.auth.issue(self.ada_id, "key", "reader", "read")
        self.sam, _ = self.app.state.auth.issue(self.sam_id, "key", "sam-reader", "read")

    def get(self, path: str, token: str | None = None, ok: bool = True) -> Any:
        r = self.http.get("/api/v1" + path, headers={"Authorization": f"Bearer {token or self.ada}"})
        assert not ok or r.status_code == 200, (path, r.status_code, r.text)
        return r.json() if ok else r


@pytest.fixture
def back_then(monkeypatch: pytest.MonkeyPatch) -> None:
    ahead = time.time() - SAVED
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() - ahead)


@pytest.fixture
def old(tmp_path: Path, back_then: None) -> Old:
    return Old(tmp_path)


def added(before: Any, now_val: Any, where: str = "") -> set[str]:
    """Every old field must still be present with the same value; returns names of added fields."""
    if isinstance(before, dict):
        assert isinstance(now_val, dict) and set(before) <= set(now_val), (where, set(before) - set(now_val or {}))
        return (set(now_val) - set(before)).union(*(added(before[k], now_val[k], f"{where}.{k}") for k in before))
    if isinstance(before, list):
        assert isinstance(now_val, list) and len(before) == len(now_val), (where, len(before), len(now_val) if isinstance(now_val, list) else None)
        return set().union(*(added(a, b, f"{where}[{i}]") for i, (a, b) in enumerate(zip(before, now_val))))
    assert before == now_val, (where, before, now_val)
    return set()


# ---------------------------------------------------------------- older clients, older databases

def test_every_old_answer_is_still_there(old: Old, was: dict[str, Any]) -> None:
    for who_key, token in (("rest", old.ada), ("sam", old.sam)):
        for path, before in was[who_key].items():
            got = old.get(path, token)
            extra = added(before, got, f"{who_key}:{path}")
            assert extra <= NEW_FIELDS, (path, extra)
    for path in ("/me/activity", "/admin/activity"):
        assert old.get(path) == was["rest"][path]
    with TestClient(old.app) as c_mcp:
        now_tools = {
            t["name"]: set((t.get("inputSchema") or {}).get("properties", {}).keys())
            for t in mcp_rpc(c_mcp, old.ada, "tools/list")["tools"]
        }
        assert set(now_tools) - set(was["tools"]) == {"changes"}
        assert all(set(args) <= now_tools[name] <= set(args) | {"from", "to", "by"} for name, args in was["tools"].items())
        assert not any("from_" in props for props in now_tools.values())
        for who_name, tname, targs, before in was["mcp"]:
            key = old.ada if who_name == "ada" else old.sam
            res = mcp_rpc(c_mcp, key, "tools/call", {"name": tname, "arguments": targs})
            assert not res.get("isError"), (tname, res)
            now_val = json.loads(res["content"][0]["text"])
            assert added(before, now_val, f"mcp:{who_name}:{tname}") <= NEW_FIELDS


def test_old_database_migration_and_rollback_roundtrip(tmp_path: Path, back_then: None) -> None:
    (tmp_path / "data").mkdir()
    db_file = tmp_path / "data" / "surflex.db"
    shutil.copyfile(DATA / "surflex-0.1.0.db", db_file)
    s = Settings(
        data=tmp_path / "data",
        cache=tmp_path / "cache",
        media_root=tmp_path / "media",
        uploads=tmp_path / "uploads",
        ml=False,
        llm="",
        scan_interval=0,
        workers=False,
    )
    app1 = create_app(s)
    before, after = sqlite3.connect(f"file:{DATA / 'surflex-0.1.0.db'}?immutable=1", uri=True), sqlite3.connect(db_file)
    for _ in range(2):  # opening twice is idempotent
        for (table,) in before.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'fts_%'").fetchall():
            cols = ", ".join(f'"{r[1]}"' for r in before.execute(f"PRAGMA table_info({table})"))
            want = before.execute(f"SELECT {cols} FROM {table}").fetchall()
            got = after.execute(f"SELECT {cols} FROM {table}").fetchall()
            if table == "meta":
                assert sorted(want) == sorted(got), table
            else:
                assert want == got, table
        create_app(s)
    assert after.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert after.execute("SELECT value FROM meta WHERE key='schema'").fetchone() == ("3",)
    before.close()
    after.close()

    # Now open the migrated database with the real v0.1.0 code, read and write, then open with new code again!
    if OLD_CODE.is_dir():
        script = f"""
import sys
sys.path.insert(0, {str(OLD_CODE)!r})
from pathlib import Path
from surflex.app import create_app
from surflex.config import Settings
s = Settings(data=Path({str(tmp_path / 'data')!r}), cache=Path({str(tmp_path / 'cache')!r}),
             media_root=Path({str(tmp_path / 'media')!r}), uploads=Path({str(tmp_path / 'uploads')!r}),
             ml=False, llm="", scan_interval=0, workers=False)
app = create_app(s)
u = app.state.db.one("SELECT * FROM users WHERE role='owner'")
items = app.state.catalog.browse(u, "movie")
assert len(items) == 4, len(items)
app.state.auth.log(u["id"], "edited details", "The Glass Orchard")
"""
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr + r.stdout

        app2 = create_app(s)
        rows = app2.state.changes.list(app2.state.db.one("SELECT * FROM users WHERE role='owner'"), app2.state.catalog, limit=200)["changes"]
        orchard_edits = [c for c in rows if c["title"] == "The Glass Orchard" and c["kind"] == "surflex.title.updated"]
        assert len(orchard_edits) == 1
        # Re-opening again must not duplicate the imported row
        app3 = create_app(s)
        rows2 = app3.state.changes.list(app3.state.db.one("SELECT * FROM users WHERE role='owner'"), app3.state.catalog, limit=200)["changes"]
        assert len(rows2) == len(rows)
        assert app3.state.db.val("PRAGMA integrity_check") == "ok"


def test_changes_reads_old_log_and_never_leaks_paths(old: Old) -> None:
    rows = old.get("/changes?limit=200")["changes"]
    assert rows and [r["at"] for r in rows] == sorted((r["at"] for r in rows), reverse=True)
    # No auth/invite lines imported
    assert not any("account" in r["summary"].lower() or "invite" in r["summary"].lower() for r in rows)
    # File paths stripped from old `added a library` audit lines
    blob = json.dumps(rows)
    assert "/tmp/" not in blob and "media/Movies" not in blob and "media/Private" not in blob
    kinds = [r["kind"] for r in rows]
    assert "surflex.library.created" in kinds
    assert "surflex.title.updated" in kinds
    assert "surflex.title.deleted" in kinds
    assert "surflex.title.restored" in kinds
    assert "surflex.title.purged" in kinds
    purged = [r for r in rows if r["kind"] == "surflex.title.purged"]
    assert purged[0]["title"] == "Dust Road"
    assert purged[0]["actor"] == {"type": "me", "name": "Ada", "via": ""}
    # Every row has all required contract keys
    for r in rows:
        assert {"id", "at", "kind", "object", "title", "actor", "summary"} <= set(r)
        assert {"type", "name", "via"} == set(r["actor"])


# ---------------------------------------------------------------- visibility & watch privacy

def test_who_sees_what_and_watch_history_is_never_in_changes(old: Old, was: dict[str, Any]) -> None:
    ids = was["ids"]
    ada_rows = old.get("/changes?limit=200", old.ada)["changes"]
    sam_rows = old.get("/changes?limit=200", old.sam)["changes"]
    # Sam sees Movies changes (Paper Lanterns, Old Ticket, Harbour Bells) but NEVER admin-only libraries or unknown purges
    sam_titles = {r["title"] for r in sam_rows}
    assert "Paper Lanterns" in sam_titles and "Old Ticket" in sam_titles and "Harbour Bells" in sam_titles
    assert "Private" not in sam_titles and "Movies" not in sam_titles and "Dust Road" not in sam_titles
    assert not any(r["kind"].startswith("surflex.library.") for r in sam_rows)
    assert len(ada_rows) > len(sam_rows)

    # An admin_only row carrying a visible library_id must still stay hidden from members
    old.app.state.changes.record("library.updated", object=f"library:{ids['movies_lib']}", title="Movies",
                                 summary="Admin-only library setting", library_id=ids["movies_lib"],
                                 admin_only=True, alert=False)
    assert any(r["summary"] == "Admin-only library setting" for r in old.get("/changes?limit=200", old.ada)["changes"])
    assert not any(r["summary"] == "Admin-only library setting" for r in old.get("/changes?limit=200", old.sam)["changes"])

    # Restricting Movies to admins immediately hides past Movies changes from Sam
    old.db.x("UPDATE libraries SET access='admins' WHERE id=?", (ids["movies_lib"],))
    assert old.get("/changes?limit=200", old.sam)["changes"] == []

    # Invalid / missing keys refused
    assert old.get("/changes", "sfk_nope", ok=False).status_code == 401
    assert old.http.get("/api/v1/changes").status_code == 401


# ---------------------------------------------------------------- ranges, filters, paging, timezone

def test_ranges_on_every_list_and_search(old: Old, was: dict[str, Any]) -> None:
    ids = was["ids"]
    # Movies created at: Paper Lanterns 06:00, Secret Reel 06:30, Harbour Bells 07:30, Orchard 11:00
    # Paper Lanterns updated at 09:00
    assert [m["id"] for m in old.get("/browse?kind=movie&from=2026-12-01T10:30&to=2026-12-01T11:30")] == [ids["orchard"]]
    # End of `to` is INCLUDED (exact second 11:00:00)
    assert ids["orchard"] in [m["id"] for m in old.get("/browse?kind=movie&from=2026-12-01T11:00:00&to=2026-12-01T11:00:00")]
    assert ids["orchard"] not in [m["id"] for m in old.get("/browse?kind=movie&to=2026-12-01T10:59:59")]
    # Whole-day date in `to` includes the entire day
    assert len(old.get("/browse?kind=movie&from=2026-12-01&to=2026-12-01")) == 4
    # by=updated picks up Paper Lanterns (edited 09:00) in 08:30..09:30, not by=created
    assert [m["id"] for m in old.get("/browse?kind=movie&by=updated&from=2026-12-01T08:30&to=2026-12-01T09:30")] == [ids["paper"]]
    assert old.get("/browse?kind=movie&by=created&from=2026-12-01T08:30&to=2026-12-01T09:30") == []

    # Shows, videos, photos
    assert len(old.get("/browse?kind=show&from=2026-12-01T11:30&to=2026-12-01T12:30")) == 1
    assert old.get("/browse?kind=show&to=2026-12-01T11:00") == []
    assert [v["id"] for v in old.get("/browse?kind=video&from=2026-12-01T06:30&to=2026-12-01T07:30")] == [ids["video"]]
    assert [p["id"] for p in old.get("/browse?kind=photo&from=2026-12-01T07:30&to=2026-12-01T08:30")] == [ids["photo"]]

    # Search, mylist, genres, admin lists
    assert old.get("/search?q=river&from=2026-12-01T06:15&to=2026-12-01T06:45")["lines"][0]["item"]["id"] == ids["secret"]
    assert old.get("/search?q=lanterns&from=2026-12-02")["titles"] == []
    assert [m["id"] for m in old.get("/mylist?from=2026-12-01T12:00&to=2026-12-01T13:00")] == [ids["paper"]]
    assert old.get("/mylist?to=2026-12-01T12:00") == []
    assert [g["name"] for g in old.get("/genres?from=2026-12-01T10:30")] == ["Comedy"]
    assert len(old.get("/admin/trash?from=2026-12-01T09:00&to=2026-12-01T10:00")["entries"]) == 1
    assert old.get("/admin/trash?from=2026-12-01T10:00")["entries"] == []
    assert len(old.get("/admin/jobs?from=2026-12-01T10:30")["jobs"]) == 1
    assert len(old.get("/admin/libraries?from=2026-12-01T05:15&to=2026-12-01T05:45")) == 3
    assert len(old.get("/admin/users?from=2026-12-01T05:00&to=2026-12-01T05:01")["users"]) == 1
    assert len(old.get("/admin/activity?from=2026-12-01T08:55&to=2026-12-01T09:05")) == 1
    assert len(old.get("/me/activity?from=2026-12-01T08:55&to=2026-12-01T09:05")) == 1

    # Nonsense `from` or `by` returns 400 listing what works on every endpoint
    for path in ("/browse?kind=movie", "/browse?kind=show", "/search?q=lanterns", "/mylist", "/genres",
                 "/admin/trash", "/admin/jobs", "/admin/libraries", "/admin/users", "/admin/activity",
                 "/me/activity", "/changes"):
        sep = "&" if "?" in path else "?"
        r = old.get(f"{path}{sep}from=someday", ok=False)
        assert r.status_code == 400 and "last 7 days" in r.json()["message"], (path, r.text)
    assert old.get("/browse?kind=movie&by=rating", ok=False).status_code == 400


def test_filters_paging_and_timezone(tmp_path: Path, back_then: None) -> None:
    old = Old(tmp_path)
    def ids(q: str) -> list[int]:
        return [c["id"] for c in old.get("/changes?" + q)["changes"]]

    assert ids("kinds=title.deleted") == ids("kinds=surflex.title.deleted")
    assert len(ids("kinds=title.deleted")) == 3
    assert ids("kinds=tit") == []
    assert set(ids("kinds=library,title.purged")) == set(ids("kinds=library")) | set(ids("kinds=title.purged"))
    assert ids("actor=me") == ids("actor=ada") and ids("actor=agent") == []

    # Cursor paging
    all_ids = ids("limit=200")
    seen, cur = [], ""
    while True:
        page = old.get(f"/changes?limit=3&cursor={cur}" if cur else "/changes?limit=3")
        seen.extend(c["id"] for c in page["changes"])
        cur = page["next_cursor"]
        if not cur:
            break
    assert seen == all_ids and len(seen) == 9
    assert old.get("/changes?cursor=nope", ok=False).status_code == 400

    # Timezone offset and day boundary (Asia/Kolkata = +05:30)
    ist = Old(tmp_path / "ist", tz="Asia/Kolkata")
    top = ist.get("/changes?limit=1")["changes"][0]
    assert top["at"].endswith("+05:30")
    ist.db.x("UPDATE changes SET at=1796151600 WHERE id=?", (top["id"],))  # 2026-12-01 19:00 UTC = 2026-12-02 00:30 IST
    assert top["id"] not in [c["id"] for c in ist.get("/changes?from=2026-12-01&to=2026-12-01")["changes"]]
    assert ist.get("/changes?from=2026-12-02")["changes"][0]["at"] == "2026-12-02T00:30:00+05:30"


def test_tombstones_expire_after_30_days_and_45_days_ahead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now_box = [SAVED]
    monkeypatch.setattr(time, "time", lambda: now_box[0])
    old = Old(tmp_path)
    assert any(c["kind"] == "surflex.title.purged" for c in old.get("/changes?limit=200")["changes"])

    # Move clock 45 days ahead: tombstones disappear from changes and from prune(), non-tombstones stay!
    now_box[0] = SAVED + 45 * DAY
    after = old.get("/changes?limit=200")["changes"]
    assert not any(c["kind"] == "surflex.title.purged" for c in after)
    assert any(c["kind"] == "surflex.title.updated" for c in after)
    assert old.app.state.changes.prune() == 1
    assert old.db.val("SELECT COUNT(*) FROM changes WHERE tombstone=1") == 0


# ---------------------------------------------------------------- live server flows, alerts, transactions

class Pingdesk:
    def __init__(self) -> None:
        self.got: list[dict[str, Any]] = []
        got = self.got

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_POST(self) -> None:
                alerts = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["alerts"]
                got.extend(alerts)
                body = json.dumps({"accepted": [{"key": a["key"], "id": 1, "folded": False} for a in alerts], "rejected": []}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Site:
    def __init__(self, tmp: Path, **settings: Any):
        self.media = tmp / "media"
        (self.media / "Movies").mkdir(parents=True, exist_ok=True)
        (self.media / "Private").mkdir(parents=True, exist_ok=True)
        self.settings = Settings(
            data=tmp / "data",
            cache=tmp / "cache",
            media_root=self.media,
            uploads=tmp / "uploads",
            ml=False,
            llm="",
            scan_interval=0,
            workers=False,
            **settings,
        )
        self.app = create_app(self.settings)
        self.db = self.app.state.db
        self.client = TestClient(self.app)
        self.client.__enter__()
        r = self.client.post("/api/v1/auth/register", json={"email": "ada@example.com", "password": PW, "name": "Ada"})
        assert r.status_code == 200
        self.ada_tok = r.json()["token"]
        self.ada_id = r.json()["user"]["id"]
        self.movies = self.do("POST", "/admin/libraries", {"name": "Movies", "path": str(self.media / "Movies"), "kind": "auto", "access": "everyone"})
        self.private = self.do("POST", "/admin/libraries", {"name": "Private", "path": str(self.media / "Private"), "kind": "movies", "access": "admins"})
        # Wait for empty lib_add scans
        for _ in range(50):
            if not self.app.state.scanner.running:
                break
            time.sleep(0.01)

    def close(self) -> None:
        self.client.__exit__(None, None, None)

    def do(self, method: str, path: str, body: Any = None, token: str | None = None, ok: bool = True) -> Any:
        r = self.client.request(
            method,
            "/api/v1" + path,
            headers={"Authorization": f"Bearer {token or self.ada_tok}"},
            **({} if body is None else {"json": body}),
        )
        assert not ok or r.status_code == 200, (method, path, r.status_code, r.text)
        return r.json() if ok else r

    def make_member(self, email: str, name: str) -> tuple[str, str]:
        inv = self.do("POST", "/admin/invites", {"email": email, "role": "member"})["link"].split("/")[-1]
        r = self.client.post(f"/api/v1/auth/link/{inv}", json={"password": PW, "name": name})
        assert r.status_code == 200
        return r.json()["token"], r.json()["user"]["id"]

    def make_key(self, token: str | None = None, name: str = "agent", scope: str = "full") -> str:
        return self.do("POST", "/me/keys", {"name": name, "scope": scope}, token=token)["key"]


def test_scans_200_files_edits_trash_metadata_and_alerts(tmp_path: Path) -> None:
    desk = Pingdesk()
    site = Site(tmp_path, notify_url=desk.url, notify_key="k")
    try:
        # Flush the 2 library.created alerts from setup
        site.app.state.changes.notifier.flush_once()
        desk.got.clear()

        # 1. Scan that finds nothing -> NO change, NO alert
        before_n = site.db.val("SELECT COUNT(*) FROM changes")
        movies_row = site.db.one("SELECT * FROM libraries WHERE id=?", (site.movies["id"],))
        site.app.state.scanner.scan(movies_row)
        assert site.db.val("SELECT COUNT(*) FROM changes") == before_n
        assert site.db.val("SELECT COUNT(*) FROM notify_outbox") == 0

        # 2. Scan with 1 new file -> 1 title.created change, 1 info alert with get_title
        f1 = film(site.media / "Movies", "Paper.Lanterns.2003.1080p.mkv")
        site.app.state.scanner.scan(movies_row)
        c1 = site.do("GET", "/changes?limit=1")["changes"][0]
        assert c1["kind"] == "surflex.title.created" and c1["title"] == "Paper Lanterns" and c1["object"].startswith("title:")
        assert str(tmp_path) not in json.dumps(c1)
        site.app.state.changes.notifier.flush_once()
        assert len(desk.got) == 1
        assert desk.got[-1]["needs"] == "info" and desk.got[-1]["fetch"]["tool"] == "get_title"

        # 3. Scan with 200 new files -> 1 change row and ONE info alert!
        desk.got.clear()
        for i in range(200):
            film(site.media / "Movies", f"Bulk.Film.{i:03d}.2020.mkv")
        site.app.state.scanner.scan(movies_row)
        c200 = site.do("GET", "/changes?limit=1")["changes"][0]
        assert c200["kind"] == "surflex.title.created" and "200" in c200["summary"]
        assert str(tmp_path) not in json.dumps(c200)
        assert site.db.val("SELECT COUNT(*) FROM notify_outbox") == 1
        site.app.state.changes.notifier.flush_once()
        assert len(desk.got) == 1
        assert desk.got[0]["needs"] == "info" and desk.got[0]["fetch"]["tool"] == "list_titles"

        # 4. No-op edit -> no change, no alert; real edit -> 1 change, 1 alert
        desk.got.clear()
        pid = c1["object"].split(":", 1)[1]
        count_before = site.db.val("SELECT COUNT(*) FROM changes")
        site.do("PATCH", f"/items/{pid}", {})
        assert site.db.val("SELECT COUNT(*) FROM changes") == count_before
        site.do("PATCH", f"/items/{pid}", {"title": "Lanterns of Paper", "genres": ["Drama"]})
        ce = site.do("GET", "/changes?limit=1")["changes"][0]
        assert ce["kind"] == "surflex.title.updated" and "Renamed, was Paper Lanterns" in ce["summary"]
        assert ce["actor"] == {"type": "me", "name": "Ada", "via": "web"}
        # Calling fill() again must not duplicate rows written by the new code (audit.seen=1)
        n_after_edit = site.db.val("SELECT COUNT(*) FROM changes")
        site.app.state.changes.fill()
        assert site.db.val("SELECT COUNT(*) FROM changes") == n_after_edit

        # 5. Watch history, ratings, My List NEVER create changes or alerts!
        sam_tok, _ = site.make_member("sam@example.com", "Sam")
        c_before = site.db.val("SELECT COUNT(*) FROM changes")
        o_before = site.db.val("SELECT COUNT(*) FROM notify_outbox")
        site.do("POST", f"/items/{pid}/progress", {"position": 120, "duration": 600, "started": True})
        site.do("POST", f"/items/{pid}/watched?finished=true")
        site.do("PUT", f"/items/{pid}/rating", {"value": 1})
        site.do("PUT", f"/items/{pid}/mylist")
        site.do("POST", f"/items/{pid}/progress", {"position": 300, "duration": 600, "started": True}, token=sam_tok)
        assert site.db.val("SELECT COUNT(*) FROM changes") == c_before
        assert site.db.val("SELECT COUNT(*) FROM notify_outbox") == o_before

        # 6. Metadata run finishing -> 1 surflex.metadata.done change & info alert; ladder after does NOT duplicate
        site.app.state.changes.notifier.flush_once()
        desk.got.clear()
        site.db.x("UPDATE items SET status='processing' WHERE id=?", (pid,))
        site.db.x("DELETE FROM jobs WHERE item_id=?", (pid,))
        jid = site.db.x(
            "INSERT INTO jobs(item_id, stage, lane, state, created, only) VALUES(?,?,?,?,?,0)",
            (pid, "summary", "ml", "running", s_db.now()),
        ).lastrowid
        orig_run = site.app.state.pipeline.run
        site.app.state.pipeline.run = lambda stage, iid, rep: "Drama; mood calm"
        try:
            site.app.state.queue._run(site.db.one("SELECT * FROM jobs WHERE id=?", (jid,)))
            cm = site.do("GET", "/changes?limit=1")["changes"][0]
            assert cm["kind"] == "surflex.metadata.done" and cm["object"] == f"title:{pid}"
            assert cm["actor"] == {"type": "app", "name": "Surflex", "via": "system"}
            # Ladder finishing afterward must NOT emit a second metadata.done
            cnt = site.db.val("SELECT COUNT(*) FROM changes WHERE kind='surflex.metadata.done'")
            ljid = site.db.val("SELECT id FROM jobs WHERE item_id=? AND stage='ladder'", (pid,))
            site.app.state.queue._run(site.db.one("SELECT * FROM jobs WHERE id=?", (ljid,)))
            assert site.db.val("SELECT COUNT(*) FROM changes WHERE kind='surflex.metadata.done'") == cnt
        finally:
            site.app.state.pipeline.run = orig_run

        # 7. Trash, restore, empty trash (2 items -> 2 tombstones, ONE alert)
        site.app.state.changes.notifier.flush_once()
        desk.got.clear()
        other_id = site.db.val("SELECT id FROM items WHERE id<>? AND missing=0 LIMIT 1", (pid,))
        t1 = site.do("POST", f"/items/{pid}/trash")
        site.do("POST", f"/admin/trash/{t1['id']}/restore")
        t2 = site.do("POST", f"/items/{pid}/trash")
        t3 = site.do("POST", f"/items/{other_id}/trash")
        site.app.state.changes.notifier.flush_once()
        desk.got.clear()
        site.do("DELETE", "/admin/trash")
        purged = site.do("GET", "/changes?kinds=title.purged")["changes"]
        assert len(purged) == 2
        assert site.db.val("SELECT COUNT(*) FROM notify_outbox") == 1
        site.app.state.changes.notifier.flush_once()
        assert len(desk.got) == 1 and desk.got[0]["needs"] == "info"

        # 7b. Catch-up batch (3 items -> 1 metadata.done change, 1 alert)
        desk.got.clear()
        batch_ids = [r["id"] for r in site.db.q("SELECT id FROM items WHERE missing=0 LIMIT 3")]
        site.db.set_meta("catchup:tmdb", json.dumps({"total": 3, "done": 0, "libs": [], "last_id": "", "last_title": ""}))
        jids = [
            site.db.x("INSERT INTO jobs(item_id, stage, lane, state, created, only) VALUES(?,?,?,?,?,1)",
                      (iid, "tmdb", "ml", "queued", s_db.now())).lastrowid
            for iid in batch_ids
        ]
        orig_run = site.app.state.pipeline.run
        site.app.state.pipeline.run = lambda stage, iid, rep: "matched"
        try:
            for jid in jids:
                site.db.x("UPDATE jobs SET state='running' WHERE id=?", (jid,))
                site.app.state.queue._run(site.db.one("SELECT * FROM jobs WHERE id=?", (jid,)))
        finally:
            site.app.state.pipeline.run = orig_run
        c_batch = site.do("GET", "/changes?limit=1")["changes"][0]
        assert c_batch["kind"] == "surflex.metadata.done" and "3 titles" in c_batch["summary"]
        assert site.db.val("SELECT COUNT(*) FROM notify_outbox") == 1
        site.app.state.changes.notifier.flush_once()
        assert len(desk.got) == 1 and desk.got[0]["needs"] == "info"

        # 8. Private library visibility: Sam never sees Private items or library edits; member-shared library works
        priv_row = site.db.one("SELECT * FROM libraries WHERE id=?", (site.private["id"],))
        film(site.media / "Private", "Hidden.Movie.2022.mkv")
        site.app.state.scanner.scan(priv_row)
        assert not any("Hidden Movie" in c["title"] for c in site.do("GET", "/changes?limit=200", token=sam_tok)["changes"])
        assert any("Hidden Movie" in c["title"] for c in site.do("GET", "/changes?limit=200")["changes"])

        # Library edit & delete never expose file paths
        site.do("PATCH", f"/admin/libraries/{site.private['id']}", {"name": "Vault"})
        cl = site.do("GET", "/changes?limit=1")["changes"][0]
        assert cl["kind"] == "surflex.library.updated" and "Renamed, was Private" in cl["summary"]
        assert str(tmp_path) not in json.dumps(cl)
        site.do("DELETE", f"/admin/libraries/{site.private['id']}")
        cd = site.do("GET", "/changes?limit=1")["changes"][0]
        assert cd["kind"] == "surflex.library.deleted" and cd["title"] == "Vault"
        assert not any(c["kind"].startswith("surflex.library.") for c in site.do("GET", "/changes?limit=200", token=sam_tok)["changes"])

        # Every single alert ever sent was `info` and contained no filesystem path
        site.app.state.changes.notifier.flush_once()
        assert all(a["needs"] == "info" for a in desk.got)
        assert str(tmp_path) not in json.dumps(desk.got)
    finally:
        site.close()
        desk.close()


def test_no_alert_without_settings_and_atomic_transactions(tmp_path: Path) -> None:
    site = Site(tmp_path)  # NOTIFY_URL and NOTIFY_KEY empty!
    try:
        f1 = film(site.media / "Movies", "Silver.Creek.2021.1080p.mkv")
        movies_row = site.db.one("SELECT * FROM libraries WHERE id=?", (site.movies["id"],))
        site.app.state.scanner.scan(movies_row)
        assert site.db.val("SELECT COUNT(*) FROM notify_outbox") == 0
        row = site.db.one("SELECT id, title FROM items LIMIT 1")
        assert row is not None
        pid, orig_title = row["id"], row["title"]

        # Now turn on alerts and install a failing trigger on notify_outbox
        woken: list[int] = []
        queued: list[str] = []
        notifier = Notifier("surflex", site.db.path, "http://127.0.0.1:9", "k")
        notifier.wake = lambda: woken.append(1)  # type: ignore[method-assign]
        site.app.state.changes.notifier = notifier
        site.app.state.scanner.on_new = lambda iid: queued.append(iid)
        site.db.x("CREATE TRIGGER broken BEFORE INSERT ON notify_outbox BEGIN SELECT RAISE(ABORT, 'full'); END")

        ch_before = site.db.val("SELECT COUNT(*) FROM changes")
        au_before = site.db.val("SELECT COUNT(*) FROM audit")

        # 1. Edit rolls back completely
        with pytest.raises(sqlite3.Error):
            site.do("PATCH", f"/items/{pid}", {"title": "Should Rollback"}, ok=False)
        assert site.db.val("SELECT title FROM items WHERE id=?", (pid,)) == orig_title
        assert site.db.val("SELECT COUNT(*) FROM changes") == ch_before
        assert site.db.val("SELECT COUNT(*) FROM audit") == au_before
        assert woken == []

        # 2. Scan rolls back completely and does NOT fire on_new
        film(site.media / "Movies", "Rollback.Scan.2022.1080p.mkv")
        with pytest.raises(sqlite3.Error):
            site.app.state.scanner.scan(movies_row)
        assert site.db.val("SELECT COUNT(*) FROM items WHERE title='Rollback Scan'") == 0
        assert site.db.val("SELECT COUNT(*) FROM changes") == ch_before
        assert queued == [] and woken == []

        # 3. Trash put rolls back DB AND moves file back to original path
        with pytest.raises(sqlite3.Error):
            site.do("POST", f"/items/{pid}/trash", ok=False)
        assert f1.exists()
        assert site.db.val("SELECT missing FROM items WHERE id=?", (pid,)) == 0
        assert site.db.val("SELECT COUNT(*) FROM trash") == 0
        assert site.db.val("SELECT COUNT(*) FROM changes") == ch_before

        # 4. Trash purge rolls back DB AND keeps trashed file on disk
        site.db.x("DROP TRIGGER broken")
        tr = site.do("POST", f"/items/{pid}/trash")
        assert not f1.exists()
        trashed_files = list((site.media / "Movies" / ".surflex-trash").rglob("*.mkv"))
        assert len(trashed_files) == 1
        ch_before = site.db.val("SELECT COUNT(*) FROM changes")
        site.db.x("CREATE TRIGGER broken BEFORE INSERT ON notify_outbox BEGIN SELECT RAISE(ABORT, 'full'); END")
        with pytest.raises(sqlite3.Error):
            site.do("DELETE", f"/admin/trash/{tr['id']}", ok=False)
        assert trashed_files[0].exists()
        assert site.db.val("SELECT COUNT(*) FROM trash") == 1
        assert site.db.val("SELECT COUNT(*) FROM items WHERE id=?", (pid,)) == 1
        assert site.db.val("SELECT COUNT(*) FROM changes") == ch_before
    finally:
        site.close()


def test_mcp_from_to_changes_and_actor_via(tmp_path: Path) -> None:
    site = Site(tmp_path)
    try:
        film(site.media / "Movies", "River.Song.2023.1080p.mkv")
        movies_row = site.db.one("SELECT * FROM libraries WHERE id=?", (site.movies["id"],))
        site.app.state.scanner.scan(movies_row)
        pid = site.db.val("SELECT id FROM items WHERE title='River Song'")
        site.db.x("UPDATE items SET playable=1, status='ready', genres=? WHERE id=?", ('["Drama"]', pid))
        site.app.state.catalog.index(pid)

        read_k = site.make_key(name="ReaderBot", scope="read")
        full_k = site.make_key(name="EditorBot", scope="full")

        hello = mcp_rpc(site.client, read_k, "initialize",
                        {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        assert "call `changes` with a time range such as `yesterday` or `last 7 days`." in hello["instructions"]

        schema = {t["name"]: set(t["inputSchema"].get("properties", {})) for t in mcp_rpc(site.client, read_k, "tools/list")["tools"]}
        assert not any("from_" in props for props in schema.values())
        for tool in ("search", "list_titles", "list_genres", "changes"):
            assert {"from", "to"} <= schema[tool], tool

        def call(tool: str, key: str = read_k, **args: Any) -> Any:
            res = mcp_rpc(site.client, key, "tools/call", {"name": tool, "arguments": args})
            text = res["content"][0]["text"]
            return ("ERR", text) if res.get("isError") else json.loads(text)

        assert call("list_titles", **{"from": "today"})["total"] == 1
        assert call("list_titles", **{"from": "yesterday"})["total"] == 0
        assert call("search", query="river", **{"from": "today"})["titles"]
        assert call("search", query="river", **{"to": "2020-01-01"}) == {"found": "Nothing matches."}
        assert call("list_genres", **{"from": "today"}) == [{"name": "Drama", "count": 1}]
        assert call("list_genres", **{"from": "yesterday"}) == []

        # Edit via MCP records actor.via == "mcp" and actor.type == "agent"
        call("edit_title", full_k, id=pid, year=2024)
        ch = call("changes", **{"from": "today", "kinds": ["title.updated"]})["changes"]
        assert len(ch) == 1 and ch[0]["actor"] == {"type": "agent", "name": "EditorBot", "via": "mcp"}
        assert ch[0]["summary"] == "Changed year"
        # Bad `from` over MCP returns error with examples
        err = call("changes", **{"from": "someday maybe"})
        assert err[0] == "ERR" and "last 7 days" in err[1]
    finally:
        site.close()


def test_what_happens_during_a_scan_stays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The walk can take minutes: a film deleted or uploaded meanwhile must not be written over at its end."""
    from surflex import scanner as s_scan

    o = Old(tmp_path)
    folder = tmp_path / "films"
    folder.mkdir()
    for n in ("Kept (2001).mkv", "Deleted (2002).mkv", "Deleted late (2003).mkv"):
        film(folder, n)
    o.db.x("INSERT INTO libraries(id, name, path, kind, access, created) VALUES('walk','Walk',?,'movies','everyone',1)", (str(folder),))
    lib = o.db.one("SELECT * FROM libraries WHERE id='walk'")
    scan, trash = o.app.state.scanner, o.app.state.trash
    assert scan.scan(lib)["added"] == 3
    rows = {r["title"]: r for r in o.db.q("SELECT * FROM items WHERE library_id='walk'")}
    # changed on disk, so the scan would also set it up again
    os.utime(folder / "Deleted (2002).mkv", (1, 1))
    real = os.walk

    def slow(root: Any, **kw: Any) -> Any:
        yield from real(root, **kw)
        trash.put([rows["Deleted"]], "movie", "Deleted")
        scan.add(lib, film(folder, "Uploaded (2004).mkv"))

    def early(root: Any, **kw: Any) -> Any:
        trash.put([rows["Deleted late"]], "movie", "Deleted late")
        yield from real(root, **kw)

    monkeypatch.setattr(s_scan.os, "walk", slow)
    assert scan.scan(lib)["changed"] == 0
    monkeypatch.setattr(s_scan.os, "walk", early)
    assert scan.scan(lib)["missing"] == 0
    monkeypatch.setattr(s_scan.os, "walk", real)          # it is everybody's os.walk, and putting a film back measures its folder
    state = {r["title"]: r["missing"] for r in o.db.q("SELECT title, missing FROM items WHERE library_id='walk'")}
    assert state == {"Kept": 0, "Deleted": 2, "Deleted late": 2, "Uploaded": 0}
    for e in o.db.q("SELECT id FROM trash WHERE title LIKE 'Deleted%'"):
        assert trash.restore(e["id"])["restored"] == 1
    assert (folder / "Deleted (2002).mkv").is_file() and (folder / "Deleted late (2003).mkv").is_file()


def test_a_title_is_hidden_while_its_files_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from surflex import trash as s_trash

    o = Old(tmp_path)
    folder = tmp_path / "films"
    folder.mkdir()
    film(folder, "Moving (2001).mkv")
    o.db.x("INSERT INTO libraries(id, name, path, kind, access, created) VALUES('mv','Mv',?,'movies','everyone',1)", (str(folder),))
    o.app.state.scanner.scan(o.db.one("SELECT * FROM libraries WHERE id='mv'"))
    it = o.db.one("SELECT * FROM items WHERE library_id='mv'")
    seen: list[int] = []
    real = s_trash.shutil.move

    def move(a: str, b: str) -> Any:
        seen.append(o.db.val("SELECT missing FROM items WHERE id=?", (it["id"],)))
        return real(a, b)

    monkeypatch.setattr(s_trash.shutil, "move", move)
    monkeypatch.setattr(o.app.state.changes, "record", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        o.app.state.trash.put([it], "movie", "Moving")
    assert seen[0] == 2
    again = o.db.one("SELECT missing, path FROM items WHERE id=?", (it["id"],))
    assert again == {"missing": 0, "path": it["path"]} and Path(it["path"]).is_file()
    assert not o.db.q("SELECT id FROM trash WHERE title='Moving'")
