<p align="center"><img src="brand/surflex-icon.png" width="96" alt=""></p>

<h1 align="center">Surflex</h1>

<p align="center"><b>Your own streaming service.</b> Movies, shows, home videos and photos, streamed from a computer you own,<br>
with local AI that works out what's in every file.</p>

<p align="center"><a href="https://surflex.servewell.site/"><b>Website</b></a> · <a href="#run-it">Run it</a> · <a href="#what-it-does">Features</a> · <a href="#gpu">GPU</a> · <a href="#settings">Settings</a> · <a href="#mac-app">Mac app</a> · <a href="#phone-apps">Phone apps</a></p>

<p align="center"><a href="https://github.com/OpenVibes/surflex/releases/latest/download/Surflex_demo.mp4">Watch the 62-second launch film (MP4)</a></p>

![The Surflex home screen](site/assets/shots/home.webp)

Surflex runs on your server, finds the films and videos on its drives, gets them ready to stream, and
learns what's in them: what's said, what's on screen, and what each one is about. You watch in a browser
or the Mac app, with accounts for everyone in your house. Nothing is uploaded anywhere; the models run on
your own machine.

## What it does

**Watching**
- **Plays anything.** MKV, MP4, AVI and more are repackaged once into HLS. The video is copied when
  browsers can play it, every audio track becomes switchable (Hindi, English…), and text subtitles become
  WebVTT. Resume, scrub thumbnails, picture-in-picture, keyboard shortcuts.
- **Works on slow connections.** Each film also gets smaller H.264 versions (1080p down to 240p, capped
  at 4.5 to 0.3 Mbit/s). The player picks the one your connection can carry and switches as it changes;
  the Quality menu lets you pick one yourself.
- **Shows group themselves.** `Show.S01E04.Title.mkv` joins its show in the right season, with "up next"
  and auto-play of the next episode.
- **Versions.** Two copies of the same film show as one title, with the best one played first.

**Local AI**
- **CLIP** looks at stills from every video and at every photo: scene tags, the best still for the
  artwork, "more like this", and search by what's on screen ("a car at night", "birthday cake").
- **Whisper** writes subtitles for files that have none (translating foreign dialogue to English), so any
  line is searchable and one click from playing.
- **A local LLM** on Ollama writes a synopsis, genres, mood and keywords from the dialogue and pictures.
- **TMDB** (optional) adds official posters, plots and cast. Paste your key on the Server page.
- Each model has an on/off switch on the Server page. Turn one on later and "Run on N existing" catches up
  the titles that missed it.

**Accounts**
- Owner, admins and members; invite links; reset links; two-step sign-in with recovery codes; signed-in
  devices; an activity log.
- Per-library access: open to everyone, to admins, or to people you choose.
- `sfk_` API keys, full or read-only, with OpenAPI docs at `/api/docs`.

**Agents**
- An MCP server at `/mcp`: ask your assistant for "a short film I haven't seen" or "where do they talk about
  the river?" and get a link that opens at that moment. See [Agents](#agents).

**Server**
- **Upload from any device.** Server → Upload sends files in resumable pieces into any library folder.
- **Trash.** Deleting a title moves its file and everything Surflex made from it to the trash. Restore it
  within 30 days, or the server deletes it for good.
- **Storage you can read.** Originals, streaming copies, low-speed versions, previews and models,
  for the whole server and per title.
- **A queue in three lanes** (media work, models, encodes), so a long encode never holds up a new file
  becoming playable.

