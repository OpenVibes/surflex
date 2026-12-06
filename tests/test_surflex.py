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
