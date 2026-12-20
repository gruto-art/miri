#!/bin/bash
# Pack dist/Miri.app into dist/Miri-<version>.dmg with an Applications link (drag to install).
#   ./scripts/dmg.sh            build the app first, then the .dmg
#   ./scripts/dmg.sh --no-build use the dist/Miri.app that's there
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
[ "${1:-}" = "--no-build" ] || /bin/bash scripts/build_app.sh
[ -d dist/Miri.app ] || { echo "dist/Miri.app is missing — run scripts/build_app.sh"; exit 1; }
VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' dist/Miri.app/Contents/Info.plist)"
IMAGE="dist/Miri-$VERSION.dmg"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
ditto dist/Miri.app "$work/Miri.app"
ln -s /Applications "$work/Applications"
rm -f "$IMAGE"
hdiutil create -quiet -ov -volname "Miri $VERSION" -srcfolder "$work" -format UDZO "$IMAGE"
shasum -a 256 "$IMAGE" | sed 's#  dist/#  #' > "$IMAGE.sha256"
echo "Ready: $IMAGE ($(du -h "$IMAGE" | cut -f1))"
