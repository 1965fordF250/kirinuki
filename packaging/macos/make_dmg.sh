#!/bin/bash
# Package "dist/Kirinuki.app" into a drag-to-Applications disk image.
#   packaging/macos/make_dmg.sh <version> <arch>      e.g. 0.1.0 arm64
set -euo pipefail
VERSION="$1"
ARCH="$2"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
APP="$ROOT/dist/Kirinuki.app"
OUT="$ROOT/dist/Kirinuki-$VERSION-macOS-$ARCH.dmg"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

[ -d "$APP" ] || { echo "missing $APP" >&2; exit 1; }
ditto "$APP" "$STAGE/Kirinuki.app"
ln -s /Applications "$STAGE/Applications"
cat > "$STAGE/READ ME FIRST.txt" <<'TXT'
Kirinuki

1. Drag "Kirinuki" onto the Applications folder.
2. Open it from Applications.

The first time, macOS may say it can't verify the app (this build is not signed
with a paid Apple Developer certificate). To allow it:
  - Open System Settings > Privacy & Security, scroll down, and click
    "Open Anyway" next to the Kirinuki message, then confirm.
You only need to do this once.

Kirinuki opens in your web browser. It has no Dock icon; use the Quit
button on the page to close it (it also closes itself after 15 idle minutes).
TXT
rm -f "$OUT"
hdiutil create -volname "Kirinuki $VERSION" -srcfolder "$STAGE" -fs HFS+ -format UDZO -ov "$OUT" >/dev/null
hdiutil verify "$OUT" >/dev/null
echo "$OUT"
