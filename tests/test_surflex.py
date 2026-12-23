import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from surflex.app import create_app
from surflex.auth import totp_code
from surflex.config import Settings
from surflex.identify import parse
from surflex.pipeline import parse_vtt, to_vtt

HAVE_FFMPEG = shutil.which("ffmpeg") is not None
PW = "correct horse battery"


def make_movie(path: Path, seconds: int = 14) -> None:
    srt = path.with_suffix(".srt")
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nHello there.\n\n"
                   "2\n00:00:04,000 --> 00:00:07,000\nGet busy living or get busy dying.\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=640x360:r=24:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=f=440:d={seconds}", "-f", "lavfi", "-i", f"sine=f=660:d={seconds}",
                    "-i", str(srt), "-map", "0", "-map", "1", "-map", "2", "-map", "3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "48", "-c:a:0", "ac3", "-c:a:1", "aac",
                    "-c:s", "srt", "-metadata:s:a:0", "language=hin", "-metadata:s:a:1", "language=eng",
                    "-metadata:s:s:0", "language=eng", str(path)], check=True)
    srt.unlink()


def make_photo(path: Path) -> None:
    from PIL import Image
    Image.new("RGB", (800, 600), (200, 120, 40)).save(path, "JPEG", quality=90)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    media = tmp_path / "media"
    (media / "Movies").mkdir(parents=True)
    (media / "Pictures").mkdir()
    monkeypatch.setenv("SURFLEX_LIBRARIES", f"Movies={media / 'Movies'}:auto;Pictures={media / 'Pictures'}:photos")
    s = Settings(data=tmp_path / "data", cache=tmp_path / "cache", media_root=media, uploads=tmp_path / "uploads",
                 ml=False, llm="", scan_interval=0)
    return s, media


