"""What happens to a file after it's found, stage by stage.

Videos: probe → package → frames → tmdb → vision → speech → summary
Photos: photo → vision

`probe` and `package` must work for a video to play; the rest only add knowledge, so a failure there
is logged and the queue moves on."""

from __future__ import annotations

import logging
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import media
from .config import Settings
from .db import DB, jdump, jload, now
from .gpu import NeedGPU, cuda_ok
from .ml import TMDB, Speech, Vision, Writer

log = logging.getLogger("surflex.pipeline")

STAGES = {
    "video": ["probe", "package", "frames", "tmdb", "vision", "speech", "summary", "ladder"],
    "photo": ["photo", "vision"],
}
# Three lanes, one worker each: quick ffmpeg work, the models, and the slow low-speed encodes, so a long
# encode never holds up new files becoming playable.
LANE = {"probe": "media", "package": "media", "frames": "media", "photo": "media",
        "tmdb": "ml", "vision": "ml", "speech": "ml", "summary": "ml", "ladder": "encode"}
LANES = ("media", "ml", "encode")
FILMS = ("movie", "episode")
CRITICAL = {"probe", "package", "photo"}
LABELS = {"probe": "Reading the file", "package": "Preparing for streaming", "frames": "Taking preview frames",
          "tmdb": "Looking up details", "vision": "Looking at the pictures", "speech": "Listening for dialogue",
          "summary": "Writing the synopsis", "photo": "Making thumbnails",
          "ladder": "Making low-speed versions"}


class Skip(Exception):
    """The stage has nothing to do (no model installed, nothing to read…)."""


def stages_for(kind: str) -> list[str]:
    return STAGES["photo" if kind == "photo" else "video"]


def next_stage(kind: str, stage: str) -> str | None:
    s = stages_for(kind)
    i = s.index(stage) if stage in s else -1
    return s[i + 1] if 0 <= i < len(s) - 1 else None


def to_blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float16).tobytes()


def from_blob(b: bytes | None) -> np.ndarray | None:
    if not b:
        return None
    return np.frombuffer(b, dtype=np.float16).astype(np.float32)


# ---------------------------------------------------------------------- picture measurements

def frame_stats(path: Path) -> dict[str, float]:
    """Brightness, contrast, sharpness and colourfulness of a still, all 0..1-ish."""
    from PIL import Image
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((320, 320))
        a = np.asarray(im, dtype=np.float32) / 255.0
    g = a.mean(2)
    lap = np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])
    rg = a[..., 0] - a[..., 1]
    yb = 0.5 * (a[..., 0] + a[..., 1]) - a[..., 2]
    colour = float(np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2))
    return {"bright": float(g.mean()), "contrast": float(g.std()), "sharp": float(lap.mean()), "colour": colour}


def heuristic_score(st: dict[str, float]) -> float:
    b = st["bright"]
    if b < 0.07 or b > 0.93 or st["contrast"] < 0.04:
        return -1.0
    light = 1 - abs(b - 0.42) * 1.6
    return 0.35 * light + 2.2 * min(st["sharp"], 0.12) + 0.9 * min(st["colour"], 0.35) + 0.8 * min(st["contrast"], 0.3)


def accent_colour(path: Path) -> str:
    """A vivid colour from the picture, for glows behind the title."""
    from PIL import Image
    import colorsys
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((96, 96))
        px = np.asarray(im, dtype=np.float32).reshape(-1, 3) / 255
    hsv = np.array([colorsys.rgb_to_hsv(*p) for p in px[::3]])
    weight = hsv[:, 1] * (1 - np.abs(hsv[:, 2] - 0.65))
    if weight.sum() < 1e-3:
        return "#5fd4ff"
    hues = (hsv[:, 0] * 24).astype(int) % 24
    best = np.bincount(hues, weights=weight, minlength=24).argmax()
    h = (best + 0.5) / 24
    r, g, b = colorsys.hsv_to_rgb(h, 0.62, 0.98)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


