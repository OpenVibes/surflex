"""Work out what a file is from its name and folder: a movie, a home video or a photo, plus title,
year and release details. guessit does the heavy lifting; the rules around it decide the kind."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm", ".ts", ".m2ts", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".tif", ".tiff", ".avif", ".bmp"}

# Release names carry site names and other noise that should never become part of a title.
NOISE = re.compile(
    r"\b(?:www\.)?[a-z0-9-]+\.(?:org|com|net|in|meme|ai|io|co|cc|me|to|tv|xyz|pw|lol|club)\b"
    r"|\b(?:moviesmod|1xbet|yts|yify|rarbg|psa|pahe|vegamovies|hdhub4u|katmoviehd|bolly4u)\b",
    re.I,
)
RELEASE_MARKERS = re.compile(
    r"\b(?:2160p|1080p|720p|576p|480p|4k|uhd|web-?dl|web-?rip|webrip|blu-?ray|bdrip|brrip|dvdrip|hdrip|hdtv|"
    r"x264|x265|h\.?264|h\.?265|hevc|avc|10bit|hdr10?|dts|ddp?5\.1|aac|esubs?|msubs|dual[ .-]audio|camrip|hdcam|"
    r"hdts|telesync|remux|proper|repack)\b",
    re.I,
)
PHONE_DATE = re.compile(r"(?:^|[^0-9])(?:VID|IMG|PXL|MVIMG)?[_-]?(20\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})")
WHATSAPP = re.compile(r"(?:VID|IMG)-(20\d{2})(\d{2})(\d{2})-WA\d+", re.I)
VERSION = 4  # bump when parsing changes, so existing items get re-titled
SOURCE_RANK = {"blu-ray": 6, "ultra hd blu-ray": 7, "web": 5, "hd-dvd": 5, "dvd": 3, "hdtv": 3, "tv": 2,
               "video on demand": 4, "satellite": 2, "telecine": 1, "telesync": 0, "camera": 0, "hd camera": 0,
               "workprint": 0, "screener": 1}
RES_RANK = {"2160p": 40, "1440p": 30, "1080p": 25, "1080i": 22, "720p": 15, "576p": 8, "480p": 6}


def strip_noise(name: str) -> str:
    return NOISE.sub(" ", name)


def title_key(title: str, year: int | None) -> str:
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    t = re.sub(r"^(the|a|an) ", "", t)
    return f"{t}|{year or ''}"


def sort_title(title: str) -> str:
    return re.sub(r"^(the|a|an)\s+", "", title.strip(), flags=re.I).lower()


def pretty(s: str) -> str:
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -")
    if s.islower() or s.isupper():
        s = s.title()
    return s


def _guessit(name: str) -> dict[str, Any]:
    try:
        from guessit import guessit  # type: ignore
    except Exception:  # pragma: no cover - guessit is a hard dependency, this is only a safety net
        return {}
    try:
        return dict(guessit(name, {"type": "movie"}))
    except Exception:
        return {}


def _fallback(stem: str) -> dict[str, Any]:
    m = re.search(r"(?:^|[ ._(\[-])((?:19|20)\d{2})(?:[ ._)\]-]|$)", stem)
    if not m:
        return {"title": pretty(stem)}
    return {"title": pretty(stem[: m.start(1)]) or pretty(stem), "year": int(m.group(1))}


def parse(path: Path | str, library_kind: str = "auto") -> dict[str, Any]:
    """Return kind, title, year, edition, quality and title_key for a file."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in PHOTO_EXT:
        return {"kind": "photo", "title": pretty(p.stem), "year": None, "edition": "", "quality": 0,
                "title_key": "", "taken": None}
    stem = p.stem
    clean = strip_noise(stem)
    out: dict[str, Any] = {"kind": "video", "edition": "", "quality": 0, "taken": None, "year": None,
                           "series": "", "series_key": "", "season": None, "episode": None}

    phone = PHONE_DATE.search(stem)
    if phone and library_kind != "movies":
        y, mo, d, hh, mi, ss = map(int, phone.groups())
        try:
            dt = datetime(y, mo, d, hh, mi, ss)
            out.update(title=dt.strftime("%-d %b %Y, %H:%M"), year=y, taken=dt.timestamp(), title_key="")
            return out
        except ValueError:
            pass

    wa = WHATSAPP.search(stem)
    if wa and library_kind != "movies":
        y, mo, d = map(int, wa.groups())
        try:
            dt = datetime(y, mo, d, 12, 0, 0)
            out.update(title=dt.strftime("%-d %b %Y") + " · WhatsApp", year=y, taken=dt.timestamp(), title_key="")
            return out
        except ValueError:
            pass

    g = _guessit(clean + ext) or _fallback(clean)
    title = g.get("title") or pretty(clean)
    if isinstance(title, list):
        title = " ".join(map(str, title))
    title = re.sub(r"-(?=(?:The|A|An) )", ": ", pretty(str(title)))  # "Mirzapur-The Movie"
    episode = None
    if g.get("episode") is not None:  # a TV episode, even when guessit was told to expect a movie
        se, ep = g.get("season"), g.get("episode")
        se, ep = (se[0] if isinstance(se, list) else se), (ep[0] if isinstance(ep, list) else ep)
        name = g.get("episode_title") or g.get("alternative_title")
        name = name[0] if isinstance(name, list) else name
        episode = {"series": title, "season": int(se) if se is not None else 1, "episode": int(ep),
                   "name": pretty(str(name)) if name else ""}
    year = g.get("year")
    if isinstance(year, list):
        year = year[0]
    year = int(year) if isinstance(year, int) and 1900 <= year <= 2100 else None

    markers = bool(RELEASE_MARKERS.search(stem))
    in_movie_folder = any(part.lower() in ("movies", "movie", "films", "film", "cinema") for part in p.parts[:-1])
    if episode and library_kind != "videos":
        kind = "episode"
    elif library_kind == "movies":
        kind = "movie"
    elif library_kind == "videos":
        kind = "video"
    else:
        kind = "movie" if (year and markers) or (in_movie_folder and (year or markers)) else "video"

    res = str(g.get("screen_size") or "")
    src = g.get("source") or ""
    if isinstance(src, list):
        src = src[0]
    src = str(src)
    other = g.get("other") or []
    if not isinstance(other, list):
        other = [other]
    q = RES_RANK.get(res, 10) + SOURCE_RANK.get(src.lower(), 3) * 3
    if any(str(o).lower() in ("camera", "hd camera") for o in other):
        q -= 15
    label = {"web": "WEB", "camera": "CAM", "hd camera": "CAM", "telesync": "TS"}.get(src.lower(), src)
    edition = " ".join(x for x in (res, label) if x)
    if kind == "video":
        edition, title = "", pretty(clean)
    out.update(kind=kind, title=title or pretty(stem), year=year, edition=edition, quality=q,
               title_key=title_key(title, year) if kind == "movie" else "")
    if kind == "episode" and episode:
        key = title_key(episode["series"], None).rstrip("|")
        out.update(title=episode["name"] or f"Episode {episode['episode']}", series=episode["series"],
                   series_key=key, season=episode["season"], episode=episode["episode"],
                   title_key=f"{key}|s{episode['season']}e{episode['episode']}")
    return out


def fields(info: dict[str, Any]) -> dict[str, Any]:
    """The item columns that come from the file name."""
    return {"kind": info["kind"], "title": info["title"], "sort_title": sort_title(info["title"]),
            "year": info["year"], "title_key": info["title_key"], "edition": info["edition"],
            "quality": info["quality"], "series": info.get("series", ""), "series_key": info.get("series_key", ""),
            "season": info.get("season"), "episode": info.get("episode")}


def kind_for_ext(path: Path | str) -> str | None:
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in PHOTO_EXT:
        return "photo"
    return None