def owner(c: TestClient) -> dict:
    r = c.post("/api/v1/auth/register", json={"email": "Owner@Example.com", "password": PW, "name": "Ada"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def wait_ready(c: TestClient, h: dict, n: int, timeout: float = 120) -> list:
    end = time.time() + timeout
    while time.time() < end:
        jobs = c.get("/api/v1/admin/jobs", headers=h).json()
        if jobs["counts"]["queued"] == 0 and jobs["counts"]["running"] == 0 and \
                sum(jobs["counts"].values()) >= n:
            return jobs["jobs"]
        time.sleep(0.5)
    raise AssertionError(f"pipeline didn't finish: {jobs}")


def test_identify():
    g = parse("Movies/Paper.Lanterns.Over.The.River.2022.720P.Web-Dl.Hindi.English.Msubs.ExampleSite.org.mkv")
    assert g["kind"] == "movie" and g["year"] == 2022 and g["title"] == "Paper Lanterns Over The River"
    cam = parse("Movies/Paper.Lanterns.Over.The.River.2022.720P.Camrip.Hindi.Eng.Group-1.mkv")
    assert cam["title_key"] == g["title_key"] and cam["quality"] < g["quality"]
    assert parse("Videos/20261031_213543.mp4")["kind"] == "video"
    assert parse("x/Year_in_Review_2026.mp4")["kind"] == "video"
    wa = parse("Videos/VID-20261108-WA0004.mp4")
    assert wa["kind"] == "video" and wa["title"] == "8 Nov 2026 · WhatsApp"
    assert parse("x/IMG_0001.HEIC")["kind"] == "photo"
    ep = parse("Movies/Night.Harbor.S04E06.The.Long.Tide.1080P.Hindi.English.Esubs.ExampleSite.zone.mkv")
    assert (ep["kind"], ep["series"], ep["season"], ep["episode"], ep["title"]) == \
        ("episode", "Night Harbor", 4, 6, "The Long Tide")
    ep2 = parse("Downloads/Night.Harbor.S04E07.1080p.WEB.mkv")
    assert ep2["series_key"] == ep["series_key"] and ep2["title"] == "Episode 7"
    assert parse("Movies/Riverbend-The.Movie.2026.1080p.HDTC.Hindi-LiNE.HC-ESub.x264-ReleaseGroup.mkv")["title"] \
        == "Riverbend: The Movie"


def test_vtt_roundtrip():
    cues = [[1.0, 2.5, "Hi"], [3.0, 4.25, "There"]]
    assert parse_vtt(to_vtt(cues)) == cues


def test_accounts_keys_invites_and_two_step(env):
    s, _ = env
    with TestClient(create_app(s)) as c:
        assert c.get("/api/v1/auth/state").json()["setup"] is True
        h = owner(c)
        me = c.get("/api/v1/me", headers=h).json()
        assert me["role"] == "owner" and me["email"] == "owner@example.com"
        # sign-up is closed after the first account
        r = c.post("/api/v1/auth/register", json={"email": "x@example.com", "password": PW})
        assert r.status_code == 403
        assert c.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "nope"}).status_code == 401
        assert c.get("/api/v1/home").status_code == 401

        # read-only API key
        k = c.post("/api/v1/me/keys", json={"name": "script", "scope": "read"}, headers=h).json()
        kh = {"Authorization": f"Bearer {k['key']}"}
        assert k["key"].startswith("sfk_")
        assert c.get("/api/v1/home", headers=kh).status_code == 200
        assert c.post("/api/v1/me/keys", json={"name": "x"}, headers=kh).status_code == 403
        assert c.get("/api/v1/home", headers={"X-Api-Key": k["key"]}).status_code == 200

        # invite a member
        inv = c.post("/api/v1/admin/invites", json={"email": "bob@example.com", "role": "member"}, headers=h).json()
        raw = inv["link"].split("/")[-1]
        assert c.get(f"/api/v1/auth/link/{raw}").json()["email"] == "bob@example.com"
        r = c.post(f"/api/v1/auth/link/{raw}", json={"password": PW, "name": "Bob"})
        assert r.status_code == 200
        bh = {"Authorization": f"Bearer {r.json()['token']}"}
        assert c.get("/api/v1/admin/overview", headers=bh).status_code == 403
        assert c.post(f"/api/v1/auth/link/{raw}", json={"password": PW}).status_code == 404  # one use

        # admin reset link signs Bob out everywhere
        bob = next(u for u in c.get("/api/v1/admin/users", headers=h).json()["users"] if u["email"] == "bob@example.com")
        reset = c.post(f"/api/v1/admin/users/{bob['id']}/reset", headers=h).json()["link"].split("/")[-1]
        assert c.post(f"/api/v1/auth/link/{reset}", json={"password": "a different password"}).status_code == 200
        assert c.get("/api/v1/me", headers=bh).status_code == 401

        # two-step sign-in
        setup = c.post("/api/v1/me/totp/setup", headers=h).json()
        assert "<svg" in setup["qr"]
        codes = c.post("/api/v1/me/totp/enable", json={"code": totp_code(setup["secret"])}, headers=h).json()["recovery"]
        r = c.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PW})
        assert r.status_code == 401 and r.json()["error"] == "totp_required"
        r = c.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PW,
                                               "code": totp_code(setup["secret"])})
        assert r.status_code == 200
        r = c.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PW, "code": codes[0]})
        assert r.status_code == 200
        r = c.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PW, "code": codes[0]})
        assert r.status_code == 401  # recovery codes work once

        # sessions list and password change ends the others
        assert len(c.get("/api/v1/me/sessions", headers=h).json()) >= 3
        assert c.post("/api/v1/me/password", json={"current": PW, "new": "another long password"}, headers=h).status_code == 200
        assert len(c.get("/api/v1/me/sessions", headers=h).json()) == 1
        acts = [a["action"] for a in c.get("/api/v1/admin/activity", headers=h).json()]
        assert "changed the password" in acts and "sign-in failed" in acts


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_pipeline_streaming_search_and_access(env):
    s, media = env
    make_movie(media / "Movies" / "The.Test.Film.2021.1080p.WEB-DL.x264.mkv")
    make_photo(media / "Pictures" / "IMG_0001.jpg")
    with TestClient(create_app(s)) as c:
        h = owner(c)
        c.post("/api/v1/admin/scan", headers=h)
        jobs = wait_ready(c, h, 9)
        failed = [j for j in jobs if j["state"] == "failed"]
        assert not failed, failed

        movies = c.get("/api/v1/browse?kind=movie", headers=h).json()
        assert len(movies) == 1 and movies[0]["title"] == "The Test Film" and movies[0]["year"] == 2021
        mid = movies[0]["id"]
        assert movies[0]["card"] and movies[0]["trick"]
        play = c.get(f"/api/v1/items/{mid}/play", headers=h).json()
        master = c.get(play["hls"])
        assert master.status_code == 200
        assert 'NAME="Hindi"' in master.text and 'NAME="English"' in master.text
        base = play["hls"].rsplit("/", 1)[0]
        vid = c.get(f"{base}/v/index.m3u8").text
        seg = next(line for line in vid.splitlines() if line.endswith(".m4s"))
        assert c.get(f"{base}/v/{seg}").status_code == 200
        assert c.get(f"{base}/../../../../etc/passwd").status_code == 404
        assert play["subs"] and c.get(play["subs"][0]["url"]).text.startswith("WEBVTT")
        assert c.get(play["hls"].replace("/m/", "/m/x")).status_code == 403

        # dialogue search finds the line and its time
        res = c.get("/api/v1/search", params={"q": "busy living"}, headers=h).json()
        assert res["lines"] and abs(res["lines"][0]["hits"][0]["t"] - 4.0) < 0.1
        assert c.get("/api/v1/search", params={"q": "test film"}, headers=h).json()["titles"]

        # progress → continue watching
        c.post(f"/api/v1/items/{mid}/progress", json={"position": 31, "duration": 120, "started": True}, headers=h)
        rows = {r["id"]: r for r in c.get("/api/v1/home", headers=h).json()["rows"]}
        assert "continue" in rows
        c.put(f"/api/v1/items/{mid}/mylist", headers=h)
        assert c.get("/api/v1/mylist", headers=h).json()[0]["id"] == mid

        photos = c.get("/api/v1/browse?kind=photo", headers=h).json()
        assert len(photos) == 1

        # library access: a member can't see an admins-only library, or its media
        inv = c.post("/api/v1/admin/invites", json={"role": "member"}, headers=h).json()["link"].split("/")[-1]
        bh = {"Authorization": "Bearer " + c.post(f"/api/v1/auth/link/{inv}",
                                                    json={"password": PW, "email": "m@example.com"}).json()["token"]}
        lib = next(l for l in c.get("/api/v1/admin/libraries", headers=h).json() if l["name"] == "Movies")
        c.patch(f"/api/v1/admin/libraries/{lib['id']}", json={"access": "admins"}, headers=h)
        assert c.get(f"/api/v1/items/{mid}", headers=bh).status_code == 404
        mt = c.get("/api/v1/media-token", headers=bh).json()["base"]
        assert c.get(f"{mt}items/{mid}/hls/master.m3u8").status_code == 404
        assert c.get("/api/v1/browse?kind=movie", headers=bh).json() == []

        # metadata edits stick
        r = c.patch(f"/api/v1/items/{mid}", json={"title": "Renamed", "genres": ["Drama"]}, headers=h).json()
        assert r["title"] == "Renamed" and "title" in r["locked"]

        # changing the password voids media links
        c.post("/api/v1/me/password", json={"current": PW, "new": "brand new password"}, headers=h)
        assert c.get(play["hls"]).status_code == 403


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_shows_low_speed_versions_and_storage(env):
    s, media = env
    make_movie(media / "Movies" / "Harbour.Watch.S01E02.The.Fog.1080p.WEB.mkv", 8)
    make_movie(media / "Movies" / "Harbour.Watch.S01E01.Pilot.1080p.WEB.mkv", 8)
    with TestClient(create_app(s)) as c:
        h = owner(c)
        c.post("/api/v1/admin/scan", headers=h)
        jobs = wait_ready(c, h, 16)
        assert not [j for j in jobs if j["state"] == "failed"]
        assert c.get("/api/v1/browse?kind=movie", headers=h).json() == []

        shows = c.get("/api/v1/browse?kind=show", headers=h).json()
        assert len(shows) == 1 and shows[0]["title"] == "Harbour Watch" and shows[0]["episodes"] == 2
        show = c.get(f"/api/v1/shows/{shows[0]['show']}", headers=h).json()
        eps = show["season_list"][0]["episodes"]
        assert [e["episode"] for e in eps] == [1, 2] and eps[0]["title"] == "Pilot"
        assert show["next"]["episode"] == 1
        rows = {r["id"]: r for r in c.get("/api/v1/home", headers=h).json()["rows"]}
        assert rows["shows"]["items"][0]["show"] == shows[0]["show"]

        # the player gets the next episode, and the stream has a low-speed version next to the original
        play = c.get(f"/api/v1/items/{eps[0]['id']}/play", headers=h).json()
        assert play["next"]["id"] == eps[1]["id"] and play["series"] == "Harbour Watch"
        master = c.get(play["hls"]).text
        assert "v/index.m3u8" in master and "q240/index.m3u8" in master
        assert master.count("#EXT-X-STREAM-INF") == 2 and 'AUDIO="group_aud"' in master.split("q240")[0].split("\n")[-2]
        base = play["hls"].rsplit("/", 1)[0]
        low = c.get(f"{base}/q240/index.m3u8").text
        seg = next(line for line in low.splitlines() if line.endswith(".m4s"))
        assert c.get(f"{base}/q240/{seg}").status_code == 200
        assert play["versions"] == [{"height": 240, "name": "240p"}]

        # finishing an episode moves "up next" along
        c.post(f"/api/v1/items/{eps[0]['id']}/progress", json={"position": 8, "duration": 8, "started": True}, headers=h)
        assert c.get(f"/api/v1/shows/{shows[0]['show']}", headers=h).json()["next"]["episode"] == 2

        # disk use: per title and for the whole server
        d = c.get(f"/api/v1/items/{eps[0]['id']}", headers=h).json()
        st = d["storage"]
        assert st["original"] > 0 and st["streams"] > 0 and st["ladder"] > 0 and st["pictures"] > 0
        assert st["versions"][0]["name"] == "240p"
        o = c.get("/api/v1/admin/overview", headers=h).json()
        assert o["storage"]["ladder"] > 0 and o["storage"]["surflex"] >= o["storage"]["streams"] + o["storage"]["ladder"]
        assert o["counts"]["shows"] == 1 and o["counts"]["episodes"] == 2

        # a new episode joins the same show on the next scan
        make_movie(media / "Movies" / "Harbour.Watch.S01E03.1080p.WEB.mkv", 8)
        c.post("/api/v1/admin/scan", headers=h)
        wait_ready(c, h, 24)
        shows = c.get("/api/v1/browse?kind=show", headers=h).json()
        assert len(shows) == 1 and shows[0]["episodes"] == 3


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_gpu_only_waits_instead_of_using_the_cpu(env, monkeypatch):
    import dataclasses
    from surflex import media
    monkeypatch.setattr(media, "nvenc_ok", lambda fresh=False: False)  # no GPU here
    s, root = env
    s = dataclasses.replace(s, gpu_only=True)
    make_movie(root / "Movies" / "Night.Ferry.2021.1080p.WEB.mkv", 8)
    with TestClient(create_app(s)) as c:
        h = owner(c)
        c.post("/api/v1/admin/scan", headers=h)
        jobs = wait_ready(c, h, 8)
        waiting = [j for j in jobs if j["state"] == "waiting"]
        assert [j["stage"] for j in waiting] == ["ladder"] and "GPU" in waiting[0]["note"]
        assert not [j for j in jobs if j["state"] == "failed"]
        counts = c.get("/api/v1/admin/jobs", headers=h).json()["counts"]
        assert counts["waiting"] == 1
        # it plays (original only), and nothing was encoded on the CPU
        movie = c.get("/api/v1/browse?kind=movie", headers=h).json()[0]
        play = c.get(f"/api/v1/items/{movie['id']}/play", headers=h).json()
        master = c.get(play["hls"]).text
        assert "v/index.m3u8" in master and "q240" not in master and play["versions"] == []
        # asking again doesn't add a second job while one is waiting
        c.post("/api/v1/admin/scan", headers=h)
        assert c.get("/api/v1/admin/jobs", headers=h).json()["counts"]["waiting"] == 1


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_upload(env):
    s, media = env
    with TestClient(create_app(s)) as c:
        h = owner(c)
        src = media / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=24:d=4",
                        "-f", "lavfi", "-i", "sine=d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-shortest", str(src)], check=True)
        data = src.read_bytes()
        up = c.post("/api/v1/uploads", json={"name": "Birthday party.mp4", "size": len(data)}, headers=h).json()
        half = len(data) // 2
        assert c.put(f"/api/v1/uploads/{up['id']}?offset=0", content=data[:half], headers=h).status_code == 200
        assert c.put(f"/api/v1/uploads/{up['id']}?offset=0", content=data[half:], headers=h).status_code == 400
        assert c.put(f"/api/v1/uploads/{up['id']}?offset={half}", content=data[half:], headers=h).status_code == 200
        done = c.post(f"/api/v1/uploads/{up['id']}/complete", headers=h).json()
        assert done["item"]
        wait_ready(c, h, 7)
        vids = c.get("/api/v1/browse?kind=video", headers=h).json()
        assert vids and vids[0]["title"] == "Birthday party" and vids[0]["playable"]


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_trash_restore_and_delete_for_good(env):
    s, media = env
    folder = media / "Movies" / "Lake House (2020)"
    folder.mkdir()
    a = folder / "Lake.House.2020.1080p.WEB.mkv"
    b = media / "Movies" / "Lake.House.2020.Directors.Cut.720p.mkv"
    make_movie(a, 6)
    make_movie(b, 6)
    with TestClient(create_app(s)) as c:
        h = owner(c)
        c.post("/api/v1/admin/scan", headers=h)
        wait_ready(c, h, 10)
        movies = c.get("/api/v1/browse?kind=movie", headers=h).json()
        assert len(movies) == 1 and movies[0]["versions"] == 2
        mid = movies[0]["id"]
        ids = [v["id"] for v in c.get(f"/api/v1/items/{mid}", headers=h).json()["versions"]]
        assert c.get(f"/api/v1/items/{mid}", headers=h).json()["trash_days"] == 30
        c.put(f"/api/v1/items/{mid}/mylist", headers=h)

        # members can't delete
        inv = c.post("/api/v1/admin/invites", json={"role": "member"}, headers=h).json()["link"].split("/")[-1]
        bh = {"Authorization": "Bearer " + c.post(f"/api/v1/auth/link/{inv}",
                                                    json={"password": PW, "email": "m@example.com"}).json()["token"]}
        assert c.post(f"/api/v1/items/{mid}/trash", headers=bh).status_code == 403

        # a read-only library is refused before anything moves
        folder.chmod(0o555)
        try:
            r = c.post(f"/api/v1/items/{mid}/trash", headers=h)
            assert r.status_code == 400 and "read-only" in r.json()["message"]
            assert a.exists() and b.exists()
        finally:
            folder.chmod(0o755)

        # into the trash: both versions, their files and everything Surflex made
        r = c.post(f"/api/v1/items/{mid}/trash", headers=h)
        assert r.status_code == 200, r.text
        entry = r.json()
        assert entry["count"] == 2 and entry["days_left"] == 30 and entry["thumb"]
        assert not a.exists() and not b.exists() and not folder.exists()  # the emptied folder goes too
        assert len(list((media / "Movies" / ".surflex-trash").rglob("*.mkv"))) == 2
        assert not any((s.cache / "items" / i).exists() for i in ids)
        assert c.get("/api/v1/browse?kind=movie", headers=h).json() == []
        assert c.get(f"/api/v1/items/{mid}", headers=h).status_code == 404
        assert c.get("/api/v1/mylist", headers=h).json() == []
        assert not c.get("/api/v1/search", params={"q": "lake house"}, headers=h).json()["titles"]
        assert not c.get("/api/v1/search", params={"q": "busy living"}, headers=h).json()["lines"]
        mt = c.get("/api/v1/media-token", headers=h).json()["base"]
        assert c.get(f"{mt}items/{mid}/hls/master.m3u8").status_code == 404
        assert c.get(f"{mt}{entry['thumb']}").status_code == 200
        mb = c.get("/api/v1/media-token", headers=bh).json()["base"]
        assert c.get(f"{mb}{entry['thumb']}").status_code == 404
        # a rescan doesn't bring it back or call it missing
        c.post("/api/v1/admin/scan", headers=h)
        time.sleep(1.5)
        assert c.get("/api/v1/browse?kind=movie", headers=h).json() == []
        assert c.get("/api/v1/admin/overview", headers=h).json()["missing"] == 0
        listing = c.get("/api/v1/admin/trash", headers=h).json()
        assert listing["entries"][0]["title"] == "Lake House" and listing["entries"][0]["by"] == "Ada"

        # put back: same places, still playable, still in my list
        r = c.post(f"/api/v1/admin/trash/{entry['id']}/restore", headers=h).json()
        assert r["restored"] == 2 and not r["renamed"]
        assert a.exists() and b.exists() and not (media / "Movies" / ".surflex-trash").exists()
        got = c.get(f"/api/v1/items/{mid}", headers=h).json()
        assert got["playable"] and len(got["versions"]) == 2
        assert c.get(f"/api/v1/items/{mid}/play", headers=h).status_code == 200
        assert c.get("/api/v1/mylist", headers=h).json()[0]["id"] == mid
        assert c.get("/api/v1/search", params={"q": "lake house"}, headers=h).json()["titles"]
        assert c.get("/api/v1/admin/trash", headers=h).json()["entries"] == []

        # just one version, then a new file at the same place while the old one is in the trash
        r = c.post(f"/api/v1/items/{ids[0]}/trash", json={"scope": "item"}, headers=h).json()
        assert r["count"] == 1
        gone = next(p for p in (a, b) if not p.exists())
        gone.parent.mkdir(exist_ok=True)
        shutil.copyfile(next(p for p in (a, b) if p.exists()), gone)
        c.post("/api/v1/admin/scan", headers=h)
        wait_ready(c, h, 1)
        r2 = c.post(f"/api/v1/admin/trash/{r['id']}/restore", headers=h).json()
        assert r2["renamed"] and "(restored)" in r2["renamed"][0]

        # delete for good: files, streams and rows are gone
        e = c.post(f"/api/v1/items/{mid}/trash", headers=h).json()
        files = list((media / "Movies" / ".surflex-trash").rglob("*.mkv"))
        assert len(files) == 3
        r = c.delete(f"/api/v1/admin/trash/{e['id']}", headers=h).json()
        assert r["freed"] > 0 and not any(f.exists() for f in files)
        assert not (s.cache / "trash" / e["id"]).exists()
        assert c.get("/api/v1/admin/trash", headers=h).json()["entries"] == []
        app_db = c.app.state.db
        assert app_db.val("SELECT COUNT(*) FROM items WHERE kind='movie'") == 0
        assert app_db.val("SELECT COUNT(*) FROM fts_lines") == 0


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_trash_empties_itself_after_the_days_run_out(env):
    s, media = env
    make_movie(media / "Movies" / "Old.Film.1999.1080p.WEB.mkv", 4)
    with TestClient(create_app(s)) as c:
        h = owner(c)
        c.post("/api/v1/admin/scan", headers=h)
        wait_ready(c, h, 5)
        mid = c.get("/api/v1/browse?kind=movie", headers=h).json()[0]["id"]
        e = c.post(f"/api/v1/items/{mid}/trash", headers=h).json()
        trash = c.app.state.trash
        assert trash.purge_due() == 0
        c.app.state.db.x("UPDATE trash SET purge_at=? WHERE id=?", (time.time() - 1, e["id"]))
        assert trash.purge_due() == 1
        assert not list(media.rglob("*.mkv"))
        assert c.get("/api/v1/admin/trash", headers=h).json()["entries"] == []