class Pipeline:
    def __init__(self, db: DB, settings: Settings, vision: Vision, speech: Speech, writer: Writer, tmdb: TMDB,
                 on_index: Callable[[str], None] | None = None):
        self.db, self.s = db, settings
        self.vision, self.speech, self.writer, self.tmdb = vision, speech, writer, tmdb
        self.on_index = on_index or (lambda _id: None)

    def dir(self, item_id: str) -> Path:
        return self.s.cache / "items" / item_id

    def item(self, item_id: str) -> dict[str, Any]:
        it = self.db.one("SELECT * FROM items WHERE id=?", (item_id,))
        if not it:
            raise Skip("item is gone")
        return it

    def update(self, item_id: str, **fields: Any) -> None:
        it = self.db.one("SELECT locked FROM items WHERE id=?", (item_id,))
        locked = set(jload(it["locked"], [])) if it else set()
        fields = {k: v for k, v in fields.items() if k not in locked}
        if not fields:
            return
        fields["updated"] = now()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.x(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))

    def set_stage(self, item_id: str, stage: str, info: Any) -> None:
        it = self.item(item_id)
        st = jload(it["stages"], {})
        st[stage] = info
        self.db.x("UPDATE items SET stages=? WHERE id=?", (jdump(st), item_id))

    def run(self, stage: str, item_id: str, report: Callable[[float], None]) -> str:
        fn = getattr(self, "stage_" + stage)
        try:
            return fn(self.item(item_id), report) or ""
        except NeedGPU as e:
            # The usual reason is Ollama still holding the synopsis model from the previous title: ask it
            # to let go and try once more before parking the job.
            if stage == "summary" or "memory" not in str(e) or not self.writer.unload():
                raise
            log.info("GPU memory full for %s; asked Ollama to unload %s and trying again", stage, self.s.llm)
            time.sleep(3)
            return fn(self.item(item_id), report) or ""

    # ------------------------------------------------------------------ video stages

    def stage_probe(self, it: dict[str, Any], report) -> str:
        info = media.probe(it["path"])
        if not info.get("vcodec"):
            raise media.MediaError("No video stream in this file.")
        taken = it["taken"]
        if not taken and info.get("created") and it["kind"] == "video":
            from datetime import datetime
            try:
                taken = datetime.fromisoformat(info["created"].replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        audio = [{k: a[k] for k in ("n", "lang", "label", "codec", "channels", "title", "default")} for a in info["audio"]]
        self.update(it["id"], duration=info.get("duration"), width=info.get("width"), height=info.get("height"),
                    vcodec=info.get("vcodec"), hdr=1 if info.get("hdr") else 0, audio=jdump(audio), taken=taken,
                    status="processing")
        self.set_stage(it["id"], "probe", info)
        res = f"{info.get('width')}x{info.get('height')}"
        return f"{info.get('vcodec')} {res}, {len(audio)} audio, {len(info['subs'])} subtitle tracks"

    def _info(self, it: dict[str, Any]) -> dict[str, Any]:
        info = jload(it["stages"], {}).get("probe")
        if not info:
            info = media.probe(it["path"])
        return info

    def stage_package(self, it: dict[str, Any], report) -> str:
        info = self._info(it)
        d = self.dir(it["id"])
        res = media.package(it["path"], d / "hls", info, self.s.hevc, report)
        subs = media.extract_subs(it["path"], d / "subs", info)
        auto = [s for s in jload(it["subs"], []) if s.get("source") == "auto"]
        self.update(it["id"], playable=1, subs=jdump(subs + auto))
        self.set_stage(it["id"], "package", res)
        return f"video {res['video']}, {len(subs)} subtitle tracks"

    def stage_frames(self, it: dict[str, Any], report) -> str:
        info = self._info(it)
        d = self.dir(it["id"]) / "frames"
        res = media.extract_frames(it["path"], d, info, report)
        rows = []
        dur = it["duration"] or info.get("duration") or 0
        for f in res["frames"]:
            st = frame_stats(d / "cand" / f["file"])
            score = heuristic_score(st)
            if it["kind"] in FILMS and dur > 600 and (f["t"] < 0.04 * dur or f["t"] > 0.9 * dur):
                score -= 0.5  # opening logos and end credits
            rows.append((it["id"], f["t"], f["file"], score))
        with self.db.tx():
            self.db.x("DELETE FROM frames WHERE item_id=?", (it["id"],))
            self.db.conn().executemany("INSERT OR REPLACE INTO frames(item_id, t, file, score) VALUES(?,?,?,?)", rows)
        art = jload(it["art"], {})
        art["trick"] = res["trick"]
        self.db.x("UPDATE items SET art=? WHERE id=?", (jdump(art), it["id"]))
        self._pick_art(it["id"])
        return f"{len(rows)} stills, {len(res['trick']['sprites'])} scrub sheets"

    def _pick_art(self, item_id: str) -> None:
        """Choose the best still as the card and backdrop picture."""
        it = self.item(item_id)
        best = self.db.one("SELECT t, file, score FROM frames WHERE item_id=? ORDER BY score DESC LIMIT 1", (item_id,))
        if not best:
            return
        d = self.dir(item_id)
        art = jload(it["art"], {})
        info = self._info(it)
        try:
            media.grab_frame(it["path"], best["t"], d / "art" / "still.jpg", info, 1920)
            # The full-size grab lands on the exact time, which can be a black frame at a cut even when the
            # keyframe that was scored looked fine. Keep the scored picture then.
            if best["score"] >= 0 and heuristic_score(frame_stats(d / "art" / "still.jpg")) < 0:
                raise media.MediaError("the full-size frame came out dark")
        except media.MediaError:
            shutil.copy(d / "frames" / "cand" / best["file"], d / "art" / "still.jpg")
        self._derive(d / "art" / "still.jpg", d / "art" / "still-card.jpg", 640)
        art["still"] = True
        accent = accent_colour(d / "art" / "still.jpg")
        self.db.x("UPDATE items SET art=?, best_t=?, accent=COALESCE(?, accent), updated=? WHERE id=?",
                  (jdump(art), best["t"], accent, now(), item_id))

    @staticmethod
    def _derive(src: Path, dest: Path, width: int) -> None:
        from PIL import Image
        with Image.open(src) as im:
            im = im.convert("RGB")
            im.thumbnail((width, width * 2))
            im.save(dest, "JPEG", quality=84, optimize=True, progressive=True)

    def stage_tmdb(self, it: dict[str, Any], report) -> str:
        if it["kind"] != "movie" or not self.tmdb.enabled:
            raise Skip("TMDB is off" if it["kind"] == "movie" else "not a movie")
        m = self.tmdb.lookup(it["title"], it["year"])
        if not m:
            raise Skip("no match on TMDB")
        d = self.dir(it["id"]) / "art"
        art = jload(it["art"], {})
        if m.get("poster") and self.tmdb.download(m["poster"], "w500", d / "poster.jpg"):
            art["poster"] = True
        if m.get("backdrop") and self.tmdb.download(m["backdrop"], "w1280", d / "backdrop.jpg"):
            self._derive(d / "backdrop.jpg", d / "backdrop-card.jpg", 640)
            art["backdrop"] = True
            self.update(it["id"], accent=accent_colour(d / "backdrop.jpg"))
        self.db.x("UPDATE items SET art=? WHERE id=?", (jdump(art), it["id"]))
        people = [{"name": n, "role": "Director"} for n in m["directors"]] + [{"name": n, "role": "Cast"} for n in m["cast"]]
        fields: dict[str, Any] = {"tmdb": jdump(m), "people": jdump(people)}
        if m.get("overview"):
            fields.update(overview=m["overview"], overview_src="tmdb")
        if m.get("genres"):
            fields["genres"] = jdump(m["genres"])
        if m.get("title"):
            fields["title"] = m["title"]
        self.update(it["id"], **fields)
        self.on_index(it["id"])
        return f"matched “{m.get('title')}” ({m.get('year')})"

    def stage_vision(self, it: dict[str, Any], report) -> str:
        if not self.vision.enabled:
            raise Skip("switched off on the Server page" if self.vision.available else "CLIP isn't installed or ML is off")
        if it["kind"] == "photo":
            p = self.dir(it["id"]) / "photo" / "thumb.webp"
            e = self.vision.images([p])
            tags = self.vision.scene_tags(e, single=True)
            self.update(it["id"], emb=to_blob(e[0]), tags=jdump(tags))
            self.on_index(it["id"])
            return ", ".join(tags) or "no clear tags"
        frames = self.db.q("SELECT t, file, score FROM frames WHERE item_id=? ORDER BY t", (it["id"],))
        if not frames:
            raise Skip("no frames")
        cand = self.dir(it["id"]) / "frames" / "cand"
        frames = [f for f in frames if (cand / f["file"]).exists()]
        embs = []
        for i in range(0, len(frames), 64):
            embs.append(self.vision.images([cand / f["file"] for f in frames[i:i + 64]]))
            report(min(0.9, (i + 64) / max(1, len(frames))))
        E = np.concatenate(embs)
        q = self.vision.frame_quality(E)
        rows = []
        for f, e, qq in zip(frames, E, q):
            score = f["score"] + 4.0 * float(qq) if f["score"] > -1 else f["score"]
            rows.append((to_blob(e), score, it["id"], f["t"]))
        with self.db.tx():
            self.db.conn().executemany("UPDATE frames SET emb=?, score=? WHERE item_id=? AND t=?", rows)
        usable = E[[i for i, f in enumerate(frames) if f["score"] > -1]] if any(f["score"] > -1 for f in frames) else E
        mean = usable.mean(0)
        mean /= (np.linalg.norm(mean) or 1)
        tags = self.vision.scene_tags(usable)
        guess = self.vision.genre_guess(usable) if it["kind"] in FILMS else []
        self.set_stage(it["id"], "vision", {"genre_guess": guess})
        self.update(it["id"], emb=to_blob(mean), tags=jdump(tags))
        self._pick_art(it["id"])
        self.on_index(it["id"])
        return f"{len(frames)} stills; sees {', '.join(tags[:5]) or 'nothing specific'}"

    def stage_speech(self, it: dict[str, Any], report) -> str:
        d = self.dir(it["id"])
        subs = jload(it["subs"], [])
        file_subs = [s for s in subs if s.get("source") == "file" and not s.get("forced")]
        english = [s for s in file_subs if s["lang"] in ("eng", "en")]
        if english:
            pick = sorted(english, key=lambda s: s.get("sdh", False))[0]
            cues = parse_vtt((d / "subs" / pick["file"]).read_text(errors="ignore"))
            self._save_transcript(it["id"], "subtitle", "en", cues)
            return f"read {len(cues)} lines from the {pick['label']} subtitles"
        audio = jload(it["audio"], [])
        if not audio:
            raise Skip("no audio")
        if not self.speech.enabled:
            if file_subs:
                cues = parse_vtt((d / "subs" / file_subs[0]["file"]).read_text(errors="ignore"))
                self._save_transcript(it["id"], "subtitle", file_subs[0]["lang"], cues)
                return f"read {len(cues)} lines from the {file_subs[0]['label']} subtitles"
            raise Skip("Whisper isn't installed or ML is off")
        if (it["duration"] or 0) > 5 * 3600:
            raise Skip("longer than 5 hours")
        track = next((a for a in audio if a["lang"] in ("eng", "en")), None) or \
            next((a for a in audio if a.get("default")), audio[0])
        wav = self.s.cache / "tmp" / f"{it['id']}.wav"
        try:
            media.extract_audio(it["path"], track["n"], wav)
            report(0.02)
            english_wanted = it["kind"] in FILMS
            lang, cues = self.speech.transcribe(wav, it["duration"] or 0, english_wanted, report)
        finally:
            wav.unlink(missing_ok=True)
        if not cues:
            raise Skip("no speech found")
        (d / "subs").mkdir(parents=True, exist_ok=True)
        (d / "subs" / "auto.vtt").write_text(to_vtt(cues))
        label = f"{media.lang_name(lang)} (auto)"
        it = self.item(it["id"])
        subs = [s for s in jload(it["subs"], []) if s.get("source") != "auto"]
        subs.append({"file": "auto.vtt", "lang": lang, "label": label, "forced": False, "sdh": False, "source": "auto"})
        self.update(it["id"], subs=jdump(subs))
        self._save_transcript(it["id"], "whisper", lang, cues)
        return f"wrote {len(cues)} {label} subtitle lines on {self.speech.device}"

    def _save_transcript(self, item_id: str, source: str, lang: str, cues: list[list]) -> None:
        with self.db.tx():
            self.db.x("INSERT OR REPLACE INTO transcripts(item_id, source, lang, cues) VALUES(?,?,?,?)",
                      (item_id, source, lang, jdump(cues)))
            self.db.x("DELETE FROM fts_lines WHERE item_id=?", (item_id,))
            self.db.conn().executemany("INSERT INTO fts_lines(item_id, t, text) VALUES(?,?,?)",
                                       [(item_id, c[0], c[2]) for c in cues if c[2]])

    def stage_summary(self, it: dict[str, Any], report) -> str:
        stages = jload(it["stages"], {})
        guess = (stages.get("vision") or {}).get("genre_guess") or []
        have_genres = bool(jload(it["genres"], []))
        if it["overview_src"] in ("tmdb", "user") and have_genres:
            raise Skip("already described")
        if self.writer.enabled and self.s.gpu_only and not cuda_ok():
            raise NeedGPU("no GPU for the synopsis model")
        if not self.writer.enabled:
            if guess and not have_genres and it["kind"] in FILMS:
                self.update(it["id"], genres=jdump(guess))
                self.on_index(it["id"])
                return "genres from the pictures"
            raise Skip("no LLM configured")
        tr = self.db.one("SELECT cues FROM transcripts WHERE item_id=?", (it["id"],))
        cues = jload(tr["cues"], []) if tr else []
        lines = sample_lines(cues, 140)
        try:
            title = f"{it['series']}, season {it['season']} episode {it['episode']}: {it['title']}" \
                if it["kind"] == "episode" else it["title"]
            out = self.writer.describe(title=title, year=it["year"], kind=it["kind"], duration=it["duration"],
                                       tags=jload(it["tags"], []), lines=lines, genres_hint=guess)
        except Exception as e:  # Ollama down or the model missing: fall back to the picture guess
            if guess and not have_genres and it["kind"] in FILMS:
                self.update(it["id"], genres=jdump(guess))
                self.on_index(it["id"])
            raise Skip(f"LLM unavailable ({type(e).__name__})")
        fields: dict[str, Any] = {"mood": out["mood"], "keywords": jdump(out["keywords"]), "maturity": out["maturity"]}
        if it["overview_src"] not in ("tmdb", "user") and out["overview"]:
            fields.update(overview=out["overview"], overview_src="ai")
        if not have_genres:
            g = out["genres"] or guess
            if it["kind"] in FILMS and g:
                fields["genres"] = jdump(g)
        self.update(it["id"], **fields)
        self.on_index(it["id"])
        return f"{', '.join(out['genres']) or 'no genres'}; mood {out['mood'] or '-'}"

    def stage_ladder(self, it: dict[str, Any], report) -> str:
        if not self.s.ladder:
            raise Skip("low-speed versions are turned off (SURFLEX_LADDER)")
        hls = self.dir(it["id"]) / "hls"
        if not (hls / "master.m3u8").exists():
            raise Skip("not packaged yet")
        res = media.ladder(it["path"], hls, self._info(it), self.s.ladder, report, self.s.encoder, self.s.gpu_only)
        if not res["rungs"]:
            raise Skip("the file is already small enough")
        self.set_stage(it["id"], "ladder", res)
        on = " on the GPU" if res.get("encoder") == "nvenc" else ""
        return ", ".join(f"{r['name']} {media.human(r['bytes'])}" for r in res["rungs"]) + on

    def measure(self, item_id: str) -> int:
        """Store how much disk this item's streams, stills and subtitles take."""
        total = media.tree_size(self.dir(item_id))
        self.db.x("UPDATE items SET disk=? WHERE id=?", (total, item_id))
        return total

    # ------------------------------------------------------------------ photos

    def stage_photo(self, it: dict[str, Any], report) -> str:
        info = media.photo_variants(it["path"], self.dir(it["id"]) / "photo")
        self.update(it["id"], width=info["width"], height=info["height"], taken=info["taken"] or it["mtime"],
                    playable=1, status="processing")
        self.set_stage(it["id"], "photo", {"camera": info["camera"]})
        self.on_index(it["id"])
        return f"{info['width']}x{info['height']}"


# ---------------------------------------------------------------------- subtitle text helpers

TS = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})")


