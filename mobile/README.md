# Surflex for Android and iPhone

A native Flutter app for watching your Surflex server on a phone. It covers what you do on the sofa;
managing the server (libraries, uploads, people, the trash, model switches) stays in the web app.

- Sign in with the server's address, your email and password (and the 6-digit code if two-step sign-in is on).
- Home with the hero and every row the web app has: Continue watching, My list, TV shows, genres and more.
- Browse movies, TV shows, home videos and photos, with genre and sort filters.
- Title pages: play or resume, My list, like / not for me, versions, scenes to jump into, more like this.
- Show pages with seasons, episodes and up next.
- Search across titles, spoken lines (jump straight to the moment) and on-screen scenes.
- The player uses the phone's own HLS player (ExoPlayer on Android, AVPlayer on iOS), so HEVC and HDR are
  decoded in hardware. Audio track, subtitle and quality menus; double-tap either side to skip 10 s; resume;
  progress saved every 10 s; the next episode plays by itself. If a phone can't decode an HEVC title, the
  player switches to the server's H.264 version.

## Build

Needs Flutter 3.44 or newer.

```bash
./build.sh test      # analyze + unit tests
./build.sh apk       # release APK in dist/ (built on a Linux host over SSH, or SURFLEX_BUILD_HOST=local)
./build.sh ios       # unsigned iOS release build; SURFLEX_IOS_TEAM=<team id> ./build.sh ios signs one
./build.sh ios-sim   # iOS simulator build
```

The release APK is signed with the key in `android/keystore/` (see `tool/make-key.sh`). Neither the key nor
`android/key.properties` is in git: keep a backup, because every update has to be signed with the same key.

The servers this app talks to are usually at a private address over plain HTTP (a Tailscale or home
network IP), so the Android app allows cleartext traffic and the iOS app sets `NSAllowsArbitraryLoads`.

### Install

- **Android:** copy `dist/Surflex-<version>.apk` to the phone and open it (allow installing from your file
  manager once).
- **iPhone:** open `ios/Runner.xcworkspace` in Xcode, pick your own team under Signing & Capabilities, plug
  the phone in and press Run. With a free Apple account the app has to be re-installed every 7 days.

### Layout checks

A debug build can sign in and open a screen by itself, for screenshots against a throwaway test server:

```bash
flutter build ios --simulator --debug \
  --dart-define=SURFLEX_TEST_SERVER=http://127.0.0.1:8831 \
  --dart-define=SURFLEX_TEST_EMAIL=tester@example.com --dart-define=SURFLEX_TEST_PASSWORD=… \
  --dart-define=SURFLEX_TEST_OPEN=title:<id>      # or show:<key>, play:<id>, search:<words>, tab:<0-3>
```

### Notes

- Xcode 27's `lipo` checks one architecture per call and Flutter 3.44 passes two for simulator builds, so
  `ios/Flutter/*.xcconfig` builds simulators for arm64 only.
- The iOS deployment target is 15.0 (Xcode 27's minimum; the quality menu needs it too).
