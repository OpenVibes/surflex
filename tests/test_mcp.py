"""The MCP server: what an agent sees, and that a key can do no more there than anywhere else."""

import json
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from surflex.app import create_app
from surflex.scanner import MIN_VIDEO
from test_surflex import PW, env, owner  # noqa: F401 - env is a fixture

LOOK = {"search", "home", "list_titles", "list_genres", "get_title", "get_show", "processing_status", "changes"}
CHANGE = {"set_my_list", "rate_title", "set_watched", "edit_title", "scan_libraries"}


def film(folder, name):
    """A made-up file, just big enough for the scanner. It takes no space on the disk."""
    with open(folder / name, "wb") as f:
        f.truncate(MIN_VIDEO)


def rpc(c, key, method, params=None, status=200):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
               headers={"Accept": "application/json, text/event-stream", **({"Authorization": f"Bearer {key}"} if key else {})})
    assert r.status_code == status, r.text
    return r.json().get("result") if status == 200 else r.json()


def ask(c, key, tool, **args):
    """What the tool answers: its data, or the sentence it says no with."""
    got = rpc(c, key, "tools/call", {"name": tool, "arguments": args})
    text = got["content"][0]["text"]
    if got.get("isError"):
        return "NO: " + text
    try:
        return json.loads(text)
    except ValueError:
        return text


@pytest.fixture()
def site(env):
    """Two films, two episodes and a file only admins see. Nothing is processed: the tests put the words in themselves."""
    s, media = env
    for name in ("Paper.Lanterns.2003.1080p.mkv", "The.Glass.Orchard.2011.1080p.mkv", "Night.Harbor.S01E01.Low.Tide.mkv", "Night.Harbor.S01E02.The.Lamp.mkv"):
        film(media / "Movies", name)
    app = create_app(replace(s, workers=False))
    with TestClient(app) as c:
        h = owner(c)
        film(s.uploads, "Secret.Reel.1999.1080p.mkv")
        c.post("/api/v1/admin/scan", headers=h)
        db = app.state.db
        for _ in range(100):
            if db.val("SELECT COUNT(*) FROM items") == 5:
                break
            time.sleep(0.1)
        db.x("UPDATE items SET playable=1, status='ready', duration=5400, genres=?", ('["Drama"]',))
        ids = {r["title"]: r["id"] for r in db.q("SELECT id, title FROM items")}
        db.x("INSERT INTO fts_lines(item_id, t, text) VALUES(?,?,?)", (ids["Paper Lanterns"], 3725.4, "Follow the lanterns down to the river."))
        db.x("INSERT INTO fts_lines(item_id, t, text) VALUES(?,?,?)", (ids["Secret Reel"], 5, "Nobody knows about the river."))
        yield c, h, ids


def key_for(c, h, scope="full"):
    return c.post("/api/v1/me/keys", json={"name": "agent", "scope": scope}, headers=h).json()["key"]


