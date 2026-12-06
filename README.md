# Surflex

Your own streaming service. Surflex runs on a computer you own, finds the movies, home videos and photos
on its drives, gets them ready to stream, and learns what's in them: what's said, what's on screen, and
what each one is about. You watch in a browser or the Mac app, with accounts for everyone in your house.

Nothing is uploaded anywhere. The models run on your server.

## What it does

- **Streams anything.** MKV, MP4, AVI and more are repackaged once into HLS: the video is copied when
  browsers can play it, every audio track becomes a switchable track (Hindi, English…), and text subtitles
  become WebVTT. Resume, scrub thumbnails, picture-in-picture, keyboard shortcuts.
- **Learns what's in your files.**
  - CLIP looks at stills from every video and at every photo: scene tags, the best still for artwork,
    "more like this", and search by what's on screen ("a car at night", "birthday cake").
  - Whisper writes subtitles for files that have none (and translates foreign dialogue to English), so
    you can search for any line and jump to it.
  - A local LLM (Ollama) writes a short synopsis, genres and keywords from the dialogue and pictures.
  - Optional TMDB lookups add official posters, plots and cast.
- **Groups versions.** Two copies of the same film show as one title, with the best one played first.
- **Accounts done properly.** Owner, admins and members; invite links; reset links; two-step sign-in
  with recovery codes; a list of signed-in devices; an activity log; per-library access.
- **API keys.** `sfk_` keys (read-only or full) for scripts and other apps. OpenAPI docs at `/api/docs`.
- **Server page.** Storage, load, models, the processing queue, people, uploads (chunked and resumable).

## Run it

You need Docker with Compose v2.

```bash
cd server
cp .env.example .env        # set SURFLEX_MEDIA to your media folder
docker compose up -d --build
```

Open `http://<server>:8830` and make the owner account. Surflex starts scanning straight away; files
become playable after the first step ("Preparing for streaming"), and the models fill in the rest in the
background.

More folders: add them to a `server/docker-compose.override.yml`, for example

```yaml
services:
  api:
    volumes:
      - /mnt/photos:/media/photos:ro
```

then add them as libraries on the Server page.

### GPU

CLIP and Whisper run on the CPU by default. With an NVIDIA GPU and the NVIDIA Container Toolkit:

```bash
SURFLEX_TORCH_INDEX=https://download.pytorch.org/whl/cu128 \
  docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

### Settings

All settings are environment variables in `server/.env`; see `.env.example`. The important ones:

| Variable | Default | |
|---|---|---|
| `SURFLEX_MEDIA` | `./media` | Host folder mounted read-only at `/media/library` |
| `SURFLEX_LIBRARIES` | | Libraries made on first start: `Name=/media/library:auto;…` |
| `SURFLEX_REGISTRATION` | `closed` | `open` lets anyone who can reach the server sign up |
| `SURFLEX_ML` | `on` | `off` skips CLIP and Whisper |
| `SURFLEX_LLM` | `qwen2.5:7b` | Ollama model for synopses; empty turns it off |
| `SURFLEX_TMDB_KEY` | | Optional TMDB API key or read token |
| `SURFLEX_HEVC` | `copy` | `h264` re-encodes HEVC so Firefox can play it (slow) |

### Forgot the owner password?

```bash
docker exec -it surflex-api-1 surflex reset-link --email you@example.com
```

## Security notes

- Surflex is meant for a private network (a LAN or a VPN such as Tailscale). It speaks plain HTTP; put
  it behind a TLS reverse proxy if it must be reachable from the internet.
- Passwords are hashed with scrypt. Session and API tokens are stored as SHA-256 hashes.
- Video, subtitles and pictures load through signed links that expire after 12 hours and stop working
  at once when the password changes or the account is signed out everywhere.
- Libraries are read-only to the server. Removing a library never deletes files.

## Mac app

`macos/build.sh` builds `Surflex.app` and a DMG (needs Xcode's Swift toolchain). The app is a native
window around the web app, with full-screen video, a Go menu and a first-run screen for the server address.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest -q             # needs ffmpeg on PATH
SURFLEX_DATA=/tmp/sfx/data SURFLEX_CACHE=/tmp/sfx/cache SURFLEX_MEDIA_ROOT=$PWD/media \
  SURFLEX_UPLOADS=/tmp/sfx/uploads .venv/bin/surflex serve --port 8830
```

The web app (`surflex/web/`) is plain ES modules with no build step. `vendor/hls.min.js` is
[hls.js](https://github.com/video-dev/hls.js) (Apache-2.0).

## License

MIT