| | |
|---|---|
| ![A title page](site/assets/shots/title.webp) | ![A show page](site/assets/shots/show.webp) |
| ![Search by what's on screen](site/assets/shots/search.webp) | ![The player with auto-written subtitles](site/assets/shots/player.webp) |

<sub>Screenshots show a demo library of generated films.</sub>

## Run it

You need Docker with Compose v2.

```bash
git clone https://github.com/OpenVibes/surflex
cd surflex/server
cp .env.example .env        # set SURFLEX_MEDIA to your media folder
docker compose up -d --build
```

Open `http://<server>:8830` and make the owner account. Surflex starts scanning straight away. A file can
be played once it has been prepared for streaming (about a minute); the models fill in the rest in the
background.

More folders: mount them in a `server/docker-compose.override.yml`, then add them as libraries on the
Server page.

```yaml
services:
  api:
    volumes:
      - /mnt/photos:/media/photos:ro
```

### GPU

Without a GPU everything runs on the CPU. With an NVIDIA GPU and the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/), add this
to `server/.env` and run `docker compose up -d --build` again:

```bash
COMPOSE_FILE=docker-compose.yml:docker-compose.gpu.yml
```

CLIP and Whisper then run on CUDA, and the low-speed versions are made with NVDEC, `scale_cuda` and NVENC
(HDR is tone-mapped on the GPU with OpenCL), so the frames never touch the CPU.

**GPU-only mode.** Add `SURFLEX_GPU_ONLY=on` and the models and encodes run on the GPU or not at all. If
the GPU is missing or its memory is full, the job waits and is retried every two minutes; the title still
plays meanwhile. Reading, packaging and preview frames stay on the CPU, because they're light.

Measured on a laptop GPU:

| Job | CPU | GPU |
|---|---|---|
| Low-speed versions of 70 s of a 1080p film | ~63 CPU core-seconds (x264) | 5.5 core-seconds |
| 20 s of 4K HDR at 60 fps | 138 core-seconds (CPU tone mapping) | 7.3 core-seconds |
| All low-speed versions of a 2 h 12 min film | | 227 s |
| Whisper on 2 min of dialogue | | 6 s, model load included |

### Settings

Settings are environment variables in `server/.env`; `.env.example` explains each one. The model
switches and the TMDB key can also be changed on the Server page, which overrides the file.

| Variable | Default | |
|---|---|---|
| `SURFLEX_MEDIA` | `./media` | Host folder mounted at `/media/library` |
| `SURFLEX_MEDIA_MODE` | `rw` | `ro` mounts it read-only: no deleting or uploading there |
| `SURFLEX_LIBRARIES` | | Libraries made on first start: `Name=/media/library:auto;…` |
| `SURFLEX_TRASH_DAYS` | `30` | Days a deleted title can be restored before it's gone for good |
| `SURFLEX_PUBLIC_URL` | | The address you open Surflex at, for the links agents give you. Empty: the one the agent connected to |
| `SURFLEX_REGISTRATION` | `closed` | `open` lets anyone who can reach the server sign up |
| `SURFLEX_ML` | `on` | `off` skips CLIP and Whisper entirely |
| `SURFLEX_WHISPER_MODEL` | | Whisper model; by default `small` on the CPU, `large-v3-turbo` on a GPU |
| `SURFLEX_LLM` | `qwen2.5:7b` | Ollama model for synopses; empty turns it off |
| `SURFLEX_OLLAMA` | `http://127.0.0.1:11434` | Where Ollama runs |
| `SURFLEX_TMDB_KEY` | | Optional TMDB API key or read access token |
| `SURFLEX_LADDER` | `1080,720,480,360,240` | Heights of the low-speed versions, or `off` |
| `SURFLEX_ENCODER` | `auto` | `auto` uses NVENC when the container sees a GPU; `cpu` forces x264 |
| `SURFLEX_GPU_ONLY` | `off` | `on`: models and encodes run on the GPU or wait for it |
| `SURFLEX_HEVC` | `copy` | `h264` re-encodes HEVC so Firefox can play it (slow) |
| `SURFLEX_SCAN_INTERVAL` | `3600` | Seconds between library scans; `0` turns them off |
| `SURFLEX_TZ` | `UTC` | Time zone for `today`, `yesterday` and `changes` (e.g. `Asia/Kolkata`) |
| `NOTIFY_URL`, `NOTIFY_KEY` | | Optional Pingdesk URL and `post` key for change alerts (off when empty) |