def _ts(s: str) -> float:
    m = TS.search(s)
    if not m:
        return 0.0
    h, mi, se, ms = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(se) + int(ms) / 1000


def parse_vtt(text: str) -> list[list]:
    cues: list[list] = []
    blocks = re.split(r"\n\s*\n", text.replace("\r", ""))
    for b in blocks:
        lines = [x for x in b.strip().split("\n") if x.strip()]
        for i, line in enumerate(lines):
            if "-->" in line:
                a, _, z = line.partition("-->")
                body = " ".join(lines[i + 1:])
                body = re.sub(r"<[^>]+>|\{[^}]*\}", "", body).replace("\\N", " ").strip()
                if body:
                    cues.append([round(_ts(a), 2), round(_ts(z), 2), body])
                break
    return cues


def _fmt(t: float) -> str:
    h, rem = divmod(max(0.0, t), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"


def to_vtt(cues: list[list]) -> str:
    out = ["WEBVTT", ""]
    for a, z, text in cues:
        out += [f"{_fmt(a)} --> {_fmt(z)}", text, ""]
    return "\n".join(out)


def sample_lines(cues: list[list], n: int) -> list[str]:
    """Up to n lines spread evenly through the film, skipping music notes and very short ones."""
    good = [c[2] for c in cues if len(c[2]) > 12 and "♪" not in c[2]]
    if len(good) <= n:
        return good
    step = len(good) / n
    return [good[int(i * step)] for i in range(n)]