def member(c, h):
    link = c.post("/api/v1/admin/invites", json={"email": "sam@example.com"}, headers=h).json()
    raw = next(v for v in link.values() if isinstance(v, str) and "sfi_" in v)
    raw = raw[raw.index("sfi_"):]
    r = c.post(f"/api/v1/auth/link/{raw}", json={"password": PW, "name": "Sam"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_no_key_no_entry(site):
    c, _, _ = site
    assert "sfk_" in rpc(c, "", "tools/list", status=401)["message"]
    rpc(c, "sfk_made-up", "tools/list", status=401)


def test_the_tools_say_whether_they_change_something(site):
    c, h, _ = site
    k = key_for(c, h)
    hello = rpc(c, k, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    assert hello["serverInfo"]["name"] == "Surflex" and "search" in hello["instructions"]
    tools = {t["name"]: t["annotations"] for t in rpc(c, k, "tools/list")["tools"]}
    assert {n for n, a in tools.items() if a["readOnlyHint"]} == LOOK
    assert {n for n, a in tools.items() if not a["readOnlyHint"] and not a["destructiveHint"]} == CHANGE


def test_finding_a_film_and_a_line(site):
    c, h, ids = site
    k = key_for(c, h, "read")
    got = ask(c, k, "search", query="lanterns")
    assert got["titles"][0]["title"] == "Paper Lanterns" and got["titles"][0]["minutes"] == 90
    line = got["spoken"][0]["lines"][0]
    assert line["text"].startswith("Follow the lanterns") and line["at"] == "1:02:05"
    assert line["link"] == f"http://testserver/#/watch/{ids['Paper Lanterns']}?t=3725"
    assert ask(c, k, "search", query="zeppelin") == {"found": "Nothing matches."}
    films = ask(c, k, "list_titles", genre="Drama", max_minutes=100, sort="title")
    assert [t["title"] for t in films["titles"]] == ["The Glass Orchard", "Paper Lanterns", "Secret Reel"] and films["total"] == 3
    assert ask(c, k, "list_titles", max_minutes=30)["total"] == 0
    assert ask(c, k, "get_title", id="nope").startswith("NO: Error executing tool get_title: Not found")
    show = ask(c, k, "search", query="harbor")["titles"][0]
    assert show["kind"] == "show" and show["up_next"].startswith("S1E1")
    assert [e["episode"] for e in ask(c, k, "get_show", show=show["show"])["season_list"][0]["episodes"]] == [1, 2]


def test_the_list_ratings_and_history(site):
    c, h, ids = site
    k, film = key_for(c, h), ids["Paper Lanterns"]
    ask(c, k, "set_my_list", id=film)
    ask(c, k, "rate_title", id=film, rating="like")
    ask(c, k, "set_watched", id=film)
    d = ask(c, k, "get_title", id=film)
    assert d["in_my_list"] and d["rating"] == "like" and d["watched"]
    assert "Paper Lanterns" not in [t["title"] for t in ask(c, k, "list_titles", unwatched=True)["titles"]]
    mine = next(r for r in ask(c, k, "home") if r["row"] == "My list")["titles"]
    assert [t["title"] for t in mine] == ["Paper Lanterns"] and "about" not in mine[0]
    ask(c, k, "set_my_list", id=film, on=False)
    ask(c, k, "rate_title", id=film, rating="none")
    ask(c, k, "set_watched", id=film, watched=False)
    d = ask(c, k, "get_title", id=film)
    assert not {"in_my_list", "rating", "watched"} & set(d)
    assert ask(c, k, "edit_title", id=film, year=2004)["year"] == 2004
    assert ask(c, k, "edit_title", id=film).startswith("NO: ")
    assert "Looking" in ask(c, k, "scan_libraries") and "counts" in ask(c, k, "processing_status")


def test_a_read_only_key_changes_nothing(site):
    c, h, ids = site
    k, film = key_for(c, h, "read"), ids["Paper Lanterns"]
    for tool, args in (("set_my_list", {}), ("set_my_list", {"on": False}), ("rate_title", {"rating": "like"}), ("set_watched", {}), ("edit_title", {"year": 1900})):
        assert ask(c, k, tool, id=film, **args).endswith("This API key can only read."), tool
    assert ask(c, k, "scan_libraries").endswith("This API key can only read.")
    assert ask(c, k, "get_title", id=film)["year"] == 2003


def test_a_member_sees_and_changes_only_what_is_theirs(site):
    c, h, ids = site
    k = key_for(c, member(c, h))
    assert "Secret Reel" not in json.dumps(ask(c, k, "list_titles"))
    got = ask(c, k, "search", query="river")
    assert [x["title"] for x in got["spoken"]] == ["Paper Lanterns"]
    assert ask(c, k, "get_title", id=ids["Secret Reel"]).endswith("Not found.")
    assert ask(c, k, "set_my_list", id=ids["Secret Reel"]).endswith("Not found.")
    for tool, args in (("edit_title", {"id": ids["Paper Lanterns"], "year": 1900}), ("scan_libraries", {}), ("processing_status", {})):
        assert ask(c, k, tool, **args).endswith("Only admins can do that."), tool


def test_links_use_the_public_address(env):
    s, media = env
    film(media / "Movies", "Paper.Lanterns.2003.1080p.mkv")
    app = create_app(replace(s, workers=False, public_url="http://films.example"))
    with TestClient(app) as c:
        h = owner(c)
        c.post("/api/v1/admin/scan", headers=h)
        for _ in range(100):
            got = ask(c, key_for(c, h, "read"), "list_titles")
            if got["total"]:
                break
            time.sleep(0.1)
        assert got["titles"][0]["link"].startswith("http://films.example/#/title/")