### Forgot the owner password?

```bash
docker exec -it surflex-api-1 surflex reset-link --email you@example.com
```

## Agents

Surflex speaks MCP at `/mcp`. Make a key under **Account → API keys** (read-only is enough for searching), then for Claude Code:

```bash
claude mcp add --transport http surflex http://my-server:8830/mcp --header "Authorization: Bearer sfk_…"
```

| Tools | |
|---|---|
| `search`, `home`, `list_titles`, `list_genres`, `get_title`, `get_show`, `changes` | Titles, spoken lines, what's on screen, what you're in the middle of, and what changed in a time range. Every answer has a link that opens Surflex there |
| `set_my_list`, `rate_title`, `set_watched` | Your own list, ratings and history |
| `edit_title`, `scan_libraries`, `processing_status` | Admins only: correct a title, look for new files, see what's still being prepared |

An agent sees the libraries the key's owner sees, and a read-only key changes nothing. Lists, searches and `changes` accept optional `from`, `to` and `by` time ranges (see [docs/CHANGES.md](docs/CHANGES.md)); watch history, ratings, My List and file paths are never included. With `NOTIFY_URL` and `NOTIFY_KEY` set, Surflex posts `info` alerts (none need an agent) for `surflex.title.created`, `surflex.title.updated`, `surflex.title.deleted`, `surflex.title.restored`, `surflex.title.purged`, `surflex.title.removed`, `surflex.show.deleted`, `surflex.show.restored`, `surflex.show.purged`, `surflex.library.created`, `surflex.library.updated`, `surflex.library.deleted`, `surflex.library.scanned`, `surflex.metadata.done`, and `surflex.metadata.failed`. There is no tool for deleting, accounts, keys or settings: those stay in the web app.

## Security notes

- Surflex is meant for a private network (a LAN or a VPN such as Tailscale). It speaks plain HTTP; put
  it behind a TLS reverse proxy if it must be reachable from the internet.
- Passwords are hashed with scrypt. Session and API tokens are stored as SHA-256 hashes.
- Video, subtitles and pictures load through signed links that expire after 12 hours and stop working
  at once when the password changes or the account is signed out everywhere.
- Only owners and admins can upload or delete. Deleted titles sit in a hidden `.surflex-trash` folder
  inside their library until they're restored or the trash time runs out. Removing a library never
  deletes files.
- The only outside service Surflex talks to is TMDB, and only when you give it a key: it sends the
  title and year.

## Mac app

Download the DMG from the [latest release](https://github.com/OpenVibes/surflex/releases/latest) (Apple Silicon and Intel, macOS 14 or later), or build it yourself: `macos/build.sh` writes `Surflex.app` and a DMG (needs Xcode's Swift toolchain). The app is a native
window around the web app, with full-screen video, AirPlay, native HLS (so HEVC plays) and a first-run
screen for the server address. It's ad-hoc signed: the first time, right-click it and choose Open.

## Phone apps

`mobile/` is a native Flutter app for Android and iPhone: home rows, browse, title and show pages, search
(titles, spoken lines, scenes) and a player with audio, subtitle and quality menus that decodes HEVC in
hardware. `mobile/build.sh apk` makes the release APK; see [mobile/README.md](mobile/README.md) for iPhone.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest -q             # needs ffmpeg on PATH
SURFLEX_DATA=/tmp/sfx/data SURFLEX_CACHE=/tmp/sfx/cache SURFLEX_MEDIA_ROOT=$PWD/media \
  SURFLEX_UPLOADS=/tmp/sfx/uploads .venv/bin/surflex serve --port 8830
```

The web app (`surflex/web/`) is plain ES modules with no build step. `vendor/hls.min.js` is
[hls.js](https://github.com/video-dev/hls.js) (Apache-2.0). The presentation site is in `site/`, plain
HTML, CSS and JS.

## License

MIT
