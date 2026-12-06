"""Everything that runs ffmpeg/ffprobe: reading a file's streams, packaging it for streaming (HLS with
one video and every audio track as its own rendition), subtitles to WebVTT, preview frames and
scrub sprites, and photo thumbnails."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

FFMPEG = os.environ.get("SURFLEX_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("SURFLEX_FFPROBE", "ffprobe")
NICE = ["nice", "-n", "10"] if shutil.which("nice") else []

LANGS = {
    "eng": "English", "en": "English", "hin": "Hindi", "hi": "Hindi", "chi": "Chinese", "zho": "Chinese",
    "zh": "Chinese", "spa": "Spanish", "es": "Spanish", "jpn": "Japanese", "ja": "Japanese", "ger": "German",
    "deu": "German", "de": "German", "fre": "French", "fra": "French", "fr": "French", "ara": "Arabic",
    "ar": "Arabic", "tam": "Tamil", "ta": "Tamil", "tel": "Telugu", "te": "Telugu", "kor": "Korean", "ko": "Korean",
    "ita": "Italian", "it": "Italian", "por": "Portuguese", "pt": "Portuguese", "rus": "Russian", "ru": "Russian",
    "ben": "Bengali", "bn": "Bengali", "mar": "Marathi", "mr": "Marathi", "mal": "Malayalam", "ml": "Malayalam",
    "kan": "Kannada", "kn": "Kannada", "pan": "Punjabi", "pa": "Punjabi", "urd": "Urdu", "ur": "Urdu",
    "tha": "Thai", "th": "Thai", "ind": "Indonesian", "id": "Indonesian", "vie": "Vietnamese", "vi": "Vietnamese",
    "tur": "Turkish", "tr": "Turkish", "dut": "Dutch", "nld": "Dutch", "nl": "Dutch", "pol": "Polish",
    "swe": "Swedish", "dan": "Danish", "nor": "Norwegian", "fin": "Finnish", "gre": "Greek", "ell": "Greek",
    "heb": "Hebrew", "per": "Persian", "fas": "Persian", "may": "Malay", "msa": "Malay", "fil": "Filipino",
    "guj": "Gujarati", "ori": "Odia", "nep": "Nepali", "sin": "Sinhala",
}
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}
BROWSER_AUDIO = {"aac", "mp3"}


class MediaError(RuntimeError):
    pass


def lang_name(code: str | None, unknown: str = "Original") -> str:
    """Display name for an ISO 639 code. Audio with no language is the original track;
    subtitles pass unknown="Other"."""
    if not code or code in ("und", "unk", "mis", "zxx"):
        return unknown
    return LANGS.get(code.lower(), code.upper())


def run(cmd: list[str], timeout: float | None = None) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        lines = [x for x in (p.stderr or p.stdout or "").strip().splitlines() if x.strip()]
        raise MediaError(lines[-1] if lines else f"{cmd[0]} failed")
    return p.stdout


def run_progress(cmd: list[str], duration: float | None, report: Callable[[float], None] | None) -> None:
    """Run ffmpeg with -progress on stdout and report a 0..1 fraction."""
    full = NICE + cmd[:1] + ["-nostdin", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1"] + cmd[1:]
    proc = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert proc.stdout is not None
    for line in proc.stdout:
        if report and duration and line.startswith("out_time_us="):
            try:
                us = int(line.split("=", 1)[1])
                report(max(0.0, min(0.999, us / 1e6 / duration)))
            except ValueError:
                pass
    err = proc.stderr.read() if proc.stderr else ""
    if proc.wait() != 0:
        lines = [x for x in err.strip().splitlines() if x.strip()]
        raise MediaError(lines[-1] if lines else "ffmpeg failed")


# ---------------------------------------------------------------------- probe

def probe(path: Path | str) -> dict[str, Any]:
    out = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], timeout=120)
    data = json.loads(out or "{}")
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    duration = _float(fmt.get("duration")) or (_float(v.get("duration")) if v else None)
    audio, subs = [], []
    for s in streams:
        tags = {k.lower(): v_ for k, v_ in (s.get("tags") or {}).items()}
        disp = s.get("disposition") or {}
        lang = (tags.get("language") or "und").lower()
        title = tags.get("title") or ""
        if NOISE_TITLE.search(title):
            title = ""
        if s.get("codec_type") == "audio":
            audio.append({"index": s["index"], "n": len(audio), "codec": s.get("codec_name"), "lang": lang,
                          "label": lang_name(lang), "channels": s.get("channels") or 2, "title": title,
                          "default": bool(disp.get("default"))})
        elif s.get("codec_type") == "subtitle":
            codec = s.get("codec_name") or ""
            subs.append({"index": s["index"], "n": len(subs), "codec": codec, "lang": lang,
                         "label": lang_name(lang, "Other"), "title": title, "text": codec in TEXT_SUBS, "forced": bool(disp.get("forced")),
                         "sdh": bool(disp.get("hearing_impaired")) or "sdh" in title.lower()})
    info: dict[str, Any] = {"duration": duration, "audio": audio, "subs": subs, "size": _int(fmt.get("size")),
                            "format": fmt.get("format_name"), "bitrate": _int(fmt.get("bit_rate"))}
    tags = {k.lower(): v_ for k, v_ in (fmt.get("tags") or {}).items()}
    info["created"] = tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate")
    if v:
        transfer = v.get("color_transfer") or ""
        info.update(
            vcodec=v.get("codec_name"), profile=v.get("profile"), pix_fmt=v.get("pix_fmt"),
            width=v.get("width"), height=v.get("height"), level=v.get("level"),
            hdr=transfer in ("smpte2084", "arib-std-b67"), transfer=transfer,
            fps=_rate(v.get("avg_frame_rate") or v.get("r_frame_rate")),
            rotation=_rotation(v),
        )
    return info


NOISE_TITLE = re.compile(r"\.(org|com|net|in|meme|ai)\b|moviesmod|1xbet", re.I)


def _float(v: Any) -> float | None:
    try:
        f = float(v)
        return f if math.isfinite(f) and f > 0 else None
    except (TypeError, ValueError):
        return None


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _rate(r: str | None) -> float | None:
    try:
        a, b = (r or "0/1").split("/")
        return round(int(a) / int(b), 3) if int(b) else None
    except (ValueError, ZeroDivisionError):
        return None


def _rotation(v: dict) -> int:
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                return int(sd["rotation"])
            except (TypeError, ValueError):
                pass
    try:
        return int((v.get("tags") or {}).get("rotate", 0))
    except ValueError:
        return 0


# ---------------------------------------------------------------------- packaging for streaming

def video_plan(info: dict[str, Any], hevc_mode: str = "copy") -> str:
    """'copy', 'copy-hvc1' or 'h264' (re-encode)."""
    vc, pix = info.get("vcodec"), info.get("pix_fmt") or ""
    if vc == "h264" and pix in ("yuv420p", "yuvj420p", ""):
        return "copy"
    if vc == "hevc" and hevc_mode == "copy":
        return "copy-hvc1"
    return "h264"


def package(src: Path | str, out: Path, info: dict[str, Any], hevc_mode: str = "copy",
            report: Callable[[float], None] | None = None) -> dict[str, Any]:
    """Write ``out/master.m3u8`` with a video variant and one audio rendition per track. Text subtitles go
    to ``out/../subs/<n>.vtt``. Writes into a temp folder and swaps it in when done."""
    tmp = out.with_name(out.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    plan = video_plan(info, hevc_mode)
    cmd = [FFMPEG, "-y", "-i", str(src), "-map_metadata", "-1", "-map_chapters", "-1", "-map", "0:v:0"]
    if plan == "copy":
        cmd += ["-c:v", "copy"]
    elif plan == "copy-hvc1":
        cmd += ["-c:v", "copy", "-tag:v", "hvc1"]
    else:
        vf = "format=yuv420p"
        if info.get("hdr"):
            vf = TONEMAP + "," + vf
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-profile:v", "high",
                "-vf", vf, "-g", "96", "-keyint_min", "48", "-sc_threshold", "0"]
    audio = info.get("audio") or []
    vmap = "v:0,agroup:aud,name:v" if audio else "v:0,name:v"
    default_n = _default_audio(audio)
    maps = [vmap]
    for a in audio:
        n = a["n"]
        cmd += ["-map", f"0:a:{n}"]
        if a["codec"] in BROWSER_AUDIO:
            cmd += [f"-c:a:{n}", "copy"]
        else:
            ch = min(int(a.get("channels") or 2), 6)
            ch = 2 if ch not in (1, 2, 6) else ch
            cmd += [f"-c:a:{n}", "aac", f"-b:a:{n}", "384k" if ch == 6 else "192k", f"-ac:a:{n}", str(ch)]
        lang = re.sub(r"[^a-z]", "", a["lang"])[:3] or "und"
        maps.append(f"a:{n},agroup:aud,language:{lang},name:a{n}" + (",default:yes" if n == default_n else ""))
    cmd += ["-f", "hls", "-hls_time", "6", "-hls_playlist_type", "vod", "-hls_segment_type", "fmp4",
            "-hls_flags", "independent_segments", "-hls_segment_filename", str(tmp / "%v" / "s%05d.m4s"),
            "-hls_fmp4_init_filename", "init.mp4", "-master_pl_name", "master.m3u8",
            "-var_stream_map", " ".join(maps), str(tmp / "%v" / "index.m3u8")]
    run_progress(cmd, info.get("duration"), report)
    _fix_master(tmp / "master.m3u8", audio)
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    return {"video": plan}


def _default_audio(audio: list[dict[str, Any]]) -> int:
    for a in audio:
        if a.get("default"):
            return a["n"]
    return audio[0]["n"] if audio else 0


def _fix_master(path: Path, audio: list[dict[str, Any]]) -> None:
    """Give audio renditions readable names ("Hindi", "English 5.1") instead of audio_1."""
    text = path.read_text()
    used: dict[str, int] = {}
    for a in audio:
        label = a["label"]
        if a.get("title") and a["title"].lower() not in (label.lower(), "stereo"):
            label = f"{label} ({a['title'][:30]})"
        used[label] = used.get(label, 0) + 1
        if used[label] > 1:
            label = f"{label} {used[label]}"
        label = label.replace('"', "'")
        text = re.sub(rf'NAME="audio_{a["n"] + 1}"', f'NAME="{label}"', text, count=1)
    path.write_text(text)


def extract_subs(src: Path | str, subs_dir: Path, info: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert every text subtitle to WebVTT. Image subtitles (PGS, VobSub) are skipped."""
    text = [s for s in info.get("subs") or [] if s["text"]]
    if not text:
        return []
    subs_dir.mkdir(parents=True, exist_ok=True)
    cmd = [FFMPEG, "-y", "-i", str(src)]
    for s in text:
        cmd += ["-map", f"0:s:{s['n']}", "-c:s", "webvtt", str(subs_dir / f"s{s['n']}.vtt")]
    try:
        run_progress(cmd, None, None)
    except MediaError:
        # one bad track shouldn't lose the others: try them one by one
        for s in text:
            try:
                run_progress([FFMPEG, "-y", "-i", str(src), "-map", f"0:s:{s['n']}", "-c:s", "webvtt",
                              str(subs_dir / f"s{s['n']}.vtt")], None, None)
            except MediaError:
                pass
    out = []
    for s in text:
        f = subs_dir / f"s{s['n']}.vtt"
        if f.exists() and f.stat().st_size > 20:
            out.append({"file": f.name, "lang": s["lang"], "label": s["label"], "forced": s["forced"],
                        "sdh": s["sdh"], "source": "file"})
    return out