def test_upload_to_a_chosen_folder(env):
    s, media = env
    with TestClient(create_app(s)) as c:
        h = owner(c)
        targets = c.get("/api/v1/uploads/targets", headers=h).json()
        movies = next(t for t in targets if t["label"] == "Movies")
        assert any(t["uploads"] for t in targets)
        (media / "Movies" / "Classics").mkdir()
        sub = next(t for t in c.get("/api/v1/uploads/targets", headers=h).json() if t["label"] == "Movies / Classics")
        assert c.post("/api/v1/uploads", json={"name": "x.mkv", "size": 10, "library": movies["library"],
                                               "folder": "../../etc"}, headers=h).status_code == 400
        data = b"\0" * 4096
        up = c.post("/api/v1/uploads", json={"name": "Night.Train.1987.mkv", "size": len(data),
                                             "library": sub["library"], "folder": sub["folder"]}, headers=h).json()
        assert (media / "Movies" / ".surflex-incoming" / up["id"]).exists()
        assert c.put(f"/api/v1/uploads/{up['id']}?offset=0", content=data, headers=h).status_code == 200
        done = c.post(f"/api/v1/uploads/{up['id']}/complete", headers=h).json()
        assert done["library"] == "Movies" and (media / "Movies" / "Classics" / "Night.Train.1987.mkv").exists()


