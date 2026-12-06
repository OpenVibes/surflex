"""The models: CLIP for what's in a picture, Whisper for what's said, a local LLM (Ollama) for the
written synopsis, and optional TMDB lookups. Every model is loaded lazily and the server works
without any of them; it just knows less about your files."""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np

from .config import Settings

log = logging.getLogger("surflex.ml")

GENRES = ["Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama", "Family", "Fantasy",
          "History", "Horror", "Music", "Mystery", "Romance", "Sci-Fi", "Thriller", "War", "Western"]

GENRE_PROMPTS = {
    "Action": "an action movie scene with a fight, a chase or an explosion",
    "Adventure": "an adventure film scene in a wild landscape",
    "Animation": "a frame from an animated cartoon film",
    "Comedy": "a frame from a light-hearted comedy film",
    "Crime": "a crime film scene with police, detectives or gangsters",
    "Documentary": "a frame from a documentary with an interview",
    "Drama": "a frame from a serious drama film with people talking",
    "Family": "a family film scene with children",
    "Fantasy": "a fantasy film scene with magic or mythical creatures",
    "Horror": "a dark frame from a horror film",
    "Mystery": "a mystery film scene with a detective examining clues",
    "Romance": "a romantic film scene of a couple",
    "Sci-Fi": "a science fiction film scene with futuristic technology or space",
    "Thriller": "a tense frame from a thriller film",
    "War": "a war film scene with soldiers",
    "Western": "a western film scene with cowboys",
}

SCENES = [
    "beach", "ocean", "snow", "mountains", "forest", "desert", "city at night", "city street", "countryside",
    "river or lake", "rain", "sunset", "outer space", "underwater", "prison", "office", "classroom", "hospital",
    "kitchen", "restaurant", "bar or nightclub", "party", "wedding", "birthday cake", "concert stage", "sports game",
    "car", "airplane", "train", "boat", "fire", "explosion", "gun", "fight", "dancing", "crowd", "children", "baby",
    "dog", "cat", "animals", "food", "family dinner", "temple", "church", "castle", "living room", "garden",
    "highway", "computer screen", "monster", "robot", "courtroom", "school", "village", "fireworks", "selfie",
    "group photo", "document or screenshot", "museum", "zoo", "swimming pool", "festival lights", "cricket",
]
GOOD_FRAME = ["a beautiful, sharp, well lit cinematic film still", "a striking movie scene with people",
              "a beautiful landscape shot from a film"]
BAD_FRAME = ["a black screen", "a blurry dark frame", "white text on a black background", "movie end credits",
             "a studio logo", "a title card with large text"]


