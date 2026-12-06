#!/bin/sh
# Builds "Surflex.app" and a DMG into dist/. Needs Xcode's Swift toolchain; the icon step (makes every icon from ..
# brand/surflex-icon.png the first time; delete AppIcon.icns to redo it) needs Pillow: pip3 install pillow
set -e
cd "$(dirname "$0")"
VERSION=0.1.0
BUILD=1
APP="dist/Surflex.app"
DMG="dist/Surflex-$VERSION.dmg"

# Universal: Apple Silicon and Intel Macs.
swift build -c release --arch arm64 --arch x86_64
BIN=$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)

if [ ! -f AppIcon.icns ] || [ ! -f Mark.png ]; then
  python3 make-icon.py
  iconutil -c icns AppIcon.iconset -o AppIcon.icns
  rm -rf AppIcon.iconset icon-preview.png
fi

rm -rf dist
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN/Surflex" "$APP/Contents/MacOS/Surflex"
cp AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
cp Mark.png "$APP/Contents/Resources/Mark.png"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Surflex</string>
  <key>CFBundleDisplayName</key><string>Surflex</string>
  <key>CFBundleIdentifier</key><string>com.openvibes.surflex</string>
  <key>CFBundleExecutable</key><string>Surflex</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$BUILD</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.entertainment</string>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSSupportsAutomaticGraphicsSwitching</key><true/>
  <key>NSHumanReadableCopyright</key><string>Copyright 2026 OpenVibes</string>
  <!-- A Surflex server is usually plain HTTP on a private network (LAN or Tailscale). Only
       NSAllowsArbitraryLoads: adding NSAllowsLocalNetworking (or ...InWebContent) makes macOS ignore it,
       and then a server at an IP address such as a Tailscale 100.x one can't load. -->
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key><true/>
  </dict>
  <key>NSLocalNetworkUsageDescription</key><string>Surflex connects to your media server on your network.</string>
</dict>
</plist>
PLIST
printf 'APPL????' > "$APP/Contents/PkgInfo"
codesign --force --sign - "$APP"
codesign --verify --verbose=1 "$APP"

STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Surflex" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"
ls -lh dist
