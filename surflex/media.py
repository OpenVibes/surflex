"""Everything that runs ffmpeg/ffprobe: reading a file's streams, packaging it for streaming (HLS with
one video and every audio track as its own rendition), subtitles to WebVTT, preview frames and
scrub sprites, and photo thumbnails."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

from .gpu import NeedGPU, out_of_memory as gpu_out_of_memory

log = logging.getLogger("surflex.media")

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


def fix_codecs(text: str) -> str:
    """ffmpeg writes HEVC codec strings like hvc1.2.4.L93.B01. Each constraint byte should be two hex digits
    (hvc1.2.4.L93.B0), and Chrome refuses the long form, so hls.js would skip the original version there."""
    def one(m: re.Match) -> str:
        bytes_ = [b[:2] for b in m.group(2).split(".") if b][:6]
        return m.group(1) + "".join("." + b for b in bytes_)
    return re.sub(r"((?:hvc1|hev1)\.[0-9A-Za-z]+\.[0-9A-Fa-f]+\.[LH]\d+)((?:\.[0-9A-Fa-f]+)*)", one, text)


def master_for(text: str, only: str | None = None) -> str:
    """The master playlist as served: codec strings fixed, and with ``only`` ("orig" or a low-speed folder
    such as "q480") just that one version, for players that can't switch versions themselves (Safari's own
    HLS, used for HEVC there)."""
    text = fix_codecs(text)
    if not only:
        return text
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lines):
            folder = lines[i + 1].split("/")[0]
            if (only == "orig" and not re.match(r"q\d+$", folder)) or folder == only:
                out += [line, lines[i + 1]]
            i += 2
            continue
        if line.strip():
            out.append(line)
        i += 1
    return "\n".join(out) + "\n"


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
    path.write_text(fix_codecs(text))


# ---------------------------------------------------------------------- low-speed versions (adaptive bitrate)

# Bitrate cap (kbit/s) for each height. Players pick the best one the network keeps up with, like the big
# streaming services; every version is made from the original file, so quality loss never stacks up.
LADDER_KBPS = {2160: 12000, 1440: 8000, 1080: 4500, 720: 2500, 480: 1000, 360: 600, 240: 300}


def display_size(info: dict[str, Any]) -> tuple[int, int]:
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    if abs(int(info.get("rotation") or 0)) % 180 == 90:
        w, h = h, w
    return w, h


def ladder_plan(info: dict[str, Any], heights: tuple[int, ...] | list[int]) -> list[int]:
    """Which versions are worth making: smaller than the original and lighter than its bitrate."""
    w, h = display_size(info)
    short = min(w, h)
    src_kbps = (info.get("bitrate") or 0) / 1000
    out = []
    for r in sorted(set(heights), reverse=True):
        if r > short * 0.9:
            continue
        cap = LADDER_KBPS.get(r) or max(200, int(r * r * 0.0047))
        if src_kbps and cap > src_kbps * 0.8:
            continue
        out.append(r)
    return out


_NVENC: bool | None = None


def nvenc_ok(fresh: bool = False) -> bool:
    """True if ffmpeg can encode H.264 on an NVIDIA GPU here (a tiny test encode; a "yes" is remembered)."""
    global _NVENC
    if _NVENC is None or fresh or not _NVENC:
        try:
            r = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x144:d=0.2",
                                "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True, timeout=60)
            _NVENC = r.returncode == 0
        except Exception:
            _NVENC = False
    return _NVENC


def ladder_encoder(pref: str = "auto") -> str:
    """"nvenc" or "x264" for the low-speed versions."""
    if pref in ("cpu", "x264", "libx264"):
        return "x264"
    return "nvenc" if nvenc_ok() else "x264"


def _ladder_cmd(src: Path | str, tmp: Path, info: dict[str, Any], rungs: list[int], enc: str) -> list[str]:
    w, h = display_size(info)
    portrait = h > w
    n = len(rungs)

    def size(r: int, cuda: bool) -> str:
        if cuda:
            return f"scale_cuda=w={r}:h=-2:format=yuv420p" if portrait else f"scale_cuda=w=-2:h={r}:format=yuv420p"
        return f"scale={r}:-2" if portrait else f"scale=-2:{r}"

    def fps(r: int) -> str:
        return ",fps=30" if (info.get("fps") or 0) > 31 and r <= 720 else ""

    if enc == "nvenc":
        # Everything on the GPU: NVDEC decodes, scale_cuda resizes, NVENC encodes; frames never leave the GPU.
        # HDR: the GPU shrinks the picture to the largest version, then OpenCL (on the same GPU) tone-maps it
        # to SDR; the frames only make a round trip through memory to switch APIs.
        cmd = [FFMPEG, "-y"]
        if info.get("hdr"):
            cmd += ["-init_hw_device", "opencl=ocl", "-filter_hw_device", "ocl"]
            top = size(rungs[0], True).replace("format=yuv420p", "format=p010le")
            head = (f"[0:v:0]{top},hwdownload,format=p010le,hwupload,"
                    f"tonemap_opencl=tonemap=hable:desat=0:t=bt709:m=bt709:p=bt709:r=tv:format=nv12,"
                    f"hwdownload,format=nv12,hwupload_cuda,")
        else:
            head = "[0:v:0]"
        cmd += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-i", str(src)]
        graph = f"{head}split={n}" + "".join(f"[s{i}]" for i in range(n))
        for i, r in enumerate(rungs):
            graph += f";[s{i}]{size(r, True)}{fps(r)}[v{i}]"
    else:
        pre = ([TONEMAP] if info.get("hdr") else []) + ["format=yuv420p"]
        graph = f"[0:v:0]{','.join(pre)},split={n}" + "".join(f"[s{i}]" for i in range(n))
        for i, r in enumerate(rungs):
            graph += f";[s{i}]{size(r, False)}{fps(r)}[v{i}]"
        cmd = [FFMPEG, "-y", "-i", str(src)]
    cmd += ["-filter_complex", graph]
    maps = []
    for i, r in enumerate(rungs):
        cap = LADDER_KBPS.get(r) or max(200, int(r * r * 0.0047))
        cmd += ["-map", f"[v{i}]", f"-maxrate:v:{i}", f"{cap}k", f"-bufsize:v:{i}", f"{cap * 2}k",
                f"-profile:v:{i}", "high" if r >= 720 else "main"]
        maps.append(f"v:{i},name:q{r}")
    if enc == "nvenc":
        cmd += ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "25", "-b:v", "0",
                "-spatial-aq", "1", "-bf", "3", "-g", "48", "-forced-idr", "1", "-no-scenecut", "1"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "48", "-sc_threshold", "0"]
    cmd += ["-force_key_frames", "expr:gte(t,n_forced*2)",
            "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
            "-f", "hls", "-hls_time", "6", "-hls_playlist_type", "vod", "-hls_segment_type", "fmp4",
            "-hls_flags", "independent_segments", "-hls_segment_filename", str(tmp / "%v" / "s%05d.m4s"),
            "-hls_fmp4_init_filename", "init.mp4", "-master_pl_name", "ladder.m3u8",
            "-var_stream_map", " ".join(maps), str(tmp / "%v" / "index.m3u8")]
    return cmd


def ladder(src: Path | str, hls: Path, info: dict[str, Any], heights: tuple[int, ...] | list[int],
           report: Callable[[float], None] | None = None, encoder: str = "auto",
           gpu_only: bool = False) -> dict[str, Any]:
    """Encode the smaller H.264 versions in one pass (the original is decoded once) into ``hls/q<height>/``
    and add them to ``hls/master.m3u8`` next to the original, sharing its audio tracks.
    Uses the NVIDIA GPU when there is one, and the CPU (x264) if that fails, unless gpu_only:
    then it raises NeedGPU while the GPU is unavailable, and never uses the CPU encoder."""
    rungs = ladder_plan(info, heights)
    if not rungs:
        _ladder_master(hls / "master.m3u8", [], info)
        return {"rungs": []}
    if gpu_only:
        if not nvenc_ok(fresh=True):
            raise NeedGPU("the GPU encoder isn't available")
        enc = "nvenc"
    else:
        enc = ladder_encoder(encoder)
    tmp = hls / "ladder.tmp"
    try:
        while True:
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            try:
                run_progress(_ladder_cmd(src, tmp, info, rungs, enc), info.get("duration"), report)
                break
            except MediaError as e:
                if gpu_only and (gpu_out_of_memory(e) or not nvenc_ok(fresh=True)):
                    raise NeedGPU(f"the GPU is busy or gone ({e})") from e
                if enc != "nvenc" or encoder == "nvenc" or gpu_only:
                    raise
                log.warning("GPU encode failed (%s), using the CPU", e)
                enc = "x264"
        made = _read_variants(tmp / "ladder.m3u8")
        out = []
        for r in rungs:
            name = f"q{r}"
            if name not in made:
                continue
            dest = hls / name
            shutil.rmtree(dest, ignore_errors=True)
            (tmp / name).rename(dest)
            out.append({"name": f"{r}p", "height": r, "dir": name, "bytes": tree_size(dest), **made[name]})
        _ladder_master(hls / "master.m3u8", out, info)
        return {"rungs": out, "encoder": enc}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _read_variants(path: Path) -> dict[str, dict[str, Any]]:
    """Variant attributes from an ffmpeg master playlist, by folder name."""
    out: dict[str, dict[str, Any]] = {}
    lines = path.read_text().splitlines() if path.exists() else []
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lines):
            attrs = dict(re.findall(r'([A-Z-]+)=("[^"]*"|[^,]*)', line.split(":", 1)[1]))
            attrs = {k: v.strip('"') for k, v in attrs.items()}
            out[lines[i + 1].split("/")[0]] = {
                "bandwidth": int(attrs.get("BANDWIDTH", 0) or 0),
                "average": int(attrs.get("AVERAGE-BANDWIDTH", 0) or 0),
                "resolution": attrs.get("RESOLUTION", ""), "codecs": attrs.get("CODECS", "")}
    return out


def _ladder_master(path: Path, rungs: list[dict[str, Any]], info: dict[str, Any]) -> None:
    """Rewrite the master playlist: the original variant first, then the low-speed versions."""
    lines = path.read_text().splitlines()
    keep: list[str] = []
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if line.startswith("#EXT-X-STREAM-INF:") and re.match(r"q\d+/index\.m3u8$", nxt):
            continue
        if re.match(r"q\d+/index\.m3u8$", line):
            continue
        keep.append(line)
    orig = next((x for x in keep if x.startswith("#EXT-X-STREAM-INF:")), "")
    group = re.search(r'AUDIO="([^"]+)"', orig)
    codecs = re.search(r'CODECS="([^"]+)"', orig)
    audio_codecs = [c for c in (codecs.group(1).split(",") if codecs else []) if c.startswith("mp4a") or c.startswith("ac-")]
    audio_bw = max([384000 if int(a.get("channels") or 2) >= 6 else 192000 for a in info.get("audio") or []] or [0])
    for r in rungs:
        vcodec = (r.get("codecs") or "avc1.64001f").split(",")[0]
        c = ",".join([vcodec] + audio_codecs)
        attrs = [f"BANDWIDTH={r['bandwidth'] + audio_bw}"]
        if r.get("average"):
            attrs.append(f"AVERAGE-BANDWIDTH={r['average'] + audio_bw}")
        if r.get("resolution"):
            attrs.append(f"RESOLUTION={r['resolution']}")
        attrs.append(f'CODECS="{c}"')
        if group:
            attrs.append(f'AUDIO="{group.group(1)}"')
        keep += ["#EXT-X-STREAM-INF:" + ",".join(attrs), f"{r['dir']}/index.m3u8"]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(keep) + "\n")
    tmp.replace(path)


def tree_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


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