def pick_device(pref: str) -> str:
    if pref in ("cpu", "cuda"):
        return pref
    try:
        import torch  # type: ignore
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def normalize(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    n[n == 0] = 1
    return v / n


class Vision:
    """OpenCLIP ViT-B/32 (LAION-2B): 512-number embeddings for frames, photos and search text."""

    NAME, WEIGHTS = "ViT-B-32", "laion2b_s34b_b79k"

    def __init__(self, settings: Settings):
        self.s = settings
        self._lock = threading.Lock()
        self._model = None
        self._pre = None
        self._tok = None
        self._text_cache: dict[str, np.ndarray] = {}
        self.device = "cpu"
        self.error: str | None = None

    @property
    def enabled(self) -> bool:
        if not self.s.ml:
            return False
        try:
            import open_clip  # type: ignore  # noqa: F401
            import torch  # type: ignore  # noqa: F401
            return True
        except Exception:
            return False

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self) -> None:
        if self._model is not None:
            return
        import open_clip  # type: ignore
        import torch  # type: ignore
        torch.set_num_threads(max(2, min(8, (os.cpu_count() or 4) // 2)))
        self.device = pick_device(self.s.device)
        cache = self.s.data / "models" / "clip"
        cache.mkdir(parents=True, exist_ok=True)
        model, _, pre = open_clip.create_model_and_transforms(self.NAME, pretrained=self.WEIGHTS, cache_dir=str(cache))
        model.eval().to(self.device)
        self._model, self._pre, self._tok = model, pre, open_clip.get_tokenizer(self.NAME)
        log.info("CLIP loaded on %s", self.device)

    def images(self, paths: Iterable[Path], batch: int = 32) -> np.ndarray:
        import torch  # type: ignore
        from PIL import Image
        paths = list(paths)
        out: list[np.ndarray] = []
        with self._lock:
            self._load()
            for i in range(0, len(paths), batch):
                ims = []
                for p in paths[i:i + batch]:
                    with Image.open(p) as im:
                        ims.append(self._pre(im.convert("RGB")))
                x = torch.stack(ims).to(self.device)
                with torch.no_grad():
                    f = self._model.encode_image(x).float().cpu().numpy()
                out.append(normalize(f))
        return np.concatenate(out) if out else np.zeros((0, 512), np.float32)

    def texts(self, texts: list[str]) -> np.ndarray:
        import torch  # type: ignore
        missing = [t for t in texts if t not in self._text_cache]
        if missing:
            with self._lock:
                self._load()
                with torch.no_grad():
                    f = self._model.encode_text(self._tok(missing).to(self.device)).float().cpu().numpy()
            for t, v in zip(missing, normalize(f)):
                self._text_cache[t] = v
                if len(self._text_cache) > 2000:
                    self._text_cache.pop(next(iter(self._text_cache)))
        return np.stack([self._text_cache[t] for t in texts])

    # ------------------------------------------------------------------ zero-shot helpers

    def scene_tags(self, embs: np.ndarray, single: bool = False) -> list[str]:
        if not len(embs):
            return []
        t = self.texts([f"a photo of {s}" for s in SCENES])
        probs = _softmax(100 * embs @ t.T)
        if single:
            order = np.argsort(-probs[0])
            return [SCENES[i] for i in order[:4] if probs[0, i] > 0.12]
        top = probs.argmax(1)
        conf = probs.max(1)
        counts: dict[int, int] = {}
        for i, c in zip(top, conf):
            if c > 0.3:
                counts[int(i)] = counts.get(int(i), 0) + 1
        need = max(2, int(0.04 * len(embs)))
        ranked = sorted(((n, i) for i, n in counts.items() if n >= need), reverse=True)
        return [SCENES[i] for _, i in ranked[:8]]

    def genre_guess(self, embs: np.ndarray) -> list[str]:
        if not len(embs):
            return []
        names = list(GENRE_PROMPTS)
        t = self.texts([GENRE_PROMPTS[n] for n in names])
        mean = _softmax(100 * embs @ t.T).mean(0)
        order = np.argsort(-mean)
        return [names[i] for i in order[:3] if mean[i] > 0.1][:2] or [names[order[0]]]

    def frame_quality(self, embs: np.ndarray) -> np.ndarray:
        if not len(embs):
            return np.zeros(0)
        good = self.texts(GOOD_FRAME)
        bad = self.texts(BAD_FRAME)
        return (embs @ good.T).max(1) - (embs @ bad.T).max(1)


def _softmax(x: np.ndarray) -> np.ndarray:
    x = x - x.max(axis=-1, keepdims=True)
    e = np.exp(x)
    return e / e.sum(axis=-1, keepdims=True)


class Speech:
    """faster-whisper: subtitles for files that have none, and a transcript for dialogue search."""

    def __init__(self, settings: Settings):
        self.s = settings
        self._lock = threading.Lock()
        self._models: dict[str, Any] = {}
        self.device = "cpu"

    @property
    def enabled(self) -> bool:
        if not self.s.ml:
            return False
        try:
            import faster_whisper  # type: ignore  # noqa: F401
            return True
        except Exception:
            return False

    def _model(self, task: str):
        from faster_whisper import WhisperModel  # type: ignore
        cuda = False
        if self.s.device in ("auto", "cuda"):
            try:
                import ctranslate2  # type: ignore
                cuda = ctranslate2.get_cuda_device_count() > 0
            except Exception:
                cuda = False
        self.device = "cuda" if cuda else "cpu"
        if self.s.whisper_model:
            name = self.s.whisper_model
        elif cuda:
            name = "large-v3" if task == "translate" else "large-v3-turbo"
        else:
            name = "small"
        key = f"{name}:{self.device}"
        if key not in self._models:
            self._models.clear()  # one at a time keeps memory in check
            self._models[key] = WhisperModel(
                name, device=self.device, compute_type="int8_float16" if cuda else "int8",
                cpu_threads=max(4, min(12, (os.cpu_count() or 8) // 2)),
                download_root=str(self.s.data / "models" / "whisper"))
        return self._models[key]

    def transcribe(self, wav: Path, duration: float, english: bool,
                   report: Callable[[float], None] | None = None) -> tuple[str, list[list]]:
        """Returns (language, cues). With english=True, speech in another language is translated."""
        with self._lock:
            model = self._model("transcribe")
            audio = _load_wav(wav)
            segments, info = model.transcribe(audio, task="transcribe", vad_filter=True,
                                              beam_size=1 if self.device == "cpu" else 5,
                                              condition_on_previous_text=False)
            lang = info.language or "en"
            if english and lang != "en":
                model = self._model("translate")
                segments, info = model.transcribe(audio, task="translate", vad_filter=True,
                                                  beam_size=1 if self.device == "cpu" else 5,
                                                  condition_on_previous_text=False)
            cues: list[list] = []
            for seg in segments:
                text = (seg.text or "").strip()
                if text and not _is_hallucination(text):
                    cues.append([round(seg.start, 2), round(seg.end, 2), text])
                if report and duration:
                    report(min(0.999, seg.end / duration))
            return (lang if not english else "en"), cues


def _load_wav(path: Path):
    """16 kHz mono 16-bit WAV (from media.extract_audio) as float32 samples.
    Passing samples skips faster-whisper's own PyAV decoder, which breaks on newer PyAV."""
    import wave
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1 or w.getframerate() != 16000:
            raise ValueError(f"expected 16 kHz mono 16-bit audio, got {w.getframerate()} Hz x{w.getnchannels()}")
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _is_hallucination(text: str) -> bool:
    t = text.lower()
    return any(x in t for x in ("subtitles by", "thanks for watching", "amara.org", "subscribe to"))


class Writer:
    """Asks a local LLM (Ollama) to write the synopsis, genres and keywords."""

    def __init__(self, settings: Settings):
        self.s = settings

    @property
    def enabled(self) -> bool:
        return bool(self.s.llm and self.s.ollama)

    def ping(self) -> bool:
        if not self.enabled:
            return False
        try:
            with urllib.request.urlopen(self.s.ollama + "/api/tags", timeout=3) as r:
                names = [m.get("name") for m in json.load(r).get("models", [])]
            return any(n == self.s.llm or (n or "").split(":")[0] == self.s.llm for n in names)
        except Exception:
            return False

    def describe(self, *, title: str, year: int | None, kind: str, duration: float | None, tags: list[str],
                 lines: list[str], genres_hint: list[str]) -> dict[str, Any]:
        what = "movie" if kind == "movie" else "personal home video"
        dur = f"{int((duration or 0) // 3600)}h {int((duration or 0) % 3600 // 60)}m" if duration else "unknown"
        dialogue = "\n".join(lines)[:7000] or "(no dialogue available)"
        prompt = f"""You write catalogue entries for a private, self-hosted media library.

Item: a {what}
Title: {title}{f" ({year})" if year else ""}
Length: {dur}
What the frames show: {", ".join(tags) or "unknown"}
Genre hints from the frames: {", ".join(genres_hint) or "none"}
Dialogue sample, in order (may be machine-transcribed):
{dialogue}

Return only JSON with these keys:
"overview": two sentences, present tense, no spoilers past the first act. For a home video, describe what happens.
"genres": up to 3, chosen only from {json.dumps(GENRES)}.
"mood": one or two words (for example "tense", "warm", "funny").
"keywords": up to 6 short lowercase keywords.
"maturity": one of "all", "teen", "adult".
If you recognise the film, you may use what you know about it."""
        body = json.dumps({"model": self.s.llm, "prompt": prompt, "format": "json", "stream": False,
                           "options": {"temperature": 0.3, "num_ctx": 8192}}).encode()
        req = urllib.request.Request(self.s.ollama + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.load(r)
        out = json.loads(data.get("response") or "{}")
        genres = [g for g in (out.get("genres") or []) if g in GENRES][:3]
        return {
            "overview": str(out.get("overview") or "").strip()[:700],
            "genres": genres,
            "mood": str(out.get("mood") or "").strip().lower()[:30],
            "keywords": [str(k).strip().lower()[:30] for k in (out.get("keywords") or []) if str(k).strip()][:6],
            "maturity": out.get("maturity") if out.get("maturity") in ("all", "teen", "adult") else "",
        }


class TMDB:
    """Optional: poster, backdrop, plot, cast and genres from themoviedb.org (needs SURFLEX_TMDB_KEY)."""

    BASE = "https://api.themoviedb.org/3"
    IMG = "https://image.tmdb.org/t/p/"

    def __init__(self, settings: Settings):
        self.key = settings.tmdb_key.strip()

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if len(self.key) > 40:  # a v4 read access token
            headers["Authorization"] = f"Bearer {self.key}"
        else:
            params["api_key"] = self.key
        url = f"{self.BASE}{path}?{urllib.parse.urlencode(params)}"
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
            return json.load(r)

    def lookup(self, title: str, year: int | None) -> dict[str, Any] | None:
        res = self._get("/search/movie", query=title, **({"year": year} if year else {})).get("results") or []
        if not res and year:
            res = self._get("/search/movie", query=title).get("results") or []
        if not res:
            return None
        m = self._get(f"/movie/{res[0]['id']}", append_to_response="credits")
        cast = [c["name"] for c in (m.get("credits") or {}).get("cast", [])[:8]]
        crew = [c["name"] for c in (m.get("credits") or {}).get("crew", []) if c.get("job") == "Director"][:2]
        genres = []
        for g in m.get("genres") or []:
            n = {"Science Fiction": "Sci-Fi", "TV Movie": "Drama"}.get(g["name"], g["name"])
            if n in GENRES and n not in genres:
                genres.append(n)
        return {"id": m["id"], "title": m.get("title"), "year": int((m.get("release_date") or "0")[:4] or 0) or None,
                "overview": m.get("overview") or "", "genres": genres, "cast": cast, "directors": crew,
                "runtime": m.get("runtime"), "rating": m.get("vote_average"), "tagline": m.get("tagline") or "",
                "poster": m.get("poster_path"), "backdrop": m.get("backdrop_path")}

    def download(self, path: str, size: str, dest: Path) -> bool:
        if not path:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(self.IMG + size + path, timeout=30) as r:
            dest.write_bytes(r.read())
        return True