def test_upload_skips_a_file_name_the_server_already_has(env):
    s, media = env
    with TestClient(create_app(s)) as c:
        h = owner(c)
        movies = next(t for t in c.get("/api/v1/uploads/targets", headers=h).json() if t["label"] == "Movies")
        data = b"\0" * 2048
        up = c.post("/api/v1/uploads", json={"name": "Paper.Lanterns.2003.mkv", "size": len(data),
                                             "library": movies["library"]}, headers=h).json()
        assert "skipped" not in up
        c.put(f"/api/v1/uploads/{up['id']}?offset=0", content=data, headers=h)
        item = c.post(f"/api/v1/uploads/{up['id']}/complete", headers=h).json()["item"]
        # the same name (case ignored) is skipped, whatever its size and wherever it was going
        again = c.post("/api/v1/uploads", json={"name": "paper.lanterns.2003.MKV", "size": 999}, headers=h).json()
        assert again["skipped"] and again["item"] == item and again["library"] == "Movies"
        assert not again["same_size"] and "Paper Lanterns" in again["title"]
        check = c.post("/api/v1/uploads/check", headers=h, json={"files": [
            {"name": "Paper.Lanterns.2003.mkv", "size": len(data)}, {"name": "Something.Else.mkv", "size": 5},
            {"name": "Paper_Lanterns_2003.mkv", "size": 5}]}).json()
        assert check[0]["item"] == item and check[0]["same_size"] and check[1] is None and check[2] is None
        # force uploads it anyway, next to the first one
        forced = c.post("/api/v1/uploads", json={"name": "Paper.Lanterns.2003.mkv", "size": len(data),
                                                 "library": movies["library"], "force": True}, headers=h).json()
        assert "skipped" not in forced and forced["id"]
        # photos only count with the same size: camera names repeat
        pic = media / "Pictures" / "IMG_0001.JPG"
        pic.parent.mkdir(exist_ok=True)
        pic.write_bytes(b"\xff\xd8" + b"\0" * 99998)
        c.post("/api/v1/admin/scan", headers=h)
        for _ in range(50):
            if c.post("/api/v1/uploads/check", headers=h, json={"files": [{"name": "IMG_0001.JPG", "size": 100000}]}).json()[0]:
                break
            time.sleep(0.1)
        got = c.post("/api/v1/uploads/check", headers=h, json={"files": [
            {"name": "IMG_0001.JPG", "size": 100000}, {"name": "IMG_0001.JPG", "size": 4000}]}).json()
        assert got[0] and got[0]["kind"] == "photo" and got[1] is None


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_model_switches_and_tmdb_key_from_the_app(env, monkeypatch):
    from surflex import ml
    s, media = env
    make_movie(media / "Movies" / "Blue.Harbour.2018.1080p.WEB.mkv", 4)
    looked = []

    def fake_check(self, key):
        if key != "a" * 32:
            raise ValueError("TMDB didn't accept that key.")

    def fake_lookup(self, title, year):
        looked.append((title, year, self.key))
        return None

    monkeypatch.setattr(ml.TMDB, "check", fake_check)
    monkeypatch.setattr(ml.TMDB, "lookup", fake_lookup)
    with TestClient(create_app(s)) as c:
        h = owner(c)
        c.post("/api/v1/admin/scan", headers=h)
        wait_ready(c, h, 5)
        md = c.get("/api/v1/admin/overview", headers=h).json()["models"]
        assert md["tmdb"]["has_key"] is False and md["clip"]["installed"] is False  # ML is off in tests
        assert not looked  # no key: nothing looked up

        r = c.patch("/api/v1/admin/models", json={"tmdb_key": "not-a-real-key-123"}, headers=h)
        assert r.status_code == 400 and "accept" in r.json()["message"]
        r = c.patch("/api/v1/admin/models", json={"tmdb_key": "a" * 32}, headers=h).json()
        assert r["tmdb"]["has_key"] and r["tmdb"]["key_hint"] == "…aaaa" and r["tmdb"]["pending"] == 1
        assert "a" * 32 not in c.get("/api/v1/admin/overview", headers=h).text  # never sent back whole

        before = c.get("/api/v1/admin/jobs", headers=h).json()["counts"]
        assert c.post("/api/v1/admin/models/tmdb/catch-up", headers=h).json() == {"queued": 1}
        wait_ready(c, h, 1)
        assert looked == [("Blue Harbour", 2018, "a" * 32)]
        after = c.get("/api/v1/admin/jobs", headers=h).json()["counts"]
        # only that one step ran, not every step after it
        assert sum(after.values()) - sum(before.values()) == 1

        # switching TMDB off: new lookups stop, the key stays
        r = c.patch("/api/v1/admin/models", json={"tmdb": False}, headers=h).json()
        assert r["tmdb"]["on"] is False and r["tmdb"]["has_key"]
        assert c.post("/api/v1/admin/models/tmdb/catch-up", headers=h).status_code == 400
        assert c.app.state.pipeline.tmdb.enabled is False
        # switches outlast a restart
    with TestClient(create_app(s)) as c:
        h = {"Authorization": "Bearer " + c.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PW}).json()["token"]}
        md = c.get("/api/v1/admin/overview", headers=h).json()["models"]
        assert md["tmdb"]["on"] is False and md["tmdb"]["has_key"]
        r = c.patch("/api/v1/admin/models", json={"tmdb_key": ""}, headers=h).json()
        assert r["tmdb"]["has_key"] is False
        # members can't change them
        inv = c.post("/api/v1/admin/invites", json={"role": "member"}, headers=h).json()["link"].split("/")[-1]
        bh = {"Authorization": "Bearer " + c.post(f"/api/v1/auth/link/{inv}",
                                                    json={"password": PW, "email": "m@example.com"}).json()["token"]}
        assert c.patch("/api/v1/admin/models", json={"clip": False}, headers=bh).status_code == 403