# ---------------------------------------------------------------------- frames

TONEMAP = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
           "zscale=t=bt709:m=bt709:r=tv")
SPRITE_COLS, SPRITE_ROWS, THUMB_W = 10, 10, 240


def frame_plan(duration: float) -> dict[str, float]:
    """Seconds between scrub thumbnails and between candidate frames."""
    trick = 10.0 if duration > 600 else max(1.0, round(duration / 60, 2))
    cand = max(2.0, min(20.0, duration / 300)) if duration > 60 else max(0.5, duration / 24)
    return {"trick": trick, "cand": round(cand, 2)}


def extract_frames(src: Path | str, out: Path, info: dict[str, Any],
                   report: Callable[[float], None] | None = None) -> dict[str, Any]:
    """Scrub sprites (``trick/sNNN.jpg``, 10x10 tiles of 240 px) and candidate stills (``cand/NNNNN.jpg``,
    640 px) in one pass that only decodes keyframes, which is many times faster than decoding every frame."""
    duration = info.get("duration") or 0
    if not duration:
        raise MediaError("Unknown duration")
    plan = frame_plan(duration)
    trick, cand = out / "trick", out / "cand"
    for d in (trick, cand):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    pre = (TONEMAP + ",") if info.get("hdr") else ""
    graph = (f"[0:v:0]{pre}format=yuv420p,split=2[a][b];"
             f"[a]fps=1/{plan['trick']},scale={THUMB_W}:-2,tile={SPRITE_COLS}x{SPRITE_ROWS}[t];"
             f"[b]fps=1/{plan['cand']},scale='min(640,iw)':-2[c]")
    long_enough = duration > 120
    cmd = [FFMPEG, "-y"] + (["-skip_frame", "nokey"] if long_enough else []) + ["-i", str(src),
           "-filter_complex", graph,
           "-map", "[t]", "-q:v", "5", "-fps_mode", "vfr", str(trick / "s%03d.jpg"),
           "-map", "[c]", "-q:v", "3", "-fps_mode", "vfr", str(cand / "%05d.jpg")]
    run_progress(cmd, duration, report)
    sprites = sorted(trick.glob("s*.jpg"))
    th = 135
    if sprites:
        try:
            from PIL import Image
            with Image.open(sprites[0]) as im:
                th = im.height // SPRITE_ROWS
        except Exception:
            pass
    count = math.ceil(duration / plan["trick"])
    cands = sorted(cand.glob("*.jpg"))
    frames = [{"t": round(i * plan["cand"], 2), "file": f.name} for i, f in enumerate(cands)]
    return {"trick": {"interval": plan["trick"], "cols": SPRITE_COLS, "rows": SPRITE_ROWS, "w": THUMB_W, "h": th,
                      "count": count, "sprites": [s.name for s in sprites]},
            "frames": frames}


