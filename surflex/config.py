"""Settings, all from environment variables (see server/.env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path


def _ladder(v: str | None) -> tuple[int, ...]:
    """SURFLEX_LADDER: the heights of the low-speed versions, "1080,720,480,360,240" by default, "off" for none."""
    if v is None or v.strip() == "":
        return (1080, 720, 480, 360, 240)
    if v.strip().lower() in ("off", "no", "none", "0", "false"):
        return ()
    hs = sorted({int(x) for x in v.replace(" ", "").split(",") if x.isdigit() and 144 <= int(x) <= 2160}, reverse=True)
    return tuple(hs)


def _bool(v: str | None, default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    data: Path = Path("/data")            # database, secret key, downloaded models
    cache: Path = Path("/cache")          # streams, frames, artwork (can be rebuilt from the media)
    media_root: Path = Path("/media")     # libraries must live under here
    uploads: Path = Path("/uploads")      # where uploads from the web app go
    registration: str = "closed"          # "open" lets anyone with the address make an account
    ml: bool = True                       # CLIP + Whisper; off = metadata and streaming only
    device: str = "auto"                  # auto | cpu | cuda
    whisper_model: str = ""               # "" = small on CPU, large-v3-turbo on CUDA
    ollama: str = "http://127.0.0.1:11434"
    llm: str = "qwen2.5:7b"               # "" turns the written synopses off
    tmdb_key: str = ""                    # optional: posters and plot from themoviedb.org
    hevc: str = "copy"                    # copy | h264 (re-encode HEVC so every browser can play it)
    ladder: tuple = (1080, 720, 480, 360, 240)  # low-speed versions to make (heights), () = none
    encoder: str = "auto"                 # auto | nvenc | cpu: what encodes the low-speed versions
    gpu_only: bool = False                # heavy work only on the NVIDIA GPU; waits while it is unavailable
    scan_interval: int = 3600             # seconds between automatic library scans, 0 = off
    workers: bool = True                  # run the processing queue in this process
    session_days: int = 30
    trash_days: int = 30                  # deleted titles stay in the trash this long, then go for good
    public_url: str = ""                  # the address people open, for links agents hand out; "" = as they connected
    tz: str = "UTC"                       # time zone for `today`, `yesterday` and `changes`
    notify_url: str = ""                  # Pingdesk URL; off unless both URL and key are set
    notify_key: str = ""
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls, **over) -> "Settings":
        e = os.environ.get
        s = cls(
            data=Path(e("SURFLEX_DATA", "/data")),
            cache=Path(e("SURFLEX_CACHE", "/cache")),
            media_root=Path(e("SURFLEX_MEDIA_ROOT", "/media")),
            uploads=Path(e("SURFLEX_UPLOADS", "/uploads")),
            registration=(e("SURFLEX_REGISTRATION") or "closed").lower(),
            ml=_bool(e("SURFLEX_ML"), True),
            device=(e("SURFLEX_DEVICE") or "auto").lower(),
            whisper_model=e("SURFLEX_WHISPER_MODEL", ""),
            ollama=e("SURFLEX_OLLAMA", "http://127.0.0.1:11434").rstrip("/"),
            llm=e("SURFLEX_LLM", "qwen2.5:7b"),
            tmdb_key=e("SURFLEX_TMDB_KEY", ""),
            hevc=(e("SURFLEX_HEVC") or "copy").lower(),
            ladder=_ladder(e("SURFLEX_LADDER")),
            encoder=(e("SURFLEX_ENCODER") or "auto").lower(),
            gpu_only=_bool(e("SURFLEX_GPU_ONLY"), False),
            scan_interval=int(e("SURFLEX_SCAN_INTERVAL", "3600") or 0),
            workers=_bool(e("SURFLEX_WORKERS"), True),
            session_days=int(e("SURFLEX_SESSION_DAYS", "30") or 30),
            trash_days=max(1, int(e("SURFLEX_TRASH_DAYS", "30") or 30)),
            public_url=(e("SURFLEX_PUBLIC_URL") or "").strip().rstrip("/"),
            tz=(e("SURFLEX_TZ") or "UTC").strip() or "UTC",
            notify_url=(e("NOTIFY_URL") or "").strip(),
            notify_key=(e("NOTIFY_KEY") or "").strip(),
        )
        return replace(s, **over) if over else s

    def ensure_dirs(self) -> None:
        for p in (self.data, self.cache, self.uploads):
            p.mkdir(parents=True, exist_ok=True)
        (self.data / "models").mkdir(exist_ok=True)
        (self.cache / "items").mkdir(exist_ok=True)
        (self.cache / "tmp").mkdir(exist_ok=True)