def test_master_playlist_codecs_and_single_versions():
    from surflex.media import fix_codecs, master_for
    master = "\n".join([
        "#EXTM3U", "#EXT-X-VERSION:7",
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="Hindi",DEFAULT=YES,URI="a0/index.m3u8"',
        '#EXT-X-STREAM-INF:BANDWIDTH=6000000,RESOLUTION=1280x688,CODECS="hvc1.2.4.L93.B01,mp4a.40.2",AUDIO="aud"',
        "v/index.m3u8", "",
        '#EXT-X-STREAM-INF:BANDWIDTH=1600000,RESOLUTION=894x480,CODECS="avc1.4d401f,mp4a.40.2",AUDIO="aud"',
        "q480/index.m3u8", ""])
    # Chrome refuses ffmpeg's long HEVC constraint byte; it must be two hex digits
    assert 'CODECS="hvc1.2.4.L93.B0,mp4a.40.2"' in fix_codecs(master)
    assert fix_codecs("hev1.1.6.L120.90.00") == "hev1.1.6.L120.90.00"
    assert fix_codecs("avc1.4d401f") == "avc1.4d401f"
    orig = master_for(master, "orig")
    assert "v/index.m3u8" in orig and "q480" not in orig and "a0/index.m3u8" in orig
    low = master_for(master, "q480")
    assert "q480/index.m3u8" in low and "v/index.m3u8" not in low and "a0/index.m3u8" in low
    assert master_for(master).count("#EXT-X-STREAM-INF") == 2