def grab_frame(src: Path | str, t: float, dest: Path, info: dict[str, Any], width: int = 1920) -> None:
    pre = (TONEMAP + ",") if info.get("hdr") else ""
    dest.parent.mkdir(parents=True, exist_ok=True)
    run([FFMPEG, "-nostdin", "-v", "error", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", str(src), "-frames:v", "1",
         "-vf", f"{pre}format=yuv420p,scale='min({width},iw)':-2", "-q:v", "2", str(dest)], timeout=120)


def extract_audio(src: Path | str, n: int, dest: Path) -> None:
    """Mono 16 kHz WAV of audio track ``n``, for speech recognition."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    run(NICE + [FFMPEG, "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", f"0:a:{n}", "-ac", "1", "-ar",
                "16000", "-c:a", "pcm_s16le", str(dest)], timeout=3600)


# ---------------------------------------------------------------------- photos

def photo_variants(src: Path | str, out: Path) -> dict[str, Any]:
    """thumb.webp (480 px) and large.webp (2048 px), honouring EXIF rotation. Returns size, date, camera."""
    from PIL import Image, ImageOps
    try:
        import pillow_heif  # type: ignore
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    out.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        exif = im.getexif()
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        w, h = im.size
        for name, size, q in (("large.webp", 2048, 85), ("thumb.webp", 480, 78)):
            c = im.copy()
            c.thumbnail((size, size))
            c.save(out / name, "WEBP", quality=q, method=4)
    taken = None
    camera = ""
    try:
        sub = exif.get_ifd(0x8769)
        raw = sub.get(36867) or exif.get(306)
        if raw:
            from datetime import datetime
            taken = datetime.strptime(str(raw)[:19], "%Y:%m:%d %H:%M:%S").timestamp()
        camera = " ".join(str(x).strip() for x in (exif.get(271), exif.get(272)) if x).strip()
    except Exception:
        pass
    return {"width": w, "height": h, "taken": taken, "camera": camera}
