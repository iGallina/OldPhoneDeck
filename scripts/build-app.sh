#!/bin/sh
# Builds OldPhoneDeck.app (a menu bar app, no Dock icon) and installs it in ~/Applications.
# Usage: scripts/build-app.sh [--no-install]
set -eu
cd "$(dirname "$0")/.."

swift build -c release
APP=.build/OldPhoneDeck.app
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp .build/release/oldphonedeck "$APP/Contents/MacOS/"
cp -R Sources/oldphonedeck/web "$APP/Contents/Resources/"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>com.oldphonedeck.app</string>
  <key>CFBundleName</key><string>OldPhoneDeck</string>
  <key>CFBundleDisplayName</key><string>OldPhoneDeck</string>
  <key>CFBundleExecutable</key><string>oldphonedeck</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSAppleEventsUsageDescription</key>
  <string>OldPhoneDeck shows what Spotify or Music is playing and controls playback from your phone.</string>
</dict>
</plist>
PLIST

# Ad-hoc signature: macOS ties Accessibility/Automation grants to it, so a rebuild may ask again.
codesign --force --sign - --identifier com.oldphonedeck.app "$APP"
echo "Built $APP"

if [ "${1:-}" != "--no-install" ]; then
  mkdir -p "$HOME/Applications"
  pkill -x oldphonedeck 2>/dev/null && sleep 1 || true
  rm -rf "$HOME/Applications/OldPhoneDeck.app"
  cp -R "$APP" "$HOME/Applications/"
  echo "Installed ~/Applications/OldPhoneDeck.app. Opening it…"
  open "$HOME/Applications/OldPhoneDeck.app"
fi
