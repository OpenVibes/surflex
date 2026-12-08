#!/usr/bin/env bash
# Builds Surflex for phones.
#   ./build.sh test      analyze + unit tests (here)
#   ./build.sh apk       release APK, built on a Linux build host over SSH (default host "pc", set
#                        SURFLEX_BUILD_HOST, or SURFLEX_BUILD_HOST=local to build here); copied to dist/
#   ./build.sh ios       iOS release build here (needs Xcode), unsigned. To sign, pass your own team:
#                        SURFLEX_IOS_TEAM=<team id> ./build.sh ios  (writes dist/Surflex-<ver>.ipa, ad-hoc export)
#   ./build.sh ios-sim   iOS simulator build here, for a quick look without signing
set -euo pipefail
cd "$(dirname "$0")"

VERSION="$(sed -nE 's/^version: ([0-9.]+)\+.*/\1/p' pubspec.yaml)"
HOST="${SURFLEX_BUILD_HOST:-pc}"
RDIR="${SURFLEX_BUILD_DIR:-Desktop/surflex-mobile}"
mkdir -p dist

case "${1:-help}" in
  test)
    flutter analyze
    flutter test
    ;;
  apk)
    if [[ "$HOST" == local ]]; then
      flutter build apk --release
      cp build/app/outputs/flutter-apk/app-release.apk "dist/Surflex-$VERSION.apk"
    else
      rsync -az --delete --exclude build --exclude .dart_tool --exclude ios/Pods --exclude dist \
        --exclude android/.gradle --exclude android/local.properties \
        --exclude android/key.properties --exclude android/keystore ./ "$HOST:$RDIR/"
      ssh "$HOST" "cd ~/$RDIR && export PATH=\$HOME/.local/opt/flutter/bin:\$PATH \
        JAVA_HOME=\$HOME/.local/opt/jdk-21 ANDROID_HOME=\$HOME/Android/Sdk && \
        [ -f android/key.properties ] || echo 'warning: no android/key.properties on the build host, signing with the debug key' >&2; \
        flutter build apk --release"
      scp "$HOST:$RDIR/build/app/outputs/flutter-apk/app-release.apk" "dist/Surflex-$VERSION.apk"
    fi
    ls -lh "dist/Surflex-$VERSION.apk"
    ;;
  ios)
    # Never let Xcode pick a team on its own: it signs with whichever account is first in Xcode.
    if [[ -n "${SURFLEX_IOS_TEAM:-}" ]]; then
      # The team goes in ios/Flutter/Team.xcconfig (not in git), so the project itself never names one.
      echo "DEVELOPMENT_TEAM = $SURFLEX_IOS_TEAM" > ios/Flutter/Team.xcconfig
      opts="$(mktemp -t surflex-export).plist"
      cat > "$opts" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>method</key><string>release-testing</string>
  <key>teamID</key><string>$SURFLEX_IOS_TEAM</string>
  <key>signingStyle</key><string>automatic</string>
</dict></plist>
PLIST
      flutter build ipa --release --export-options-plist="$opts"
      cp build/ios/ipa/*.ipa "dist/Surflex-$VERSION.ipa" && ls -lh "dist/Surflex-$VERSION.ipa"
    else
      flutter build ios --release --no-codesign
      echo "Unsigned build in build/ios/iphoneos/Runner.app. To put it on an iPhone, open ios/Runner.xcworkspace" >&2
      echo "in Xcode, pick your own team under Signing & Capabilities, choose the phone and press Run." >&2
    fi
    ;;
  ios-sim)
    flutter build ios --simulator --debug
    ;;
  *)
    sed -n '2,8p' "$0"
    ;;
esac
